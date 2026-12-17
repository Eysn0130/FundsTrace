"""Archive member names written without the UTF-8 flag are shown as written; the member path stays raw.
Synthetic archives only."""
import io
import struct
import zipfile
import zlib

from app import table_archive
from test_automatic_table_import import preview

LEDGER = "交易时间,交易金额,借贷标志,本方账号,交易对方账号\n2026-01-01 10:00:00,10.00,进,SYN-A,SYN-B\n"


def archive(members, *, unicode_field=None, field_crc=None):
    """A zip whose member names are the given bytes, with no UTF-8 flag (as Windows tools write GBK)."""
    buffer, swaps = io.BytesIO(), []
    with zipfile.ZipFile(buffer, "w") as handle:
        for n, (raw, data) in enumerate(members):
            stand_in = (f"M{n:02d}" + "x" * len(raw))[:len(raw)]
            info = zipfile.ZipInfo(stand_in)
            if unicode_field is not None:
                name = unicode_field.encode()
                crc = zlib.crc32(raw) if field_crc is None else field_crc
                info.extra = struct.pack("<HHBI", 0x7075, 5 + len(name), 1, crc) + name
            handle.writestr(info, data)
            swaps.append((stand_in.encode(), raw))
    blob = buffer.getvalue()
    for stand_in, raw in swaps:
        assert blob.count(stand_in) == 2
        blob = blob.replace(stand_in, raw)
    return blob


def infos(blob):
    return zipfile.ZipFile(io.BytesIO(blob)).infolist()


def test_a_gbk_name_is_shown_as_written():
    [info] = infos(archive([("合成账户/流水.csv".encode("gbk"), b"")]))
    assert info.filename != "合成账户/流水.csv" and table_archive.display_name(info) == "合成账户/流水.csv"


def test_utf8_bytes_without_the_flag_and_the_unicode_path_field():
    [plain] = infos(archive([("合成流水.csv".encode("utf-8"), b"")]))
    assert table_archive.display_name(plain) == "合成流水.csv"
    [field] = infos(archive([("ABC.csv".encode(), b"")], unicode_field="合成字段.csv"))
    assert table_archive.display_name(field) == "合成字段.csv"
    # A field written for another name (the header was renamed since) is not used.
    [stale] = infos(archive([("合成流水.csv".encode("gbk"), b"")], unicode_field="合成字段.csv", field_crc=1))
    assert table_archive.display_name(stale) == "合成流水.csv"


def test_a_flagged_or_plain_name_is_shown_as_read():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as handle:
        handle.writestr("合成标记.csv", b"")
        handle.writestr("ascii.csv", b"")
    flagged, ascii_name = infos(buffer.getvalue())
    assert flagged.flag_bits & 0x800 and table_archive.display_name(flagged) == "合成标记.csv"
    assert table_archive.display_name(ascii_name) == "ascii.csv"
    # Bytes that are neither UTF-8 nor GB18030 stay as zip read them.
    [odd] = infos(archive([(b"\x81\x30.csv", b"")]))
    assert table_archive.display_name(odd) == odd.orig_filename


def test_the_preview_lists_written_names_beside_raw_member_paths(client, make_case):
    blob = archive([(name.encode("gbk"), LEDGER.encode("gbk")) for name in ("合成甲.csv", "合成乙/流水.csv")])
    view = preview(client, make_case("gbk names"), blob, filename="synthetic.zip")
    summary = view["table_summary"]
    paths = [member["member_path"] for member in summary["members"]]
    assert sorted(summary["member_names"].values()) == ["合成乙/流水.csv", "合成甲.csv"]
    assert sorted(summary["member_names"]) == sorted(paths) and "合成甲.csv" not in paths
    assert summary["accepted"] == 2
