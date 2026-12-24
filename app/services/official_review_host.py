"""Run one approved local review using a pinned official Harness installation."""
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import file_digest
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory, gettempdir
from threading import Lock
from time import monotonic
from types import SimpleNamespace

from . import official_review_runtime as runtime, official_review_wire as wire, review_isolation_win as isolation
from .desktop_model_trial import ProviderError


# Pins are for the two tested Mac arm64 installation images. Their offline
# manifests bind the remaining executable and profile bytes.
SUPPORTED_RELEASES = {
    "cd5ef8148158c3a752a658978873241fdf8e2bbc": (
        "506ad1fc7c40f71ce8c6afe08724fdd55020c1a527d7a7a185c559d39ecfcaf1", "0.84.2",
        "245e0321af97d3c21dd4e7104457334dfe3c3ba7982d0db75363e354565f8cbb",
        "bfa5b3d9bd0cb5aa312c80370dae0dab8a7ae1a14f94eb6be1cd7074a03a46ca",
        "9575365ce609dca8e1fd4fa72471d55006e1e0f81310c0808f93abc4bc14bbf9"),
    "4b399c39a6d1479cd84ca591b4d7c88e24d38a96": (
        "dbe5dc43a686cad2e2c6d20c94a7d56abbfad8dd62213a7a8a7c91662b3537d1", "1.3.0",
        "ba7073582822078d8c90bca3facacc46690bc5366fab4b815aeef9148cd6e854",
        "99078f4074c9216c14a932777f5d4483dfa08e68d37aa888e8c593db7e395724",
        "4e9ed07b06a91d844485874c251f312b610d015a4a4fd32c78cde58a7862a3f1"),
}
_PROFILE_FILES = ("package.json", "cordis.patch.yml", "stdin-task.mjs", "witness-tool.mjs")
_PROTOCOLS = {"openai-completions", "openai-responses"}
_SANDBOX = """(version 1)
(allow default)
(deny file-write*)
(allow file-write* (subpath (param "FUNDS_TRACE_REVIEW_DIR")))
(deny network*)
(allow network-outbound (remote ip (param "FUNDS_TRACE_REVIEW_GATE")))
"""


@dataclass(frozen=True)
class Artifact:
    path: Path
    sha256: str

    def verify(self):
        try:
            path = self.path.resolve(strict=True)
            with path.open("rb") as material:
                if file_digest(material, "sha256").hexdigest() == self.sha256:
                    return path
        except OSError:
            pass
        raise ProviderError("official review installation invalid")


@dataclass(frozen=True)
class OfficialReviewInstall:
    revision: str
    pi_ai: str
    lock: Artifact
    node: Artifact
    installed_lock: Artifact
    pi_package: Artifact
    loader: Artifact
    cli: Artifact
    tsconfig: Artifact
    profile: tuple[Artifact, ...]

    def verify(self):
        versions = (self.lock.sha256, self.pi_ai, self.node.sha256, self.installed_lock.sha256, self.pi_package.sha256)
        if (SUPPORTED_RELEASES.get(self.revision) != versions
                or sorted(asset.path.name for asset in self.profile) != sorted(_PROFILE_FILES)):
            raise ProviderError("unsupported official review release")
        self.lock.verify()
        self.installed_lock.verify()
        self.pi_package.verify()
        return tuple(asset.verify() for asset in (self.node, self.loader, self.cli, self.tsconfig, *self.profile))


class LocalOfficialReviewHost:
    """A privately selected build. A failed run never selects a different release."""

    def __init__(self, install: OfficialReviewInstall):
        if sys.platform != "darwin" or getattr(sys, "frozen", False):
            raise ProviderError("official review host is limited to Mac source trials")
        install.verify()
        self.install = install

    def run(self, material, *, protocol, gate_port, client_key, page_choices, before_request, deadline=None,
            inspect_session: Callable[[Path, subprocess.CompletedProcess], None] | None = None):
        if protocol not in _PROTOCOLS or not 1 <= gate_port <= 65535:
            raise ProviderError("unapproved official review transport")
        payload = material.encode()
        if not 1 <= len(payload) <= 65536:
            raise ProviderError("official review input outside local budget")
        install = self.install
        # Upgrade and rollback select a separately installed image. A live host
        # must refuse if a trusted installation path has been replaced since registration.
        node, loader, cli, tsconfig, *profile_files = install.verify()
        with TemporaryDirectory(prefix="funds-trace-official-review-") as dirname:
            workspace = Path(dirname).resolve()
            home = workspace / "home"
            cache = workspace / "cache"
            empty = workspace / "empty"
            profile = home / "profiles" / "fundstrace-review"
            for folder in (cache, empty, profile):
                folder.mkdir(parents=True, mode=0o700)
            for asset, path in zip(install.profile, profile_files, strict=True):
                copied = profile / asset.path.name
                shutil.copyfile(path, copied)
                Artifact(copied, asset.sha256).verify()
            sandbox = workspace / "review.sb"
            sandbox.write_text(_SANDBOX)
            command = [
                "/usr/bin/sandbox-exec", "-f", str(sandbox),
                "-D", f"FUNDS_TRACE_REVIEW_DIR={workspace}", "-D", f"FUNDS_TRACE_REVIEW_GATE=localhost:{gate_port}",
                str(node), "--import", str(loader), str(cli),
                "--profile", profile.name,
            ]
            environment = {
                "HOME": str(empty), "DSH_HOME": str(home), "TMPDIR": str(cache),
                "XDG_CACHE_HOME": str(cache), "PATH": f"{node.parent}:/usr/bin:/bin",
                "TSX_TSCONFIG_PATH": str(tsconfig), "P149_PROTOCOL": protocol,
                "P149_GATE_PORT": str(gate_port), "P149_CLIENT_KEY": client_key,
                "P151_ALLOWED_PAGES": json.dumps(list(page_choices)),
            }
            before_request()
            try:
                result = subprocess.run(command, input=payload, cwd=empty, env=environment,
                                        capture_output=True, timeout=90, check=False)
            except (OSError, subprocess.TimeoutExpired):
                raise ProviderError("official review runtime unavailable") from None
            if inspect_session is not None:
                inspect_session(workspace, result)
            return result


UNAVAILABLE = "review_isolation_unavailable"
_SECONDS = 90
# Windows builds whose container isolation and zero egress were evidenced (W2): Server 2022 (20348),
# Server 2025 (26100), Windows 11 25H2 (26200) and the newer Windows 11 build 26300. Every other build,
# Windows 10 included, keeps background review off. The build comes from kernel32's own file version
# (`platform_version`), which no compatibility manifest can mask.
WINDOWS_REVIEW_BUILDS = frozenset({20348, 26100, 26200, 26300})


def _windows_review():
    if sys.platform != "win32":
        return False
    return sys.getwindowsversion().platform_version[2] in WINDOWS_REVIEW_BUILDS


WINDOWS_REVIEW = _windows_review()
# Inside the Windows container: the module loaders keep paths as given, and the
# support module answers the realpath calls the container token is refused.
_NODE_FLAGS = ("--preserve-symlinks", "--preserve-symlinks-main", "--import")


class ReviewEnded(ProviderError):
    """A review that did not run to its end. `stage` names why, for the gate's failure stage."""

    def __init__(self, stage):
        super().__init__("official review runtime unavailable")
        self.stage = stage


def _remaining(end):
    seconds = end - monotonic()
    if seconds <= 0:
        raise ReviewEnded("review_interrupted")
    return seconds


class ReviewHost:
    """The product's background review: the reviewed Harness, the review profile, no network but its gate.

    The Harness starts from its official one-shot entry with the task on stdin.
    It holds no FundsTrace code; its model and its one tool are the gate's two
    HTTP routes. One review runs at a time. A failed or cancelled run never
    selects another release.
    """

    install = SimpleNamespace(revision=runtime.UPSTREAM)
    # The window the review profile declares for the recheck model. The gate
    # sizes prompts and source pages against it.
    context_window = wire.CONTEXT

    def __init__(self, files, node, profile, *, archive=None, unpack_root=None):
        self._files, self._node, self._profile = Path(files), Path(node), Path(profile)
        # A packaged tree: the archive is unpacked below `unpack_root` by `prepare`, before a review.
        self._archive = None if archive is None else Path(archive)
        self._unpack_root = None if unpack_root is None else Path(unpack_root)
        self._prepare_lock = Lock()
        self._cleaned = False
        self._failed = None
        self._failures = 0
        self.prepared = None
        self._guard = Lock()
        self._running = None
        self._cancelled = False
        # When `interrupt` last ended a review. It ends the run it finds and no later one.
        self._interrupted = None
        self._cli = None
        self._container = isolation.Container() if sys.platform == "win32" else None
        # What isolated the latest finished run. The gate copies it into that review's receipt.
        self.facts = None

    def _switched_on(self):
        return not self._cancelled and (sys.platform == "darwin" or sys.platform == "win32" and WINDOWS_REVIEW)

    @property
    def defer_tokenization(self):
        return self._container is not None

    def _verified(self):
        """The entry point. The files are checked once for this host; the profile before every review."""
        if not self._switched_on():
            raise ReviewEnded(UNAVAILABLE)
        if self._archive is not None:
            # A packaged tree is unpacked and checked by `prepare`; a review never runs on an unchecked one.
            if self._cli is None:
                self.prepare()
            if self._cli is None:
                raise ReviewEnded(UNAVAILABLE)
            try:
                runtime.verify_profile(self._profile)
            except ProviderError:
                # The next `prepare` checks the whole tree again and unpacks it anew if needed.
                self._cli = None
                raise ReviewEnded(UNAVAILABLE) from None
            return self._cli
        try:
            if self._cli is None:
                cli = runtime.verify(self._files, self._node, self._profile)
                if self._container is not None:
                    # Access for the container and the crash-report exclusion, once and outside any review.
                    self._container.prepare([str(self._files.absolute()), str(self._node.absolute())],
                                            str(self._node))
                self._cli = cli
            else:
                runtime.verify_profile(self._profile)
        except isolation.Unavailable as stopped:
            self.facts = {**stopped.facts, "stopped": stopped.reason}
            raise ReviewEnded(UNAVAILABLE) from None
        except ProviderError:
            raise ReviewEnded(UNAVAILABLE) from None
        return self._cli

    def available(self):
        """None when a review can start here, otherwise the reason. Starts no process.

        For a packaged tree this is the light answer: switched on, the archive present and no
        failure latched by `prepare`. The tree itself is unpacked and checked by `prepare`.
        """
        if self._archive is not None:
            if (not self._switched_on() or self._failed is not None or runtime.target() not in runtime.RECEIPTS
                    or not self._archive.is_file()):
                return UNAVAILABLE
            return None
        try:
            self._verified()
        except ReviewEnded as ended:
            return ended.stage
        return None

    def locations(self):
        """The checked tree {"files", "node", "profile"} once a review has prepared it, else None. Starts nothing.

        For a reader that runs the same Harness outside a review; it checks the tree again itself."""
        if self._cli is None or self._failed is not None or not self._switched_on():
            return None
        return {"files": self._files, "node": self._node, "profile": self._profile}

    def prepare(self):
        """Unpack the packaged review tree if needed, check every file of it, and let the container read it.

        Meant to be called before each review's provider exists, outside its time limit, by the
        one caller that also starts reviews (the model runtime's lease), never beside a running
        review: a failed check removes the tree. A tree that fails to unpack or check is removed
        and unpacked again, and the second failure in a row is latched; an unsupported target,
        a path too long, a full disk, a cancel or a container that cannot be prepared is latched
        at once. Once latched, `available()` reports the review unavailable until the
        application starts again. It never raises.
        """
        if self._archive is None or not self._switched_on() or self._failed is not None:
            return
        with self._prepare_lock:
            started = monotonic()
            try:
                facts = self._prepare()
            except _Latch as latch:
                self._failed, self._cli = latch.reason, None
                self.prepared = {"failed": latch.reason}
                if latch.facts is not None:
                    self.facts = {**latch.facts, "stopped": latch.reason}
                return
            except (OSError, ProviderError, ValueError):
                # Anything the steps below did not foresee still ends here, latched, and never reaches the caller.
                self._failed, self._cli = "prepare_failed", None
                self.prepared = {"failed": "prepare_failed"}
                return
            facts["prepare_seconds"] = round(monotonic() - started, 2)
            self.prepared = facts

    def _prepare(self):
        name = runtime.target()
        if name not in runtime.RECEIPTS:
            raise _Latch("unsupported")
        root = self._unpack_root
        folder = root / f"{runtime.ARCHIVE_FOLDER_PREFIX}{runtime.archive_id(name)}"
        marker = folder.with_name(folder.name + ".ok")
        files, profile = folder / "files", folder / "profile"
        facts = {"unpacked": False}
        if not self._cleaned:
            # Trees of earlier releases, once per run of the application; what cannot be removed now waits.
            _remove_trees(root, keep=(folder.name, marker.name))
            self._cleaned = True
        while True:
            if self._cancelled:
                raise _Latch("cancelled")
            fresh = False
            if not (marker.is_file() and folder.is_dir()):
                _remove_trees(root, keep=())
                try:
                    if len(str(folder)) + 1 + runtime.deepest_entry(self._archive) > runtime.MAX_PATH:
                        raise _Latch("path_too_long")
                    if shutil.disk_usage(_existing(root)).free < 2 * self._archive.stat().st_size:
                        raise _Latch("disk_full")
                    started = monotonic()
                    if not runtime.unpack(self._archive, _long(folder), lambda: self._cancelled):
                        _remove_tree(folder)
                        raise _Latch("cancelled")
                    facts.update(unpacked=True, unpack_seconds=round(monotonic() - started, 2))
                except (OSError, ProviderError, ValueError):
                    _remove_tree(folder)
                    self._count_failure("unpack_failed")
                    continue
                fresh = True
            started = monotonic()
            try:
                cli = runtime.verify(files, self._node, profile)
            except ProviderError:
                self._cli = None
                self._discard(folder, marker)
                self._count_failure("verify_failed")
                continue
            facts["verify_seconds"] = round(monotonic() - started, 2)
            if fresh:
                try:
                    marker.write_bytes(b"")
                except OSError:
                    self._discard(folder, marker)
                    self._count_failure("unpack_failed")
                    continue
            break
        if fresh or self._cli is None or self._files != files:
            self._files, self._profile, self._cli = files, profile, None
            if self._container is not None:
                started = monotonic()
                try:
                    # A new folder needs the container's access again: `run` checks it was prepared for these paths.
                    self._container.prepare([str(files.absolute()), str(self._node.absolute())], str(self._node))
                except isolation.Unavailable as stopped:
                    raise _Latch(stopped.reason, stopped.facts) from None
                facts["container_seconds"] = round(monotonic() - started, 2)
        self._cli = cli
        self._failures = 0
        return facts

    @staticmethod
    def _discard(folder, marker):
        _remove_tree(folder)
        try:
            marker.unlink(missing_ok=True)
        except OSError:
            pass

    def _count_failure(self, reason):
        self._failures += 1
        if self._failures >= 2:
            raise _Latch(reason)

    def check_cancelled(self):
        """A cancelled host can no longer authorize a model request already connecting."""
        with self._guard:
            if self._cancelled:
                raise ReviewEnded("review_interrupted")

    def cancel(self):
        """End the running review at once and refuse later ones. Safe from any thread."""
        with self._guard:
            self._cancelled = True
            if self._running is not None:
                _end(self._running)
        if self._container is not None:
            self._container.cancel()

    def interrupt(self):
        """End the review running now, and only that one: the next review is served as before.

        For a review that must give way (a conversation or a large write takes the model, the case
        was closed). Safe from any thread and never waits: it marks, kills and returns. A run that
        has begun but not yet started its process ends at the first check after this.
        """
        with self._guard:
            at = self._interrupted = monotonic()
            if self._running is not None:
                _end(self._running)
        if self._container is not None:
            # This instant, not the container's own later one: a review that began after it is not ended.
            self._container.interrupt(at)

    def _ended(self, start):
        # Under self._guard. Whether the run that began at `start` was cancelled or interrupted.
        return self._cancelled or self._interrupted is not None and self._interrupted >= start

    @contextmanager
    def _workspace(self):
        prefix = "funds-trace-official-review-"
        if self._container is None:
            with TemporaryDirectory(prefix=prefix) as dirname:
                yield Path(dirname).resolve()
            return
        # The Harness can create session files deeper than MAX_PATH. Keep
        # the extended path for Python's cleanup, never for Node or its URIs.
        self.facts = None
        temporary = None
        try:
            parent = Path(gettempdir()).resolve()
            temporary = TemporaryDirectory(prefix=prefix, dir=_long(parent))
            yield isolation.private_workspace(parent / Path(temporary.name).name)
        except InterruptedError:
            raise
        except (OSError, isolation.Unavailable):
            self.facts = {"stopped": "container_access"}
            raise ReviewEnded(UNAVAILABLE) from None
        finally:
            if temporary is not None:
                try:
                    temporary.cleanup()
                except OSError:
                    self.facts = {"stopped": "workspace_cleanup"}
                    raise ReviewEnded(UNAVAILABLE) from None

    def run(self, material, *, protocol, gate_port, client_key, page_choices, before_request, deadline=None,
            check_prompt=None, inspect_session: Callable[[Path, subprocess.CompletedProcess], None] | None = None):
        if protocol != wire.CHAT or not 1 <= gate_port <= 65535:
            raise ProviderError("unapproved official review transport")
        payload = material.encode()
        if not 1 <= len(payload) <= 65536:
            raise ProviderError("official review input outside local budget")
        start = monotonic()
        end = start + _SECONDS if deadline is None else min(start + wire.DECISION_SECONDS, deadline)
        _remaining(end)
        cli = self._verified()
        with self._workspace() as workspace:
            home, cache, empty = workspace / "home", workspace / "cache", workspace / "empty"
            profile = home / "profiles" / runtime.PROFILE
            for folder in (cache, empty, profile):
                folder.mkdir(parents=True, mode=0o700)
            for name, digest in runtime.PROFILE_FILES.items():
                shutil.copyfile(self._profile / name, profile / name)
                Artifact(profile / name, digest).verify()
            if self._container is not None:
                result = self._contained(workspace, cli, payload, gate_port, client_key, start, end, before_request,
                                         check_prompt)
                if inspect_session is not None:
                    inspect_session(workspace, result)
                return result
            sandbox = workspace / "review.sb"
            sandbox.write_text(_SANDBOX)
            command = [
                "/usr/bin/sandbox-exec", "-f", str(sandbox),
                "-D", f"FUNDS_TRACE_REVIEW_DIR={workspace}", "-D", f"FUNDS_TRACE_REVIEW_GATE=localhost:{gate_port}",
                str(self._node.absolute()), str(cli), "--profile", runtime.PROFILE,
            ]
            environment = {
                "HOME": str(empty), "DSH_HOME": str(home), "TMPDIR": str(cache), "XDG_CACHE_HOME": str(cache),
                "PATH": "/usr/bin:/bin", "DSH_TELEMETRY_DISABLED": "1",
                "FUNDS_TRACE_REVIEW_GATE": str(gate_port), "FUNDS_TRACE_REVIEW_KEY": client_key,
            }
            if before_request is not None:
                before_request()
            try:
                with self._guard:
                    if self._cancelled:
                        raise ReviewEnded(UNAVAILABLE)
                    if self._ended(start):
                        raise ReviewEnded("review_interrupted")
                    if self._running is not None:
                        raise ProviderError("official review host is busy")
                    self.facts = None
                    environment["FUNDS_TRACE_REVIEW_MS"] = str(max(1, int(_remaining(end) * 1000)))
                    process = self._running = subprocess.Popen(
                        command, cwd=empty, env=environment, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE, start_new_session=True)
                try:
                    output, errors = process.communicate(payload, timeout=_remaining(end))
                except (subprocess.TimeoutExpired, ReviewEnded):
                    # Process creation itself can exhaust the remaining grant.
                    # Reap without sending any of the review material then.
                    _end(process)
                    process.communicate()
                    raise ReviewEnded("review_interrupted") from None
                finally:
                    with self._guard:
                        self._running = None
                        # A process the Harness started must not outlive its review.
                        _end(process)
                        if self._ended(start):
                            raise ReviewEnded("review_interrupted")
            except OSError:
                raise ProviderError("official review runtime unavailable") from None
            result = subprocess.CompletedProcess(command, process.returncode, output, errors)
            self.facts = result.facts = {"isolation": "macos-sandbox", "profile": runtime.PROFILE,
                                         "harness": runtime.VERSION}
            if inspect_session is not None:
                inspect_session(workspace, result)
            return result


    def _contained(self, workspace, cli, payload, gate_port, client_key, began, end, before_request, check_prompt):
        """The same review inside the Windows container. The support files run from the review's own folder."""
        support = workspace / "support"
        support.mkdir()
        for name, digest in runtime.SUPPORT_FILES.items():
            shutil.copyfile(self._profile.parent / name, support / name)
            Artifact(support / name, digest).verify()
        for name in ("empty", "roaming", "local"):
            (workspace / name).mkdir(exist_ok=True)
        node = str(self._node.absolute())
        start = [node, *_NODE_FLAGS, (support / "realpath.mjs").as_uri()]
        extra = {
            "HOME": str(workspace / "empty"), "APPDATA": str(workspace / "roaming"),
            "LOCALAPPDATA": str(workspace / "local"), "DSH_HOME": str(workspace / "home"),
            "DSH_TELEMETRY_DISABLED": "1", "FUNDS_TRACE_REVIEW_KEY": client_key,
        }
        if before_request is not None:
            before_request()
        with self._guard:
            if self._cancelled:
                raise ReviewEnded(UNAVAILABLE)
            if self._ended(began):
                raise ReviewEnded("review_interrupted")
            if self._running is not None:
                raise ProviderError("official review host is busy")
            self.facts = None
            extra["FUNDS_TRACE_REVIEW_MS"] = str(max(1, int(_remaining(end) * 1000)))
            self._running = self._container
        try:
            done = self._container.run(
                relay=[*start, str(support / "relay.mjs")],
                harness=[*start, str(cli), "--profile", runtime.PROFILE], payload=payload,
                folder=str(workspace), readable=[str(self._files.absolute()), node], extra=extra,
                gate_port=gate_port, deadline=end, before_request=before_request, check_prompt=check_prompt,
                started=began)
        except isolation.Unavailable as stopped:
            # The receipt of a review that never ran is not written; the facts say why, without paths or values.
            self.facts = {**stopped.facts, "stopped": stopped.reason}
            raise ReviewEnded("review_interrupted" if stopped.reason in ("cancelled", "deadline")
                              else UNAVAILABLE) from None
        finally:
            with self._guard:
                self._running = None
        facts = {**done.facts, "profile": runtime.PROFILE, "harness": runtime.VERSION}
        with self._guard:
            ended = self._ended(began)
        if done.returncode is None or ended:
            self.facts = facts
            raise ReviewEnded("review_interrupted")
        result = subprocess.CompletedProcess(start, done.returncode, done.stdout, done.stderr)
        self.facts = result.facts = facts
        return result


class _Latch(Exception):
    """`prepare` stops for good: the reason is latched and the review reported unavailable."""

    def __init__(self, reason, facts=None):
        super().__init__(reason)
        self.reason, self.facts = reason, facts


def _long(path):
    """The Windows long-path form, for Python's own file operations only."""
    text = str(Path(path).absolute())
    return "\\\\?\\" + text if sys.platform == "win32" and not text.startswith("\\\\") else text


def _existing(path):
    path = Path(path).absolute()
    while not path.exists() and path.parent != path:
        path = path.parent
    return path


def _remove_tree(folder):
    shutil.rmtree(_long(folder), ignore_errors=True)


def _remove_trees(root, keep):
    """Remove review trees and their markers but the names in `keep`; what cannot be removed now waits."""
    try:
        entries = list(Path(root).iterdir())
    except OSError:
        return
    for entry in entries:
        if entry.name.startswith(runtime.ARCHIVE_FOLDER_PREFIX) and entry.name not in keep:
            if entry.is_dir() and not entry.is_symlink():
                _remove_tree(entry)
            else:
                try:
                    entry.unlink()
                except OSError:
                    pass


def _end(process):
    if isinstance(process, isolation.Container):
        # The container's Job is ended by its own cancel.
        return
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def create_review_host(review):
    """The product's review host for the runtime the desktop host hands over.

    The installed application sends `{"archive", "unpackRoot", "node"}`: the packaged review
    tree, the folder it is unpacked into by `ReviewHost.prepare`, and the review's Node.
    `{"runtime", "node"}` names a review subset already staged as a folder (development and
    tests), with the profile and the two support files beside it, as in `desktop/review-runtime`.
    """
    if "archive" in review:
        # The installed tree: unpacked below `unpackRoot` into `v-<id>` (files/, profile/, support files).
        root = Path(review["unpackRoot"])
        name = runtime.target()
        # On a target without receipts `prepare` latches the review unavailable before it touches the folder.
        identity = runtime.archive_id(name) if name in runtime.RECEIPTS else "unsupported"
        folder = root / f"{runtime.ARCHIVE_FOLDER_PREFIX}{identity}"
        return ReviewHost(folder / "files", review["node"], folder / "profile", archive=review["archive"],
                          unpack_root=root)
    files = Path(review["runtime"])
    return ReviewHost(files, review["node"], files.parent / "profile")
