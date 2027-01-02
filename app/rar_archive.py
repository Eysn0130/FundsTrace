"""RAR and 7z metadata with bounded stdout decoding; never extract member paths to disk."""
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import platform
import stat
import subprocess
import sys
import tempfile
import threading
import zipfile


# The listing bound of a RAR or 7z: the same as the largest upload split into batches.
MAX_MEMBERS = 8192
MAX_SOURCE_BYTES = 300 * 1024 * 1024
DECODE_SECONDS = 30
# A 7z is decoded once into operation-private spools; this matches the largest
# upload the table layer will split into batches. Callers pass their own,
# usually smaller, expansion budget.
MAX_DECODED_BYTES = 4 * 1024 * 1024 * 1024
DEFAULT_DECODED_LIMIT = 1024 * 1024 * 1024
# Decoded members held in memory, all buffers of one archive together; the
# rest is written to the operation's temporary directory.
MAX_IN_MEMORY_BYTES = 64 * 1024 * 1024
SEVEN_ZIP_MAGIC = b"7z\xbc\xaf\x27\x1c"
# Every container this program reads. One reading serves them all (open_archive),
# so what holds for a ZIP holds for a RAR and a 7z: ask this list, never one suffix.
ARCHIVE_SUFFIXES = frozenset({".zip", ".rar", ".7z"})


class ArchiveFormatError(ValueError):
    """The bytes are not a complete, readable archive of their format."""


class EncryptedArchive(ArchiveFormatError):
    """The archive needs a password; only the user can supply an unlocked copy."""


class ArchiveLimitError(ArchiveFormatError):
    """The archive is beyond a safety limit: kind is "members", "member" or "expanded"."""

    def __init__(self, message, kind):
        super().__init__(message)
        self.kind = kind


class ArchiveTimeout(ValueError):
    """Decoding ran past its time limit; not a property of the file itself."""
RESOURCE_ROOT = Path(__file__).resolve().parents[1] / "resources" / "rar-decoder"


def decoder_resources():
    """The same pinned files are used by source runtime and native sidecars."""
    key = "darwin" if sys.platform == "darwin" else "win32-x64" if sys.platform == "win32" and platform.machine().lower() in {"amd64", "x86_64"} else sys.platform + "-" + platform.machine().lower()
    directory = RESOURCE_ROOT / key
    try:
        manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
        files = manifest["files"]
        expected = {"7z.exe", "7z.dll"} if key == "win32-x64" else {"7zz"}
        if set(files) != expected or manifest["version"] != "26.05":
            raise ValueError("RAR解码器清单无效")
        result = [(directory / "manifest.json", f"resources/rar-decoder/{key}/manifest.json")]
        for name, digest in files.items():
            path = directory / name
            if path.is_symlink() or not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                raise ValueError("RAR解码器校验失败")
            result.append((path, f"resources/rar-decoder/{key}/{name}"))
        for name in ("LICENSE.txt", "LGPL-2.1.txt"):
            result.append((RESOURCE_ROOT / name, f"resources/rar-decoder/{name}"))
        if any(not path.is_file() for path, _ in result):
            raise ValueError("RAR解码器许可文件缺失")
        return result
    except (OSError, KeyError, TypeError, json.JSONDecodeError) as error:
        raise ValueError("RAR解码器缺失或损坏，请使用完整的FundsTrace安装文件") from error


def _decoder():
    return next(path for path, _ in decoder_resources() if path.name in {"7zz", "7z.exe"})


@dataclass(frozen=True)
class _Member:
    entry: object
    filename: str
    file_size: int
    flag_bits: int
    external_attr: int

    @property
    def orig_filename(self):
        return self.filename

    def is_dir(self):
        return self.entry.is_dir()


class _DecodedStream:
    def __init__(self, process, size):
        self.process, self.size = process, size
        self.count = 0

    def read(self, size=-1):
        # A dishonest size cannot make a prefix read or a caller's read-all
        # allocate beyond the advertised member plus one overflow byte.
        remaining = self.size - self.count + 1
        block = self.process.stdout.read(remaining if size < 0 else min(size, remaining))
        self.count += len(block)
        if self.count > self.size:
            raise ValueError("RAR成员展开大小与清单不一致")
        return block


class _RarArchive:
    suffix, options = ".rar", ()

    def __init__(self, source):
        try:
            import rarfile
        except ImportError as error:
            raise ValueError("RAR读取组件缺失，请使用完整的FundsTrace安装文件") from error
        self.source, self.temporary = source, None
        count = 0

        def count_entry(entry):
            nonlocal count
            if entry.type == rarfile.RAR_BLOCK_FILE:
                count += 1
                if count > MAX_MEMBERS:
                    raise ValueError("RAR成员数超出安全处理范围")

        try:
            self.archive = rarfile.RarFile(source, errors="strict", info_callback=count_entry)
            if self.archive.needs_password() or len(self.archive.volumelist()) != 1:
                raise ValueError("暂不接受加密或分卷RAR，请提供完整的未加密归档")
            self.members = []
            for entry in self.archive.infolist():
                if entry.flags & (rarfile.RAR_FILE_SPLIT_BEFORE | rarfile.RAR_FILE_SPLIT_AFTER):
                    raise ValueError("暂不接受分卷RAR，请提供完整的单文件归档")
                link = entry.is_symlink() or bool(entry.file_redir) or not (entry.is_file() or entry.is_dir())
                self.members.append(_Member(entry, entry.filename, entry.file_size,
                    int(entry.needs_password()), (stat.S_IFLNK if link else stat.S_IFDIR if entry.is_dir() else stat.S_IFREG) << 16))
        except (rarfile.Error, ValueError) as error:
            if getattr(self, "archive", None) is not None:
                self.archive.close()
            if isinstance(error, rarfile.Error):
                raise ValueError("RAR结构损坏、加密或分卷不完整，整包未接纳") from error
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.archive.close()
        if self.temporary is not None:
            self.temporary.cleanup()

    def infolist(self):
        return self.members

    def _source_path(self):
        if self.temporary is None:
            self.temporary = tempfile.TemporaryDirectory(prefix="funds-trace-rar-")
            path = Path(self.temporary.name) / f"source{self.suffix}"
            self.source.seek(0)
            total = 0
            with path.open("xb") as target:
                while block := self.source.read(min(1024 * 1024, MAX_SOURCE_BYTES - total + 1)):
                    total += len(block)
                    if total > MAX_SOURCE_BYTES:
                        raise ValueError("RAR原件超出安全处理大小")
                    target.write(block)
        return Path(self.temporary.name) / f"source{self.suffix}"

    @contextmanager
    def open(self, member):
        member = next(item for item in self.members if item.filename == member) if isinstance(member, str) else member
        executable = _decoder()
        command = [str(executable), "x", "-so", "-bd", "-bb0", "-y", "-spd", "-ssc", *self.options, "--",
                   str(self._source_path()), getattr(member, "native", member.filename)]
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, cwd=self.temporary.name,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0)
        timer = threading.Timer(DECODE_SECONDS, process.kill)
        timer.daemon = True
        timer.start()
        stream = _DecodedStream(process, member.file_size)
        try:
            yield stream
            if stream.count == member.file_size:
                if process.wait(timeout=DECODE_SECONDS) != 0:
                    raise ValueError("RAR解码失败或成员校验未通过，整包未接纳")
        except subprocess.TimeoutExpired as error:
            raise ValueError("RAR解码超出安全处理时间，整包未接纳") from error
        finally:
            timer.cancel()
            if process.poll() is None:
                process.kill()
            process.stdout.close()
            process.wait()

    def read(self, member):
        with self.open(member) as stream:
            return stream.read()


class _SevenZipArchive(_RarArchive):
    """List and decode 7z with the same pinned 7-Zip; members never touch the file system.

    A solid 7z decodes every member from its block start, so all members are
    decoded in one pass, in listing order, into operation-private spools that
    are removed with the archive. The listing is streamed and stops as soon as
    it exceeds the member limit.
    """
    suffix, options = ".7z", ("-t7z", "-p")

    def __init__(self, source, decoded_limit=DEFAULT_DECODED_LIMIT):
        self.source, self.temporary, self._payloads = source, None, None
        self.decoded_limit = min(decoded_limit, MAX_DECODED_BYTES)
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        try:
            process = subprocess.Popen(
                [str(_decoder()), "l", "-slt", "-ba", "-sccUTF-8", "-t7z", "-p", "--", str(self._source_path())],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=self.temporary.name,
                creationflags=flags)
            timer = _deadline(process, DECODE_SECONDS)
            try:
                lines, entries = [], 0
                for line in process.stdout:
                    if line.startswith(b"Path = "):
                        entries += 1
                        if entries > MAX_MEMBERS:
                            raise ArchiveLimitError("7z成员数超出安全处理范围，整包未接纳", "members")
                    lines.append(line)
                error = process.stderr.read()
                code = process.wait(timeout=DECODE_SECONDS)
            finally:
                timer.cancel()
                if process.poll() is None:
                    process.kill()
                    process.wait()
                process.stdout.close()
                process.stderr.close()
            if timer.expired.is_set():
                raise subprocess.TimeoutExpired("7z", DECODE_SECONDS)
            if code != 0:
                if b"encrypted" in error.lower() or b"password" in error.lower():
                    raise EncryptedArchive("7z归档已加密，需要密码")
                raise ArchiveFormatError("7z结构损坏或不完整，整包未接纳")
            self.members = self._members(b"".join(lines).decode("utf-8"))
        except subprocess.TimeoutExpired as error:
            self.__exit__()
            raise ArchiveTimeout("7z读取超出安全处理时间，整包未接纳") from error
        except UnicodeDecodeError:
            self.__exit__()
            raise ArchiveFormatError("7z成员名称编码无法识别，整包未接纳") from None
        except OSError as error:
            self.__exit__()
            raise ValueError("7z读取组件不可用，请使用完整的FundsTrace安装文件") from error
        except ValueError:
            self.__exit__()
            raise

    @staticmethod
    def _members(text):
        members = []
        for block in filter(None, text.replace("\r\n", "\n").split("\n\n")):
            fields = {}
            for line in block.strip("\n").split("\n"):
                key, separator, value = line.partition(" = ")
                if not separator or key in fields:
                    raise ArchiveFormatError("7z成员清单无法唯一解析，整包未接纳")
                fields[key] = value
            if not {"Path", "Size", "Attributes", "Encrypted"} <= fields.keys() or not fields["Path"]:
                raise ArchiveFormatError("7z成员清单无法唯一解析，整包未接纳")
            letters, _, mode = fields["Attributes"].partition(" ")
            directory = "D" in letters or mode.startswith("d")
            if not directory and not fields["Size"].isdigit():
                raise ArchiveFormatError("7z成员清单无法唯一解析，整包未接纳")
            native = fields["Path"]
            name = native.replace("\\", "/") if sys.platform == "win32" else native
            entry = _SevenZipEntry(directory)
            members.append(_SevenZipMember(entry, name + ("/" if directory else ""), 0 if directory else int(fields["Size"]),
                                           int(fields["Encrypted"] == "+"),
                                           (stat.S_IFLNK if mode.startswith("l") else stat.S_IFDIR if directory else stat.S_IFREG) << 16,
                                           native))
            if len(members) > MAX_MEMBERS:
                raise ArchiveLimitError("7z成员数超出安全处理范围，整包未接纳", "members")
        return members

    def _decode_all(self):
        """Decode every member once, in listing order, split by the declared sizes."""
        if self._payloads is not None:
            return self._payloads
        files = [member for member in self.members if not member.is_dir()]
        if any(member.flag_bits & 1 for member in files):
            raise EncryptedArchive("7z归档已加密，需要密码")
        if sum(member.file_size for member in files) > self.decoded_limit:
            # Checked against the caller's budget before anything is decoded.
            raise ArchiveLimitError("7z累计展开量超出安全处理范围，整包未接纳", "expanded")
        process = subprocess.Popen(
            [str(_decoder()), "x", "-so", "-bd", "-bb0", "-y", "-spd", "-ssc", *self.options, "--", str(self._source_path())],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, cwd=self.temporary.name,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0)
        timer = _deadline(process, DECODE_SECONDS * 10)
        payloads, in_memory = {}, 0
        try:
            for member in files:
                spool, in_memory = _spool(member.file_size, in_memory, self.temporary.name)
                payloads[id(member)] = spool
                remaining = member.file_size
                while remaining:
                    block = process.stdout.read(min(1024 * 1024, remaining))
                    if not block:
                        raise ArchiveFormatError("7z解码失败或成员校验未通过，整包未接纳")
                    spool.write(block)
                    remaining -= len(block)
            if process.stdout.read(1) or process.wait(timeout=DECODE_SECONDS * 10) != 0:
                raise ArchiveFormatError("7z解码失败或成员校验未通过，整包未接纳")
        except subprocess.TimeoutExpired as error:
            for spool in payloads.values():
                spool.close()
            raise ArchiveTimeout("7z解码超出安全处理时间，整包未接纳") from error
        except BaseException:
            for spool in payloads.values():
                spool.close()
            if timer.expired.is_set():
                raise ArchiveTimeout("7z解码超出安全处理时间，整包未接纳") from None
            raise
        finally:
            timer.cancel()
            if process.poll() is None:
                process.kill()
            process.stdout.close()
            process.wait()
        self._payloads = payloads
        return payloads

    @contextmanager
    def open(self, member):
        member = next(item for item in self.members if item.filename == member) if isinstance(member, str) else member
        spool = self._decode_all()[id(member)]
        spool.seek(0)
        yield spool

    def __exit__(self, *_):
        for spool in (self._payloads or {}).values():
            spool.close()
        self._payloads = None
        if self.temporary is not None:
            self.temporary.cleanup()
            self.temporary = None


def _spool(size, in_memory, directory):
    """A buffer for one decoded member: in memory while all buffers stay under the cap, else on disk."""
    if in_memory + size <= MAX_IN_MEMORY_BYTES:
        return tempfile.SpooledTemporaryFile(max_size=size + 1, mode="w+b", dir=directory), in_memory + size
    return tempfile.TemporaryFile(mode="w+b", dir=directory), in_memory


class SpooledArchive:
    """Every member of an archive decoded once, sizes and checksums verified, kept to be read again.

    A nested archive is checked completely before anything of it is used, and
    then read from these buffers instead of being decoded a second time.
    """

    def __init__(self, source, *, decoded_limit, member_limit, count_limit=MAX_MEMBERS):
        self.temporary, self._spools, self._inner, in_memory = None, {}, None, 0
        try:
            # A 7z already decodes once into its own buffers; use them directly.
            archive = self._inner = _SevenZipArchive(source, decoded_limit) if is_7z(source) else None
            archive = archive or open_archive(source, decoded_limit=decoded_limit)
            with archive if self._inner is None else _Kept(archive):
                self.members = list(archive.infolist())
                # Checked against the caller's remaining member budget before any buffer exists.
                if len(self.members) > count_limit:
                    raise ArchiveLimitError("压缩包成员数超出安全处理范围", "members")
                files = [member for member in self.members if not member.is_dir()
                         and stat.S_IFMT(member.external_attr >> 16) != stat.S_IFLNK]
                if any(member.flag_bits & 1 for member in files):
                    raise EncryptedArchive("压缩包已加密，需要密码")
                if any(not 0 <= member.file_size <= member_limit for member in files):
                    raise ArchiveLimitError("压缩包单成员超出安全处理大小", "member")
                if sum(member.file_size for member in files) > decoded_limit:
                    raise ArchiveLimitError("压缩包累计展开量超出安全处理范围", "expanded")
                if self._inner is not None:
                    self._inner._decode_all()  # Exit status and every declared size verified.
                    return
                self.temporary = tempfile.TemporaryDirectory(prefix="funds-trace-archive-")
                for member in files:
                    spool, in_memory = _spool(member.file_size, in_memory, self.temporary.name)
                    self._spools[id(member)] = spool
                    size = 0
                    with archive.open(member) as leaf:
                        while block := leaf.read(min(1024 * 1024, member.file_size - size + 1)):
                            size += len(block)
                            if size > member.file_size:
                                break
                            spool.write(block)
                    if size != member.file_size:
                        raise ArchiveFormatError("压缩包成员大小校验失败")
        except BaseException:
            self.__exit__()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_):
        for spool in self._spools.values():
            spool.close()
        self._spools = {}
        if self._inner is not None:
            self._inner.__exit__()
            self._inner = None
        if self.temporary is not None:
            self.temporary.cleanup()
            self.temporary = None

    def infolist(self):
        return self.members

    @contextmanager
    def open(self, member):
        if self._inner is not None:
            with self._inner.open(member) as stream:
                yield stream
            return
        spool = self._spools[id(member)]
        spool.seek(0)
        yield spool


class _Kept:
    """Use an archive in a with block without closing it."""

    def __init__(self, archive):
        self.archive = archive

    def __enter__(self):
        return self.archive

    def __exit__(self, *_):
        return False


def _deadline(process, seconds):
    """Kill the process after the deadline; the timer remembers whether it fired."""
    expired = threading.Event()

    def kill():
        expired.set()
        process.kill()

    timer = threading.Timer(seconds, kill)
    timer.daemon, timer.expired = True, expired
    timer.start()
    return timer


@dataclass(frozen=True)
class _SevenZipEntry:
    directory: bool

    def is_dir(self):
        return self.directory


@dataclass(frozen=True)
class _SevenZipMember(_Member):
    native: str = ""


def is_7z(source):
    source.seek(0)
    magic = source.read(6)
    source.seek(0)
    return magic == SEVEN_ZIP_MAGIC


def is_rar(source):
    source.seek(0)
    magic = source.read(8)
    source.seek(0)
    return magic.startswith(b"Rar!\x1a\x07\x00") or magic == b"Rar!\x1a\x07\x01\x00"


def open_archive(source, *, decoded_limit=DEFAULT_DECODED_LIMIT):
    """A RAR, 7z or ZIP reader; a 7z refuses to decode more than decoded_limit bytes."""
    return (_RarArchive(source) if is_rar(source) else _SevenZipArchive(source, decoded_limit) if is_7z(source)
            else zipfile.ZipFile(source))
