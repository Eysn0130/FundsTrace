"""Time a synthetic original-sheet view in a fresh process, with the current native switches."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
from statistics import median
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from types import SimpleNamespace


def _fingerprint(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _make(path, rows, headers):
    with path.open("xb") as f:
        f.write((",".join(headers) + "\n").encode())
        for index in range(rows):
            t = index * 317 % 86400
            label = "SYN-KEY-AB" if index % 997 == 0 else "SYN-PAY"
            f.write((f"SYN,2025-02-03 {t // 3600:02}:{t // 60 % 60:02}:{t % 60:02},"
                     f"{label},0001.00,{index:07}\n").encode())


def _check(ok):
    if not ok:
        raise RuntimeError("Unexpected physical row, search match or display order")


def _sample(folder, n):
    # Load the same registered service as the application, only inside the temporary scope.
    os.environ["FUND_DATA_DIR"] = str(folder / "empty")
    from app import db, native
    from app.services import original_table as sheet

    _check(db.DATA_DIR.resolve() == (folder / "empty").resolve())
    headers = ["交易账号", "交易时间", "摘要", "金额", "序号"]
    path = folder / "synthetic.csv"
    _make(path, n, headers)
    source = dict(member_path="synthetic.csv", encoding="utf-8", suffix=".csv",
                  parser_version="funds-trace-table-v69")
    document = dict(header_row=1, header_rows=[1], columns=headers)
    fields = [dict(header_row=1, field="trade_time", column_index=2, column=headers[1])]
    physical = n * 4 // 5 + 2
    evidence, results, times = [], {}, {}

    def request(text="", hit=0):
        return SimpleNamespace(center=None, query=text, hit=hit)

    def elapsed(start):
        return round((perf_counter_ns() - start) / 1e6, 3)

    with path.open("rb") as stream:
        start = perf_counter_ns()
        with sheet._from_stream(stream, source, document, fields, {1}, None, {}) as view:
            initial = view.page(physical, request())
            times["open_ms"] = elapsed(start)
            _check(initial["count"] == n)
            _check(initial["rows"][initial["anchor"] - initial["offset"]]["line"] == physical)
            _check(view.value(initial["anchor"], 4)["value"] == f"{physical - 2:07}")
            evidence.append(_fingerprint(initial))
            for key, text, count, col in (
                    ("dense", "sYn-", n, 2), ("numeric", "0001.00", n, 3),
                    ("sparse", "Key-aB", (n + 996) // 997, 2),
                    ("absent", "ZZZ-no-such", 0, None), ("original", "交易时间", 1, 1)):
                start = perf_counter_ns()
                first = view.page(physical, request(text))
                times[key + "_ms"] = elapsed(start)
                _check((first["match"] or {}).get("total", 0) == count)
                results[key] = [_fingerprint(first), sha256(view.last_hits[1].tobytes()).hexdigest()]
                if count:
                    start = perf_counter_ns()
                    last = view.page(physical, request(text, count - 1))
                    times[key + "_last_ms"] = elapsed(start)
                    _check(last["match"]["column"] == col and last["match"]["index"] == count - 1)
                    results[key].append(_fingerprint(last))

            _check(len(view.rank) == len(view.order) == n)
            previous = (-1, -1)
            for rank, index in enumerate(view.order):
                label = index * 317 % 86400, index
                _check(label > previous and view.rank[index] == rank)
                previous = label
            evidence.extend(sha256(a.tobytes()).hexdigest() for a in (
                view.order, view.rank, view.physical, view.offsets))
            checksum = _fingerprint([evidence, results])
            view.page(physical, request("sYn-"))
            series, samples = [], []
            visits = [0, n - 1, n // 2, 17, 1024, 11417 % n] + [(i * 31337) % n for i in range(122)]
            for rank in visits:
                start = perf_counter_ns()
                hit = view.page(physical, request("sYn-", rank))
                samples.append(elapsed(start))
                _check(hit["match"]["index"] == hit["match"]["rank"] == rank)
                _check(hit["rows"][rank - hit["offset"]]["line"] == view.physical[view.order[rank]])
                series.append(_fingerprint(hit))
            times.update(navigation_median_ms=median(samples), navigation_p95_ms=sorted(samples)[121],
                         navigation_max_ms=max(samples))
            results["navigation"] = _fingerprint(series)
            return dict(rows=n, platform=sys.platform, module=getattr(native.module, "SOURCES", None),
                        fast_csv=view.accelerated, index_enabled=bool(sheet._kernel("original_hit_order")),
                        digest=checksum, navigation_digest=_fingerprint([evidence, results]), times=times)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=1_000_000)
    args = parser.parse_args()
    if not 2_000 <= args.rows < 1_048_576:
        parser.error("rows must be 2,000 to 1,048,575")
    with TemporaryDirectory(prefix="original-sheet-synthetic-") as directory:
        print(json.dumps(_sample(Path(directory), args.rows), sort_keys=True))
