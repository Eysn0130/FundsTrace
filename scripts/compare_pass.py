"""把产品读到的每条查询在 DuckDB 的 statistics_propagation 开、关两种设置下各跑一次，逐行对比并计时。

只在案件库的副本上跑（会在副本里新建一张画布）：
    .venv/bin/python compare_pass.py <检出目录> <数据目录副本> <输出.json> [案件号 ...]
不给案件号时跑全部有流水的案件。输出只有代码位置、行数、耗时和差异类别，不含任何案件内容、账号、金额或查询参数。
设置由本脚本自己切换，检出目录用哪个提交都行；请用独立的数据目录副本，不要指向正在使用的库。
"""
import contextlib, collections, json, os, re, sys, threading, time, traceback, warnings

repo, data, out, *chosen = sys.argv[1:]
os.environ["FUND_DATA_DIR"] = data
os.environ.setdefault("MPLCONFIGDIR", os.path.join(os.environ.get("TMPDIR", "/tmp"), "mpl-compare"))
sys.path.insert(0, repo)
warnings.filterwarnings("ignore")
from fastapi.testclient import TestClient  # noqa: E402
from app import db  # noqa: E402
from app.main import app  # noqa: E402

PASS = "statistics_propagation"
state = threading.local()
sites = collections.defaultdict(lambda: {"runs": 0, "differ": 0, "kinds": set(), "rows": [], "on_s": 0.0, "off_s": 0.0})
failures = collections.Counter()


def canonical(value):
    if isinstance(value, (list, tuple)):
        return "[" + ",".join(sorted(canonical(item) for item in value)) + "]"
    if isinstance(value, dict):
        return "{" + ",".join(f"{key}:{canonical(value[key])}" for key in sorted(value, key=str)) + "}"
    return repr(value)


def rows(connection, policy, sql, params, most=None):
    connection.execute("set disabled_optimizers=?", [policy])
    started = time.monotonic()
    try:
        answer = connection.execute(sql, params)
        # A lost limit can return a whole case: one row too many already tells.
        found = answer.fetchall() if most is None else answer.fetchmany(most + 1)
    except Exception as error:  # noqa: BLE001 - only the class is reported
        return None, type(error).__name__, time.monotonic() - started
    return found, None, time.monotonic() - started


def compare(sql, params, site):
    head = re.sub(r"^\s*(--[^\n]*\n\s*)*", "", sql)[:8].lower()
    if (getattr(state, "busy", False) or not head.startswith(("select", "with", "from"))
            or re.search(r"\b(insert into|update|delete from|nextval)\b", sql, re.I)):
        return
    state.busy = True
    snapshot = db.in_read_snapshot()
    try:
        with contextlib.nullcontext() if snapshot else db._lock:
            connection = db._read_state.connection if snapshot else db.con()
            current = connection.execute("select current_setting('disabled_optimizers')").fetchone()[0]
            others = [name for name in current.split(",") if name and name != PASS]
            try:
                off, off_error, off_s = rows(connection, ",".join([*others, PASS]), sql, params)
                on, on_error, on_s = rows(connection, ",".join(others), sql, params, None if off is None else len(off))
            finally:
                connection.execute("set disabled_optimizers=?", [current])
        entry = sites[site]
        entry["runs"] += 1
        entry["on_s"] += on_s
        entry["off_s"] += off_s
        kind = None
        if on_error or off_error:
            kind = f"error on={on_error} off={off_error}" if on_error != off_error else None
        elif len(on) != len(off):
            kind = "rows"
        elif sorted(map(canonical, on)) != sorted(map(canonical, off)):
            # An unordered limit may take other rows; everything else is a different answer.
            kind = "values with limit" if re.search(r"\blimit\b", sql, re.I) else "values"
        if kind:
            entry["differ"] += 1
            entry["kinds"].add(kind)
            if len(entry["rows"]) < 5:
                entry["rows"].append([None if on is None else f">{len(off)}" if off is not None and len(on) > len(off) else len(on),
                                      None if off is None else len(off)])
    except Exception as error:  # noqa: BLE001
        failures[type(error).__name__] += 1
    finally:
        state.busy = False


def where():
    found = []
    for frame in reversed(traceback.extract_stack()[:-2]):
        name = frame.filename.replace("\\", "/")
        if "/app/" in name and not name.endswith("/app/db.py"):
            found.append(f"{name.rsplit('/app/', 1)[1]}:{frame.lineno}:{frame.name}")
            if len(found) == 2:
                break
    return " < ".join(found) or "script"


def wrap(name):
    inner = getattr(db, name)

    def outer(sql, params=None):
        answer = inner(sql, params)
        compare(sql, list(params) if params else [], where())
        return answer
    setattr(db, name, outer)


VIEWS = ("source_effective_flows", "source_visible_flows", "effective_flows", "effective_visible_flows", "ledger_key_flows")


def views(case):
    """Each money view whole (a digest of every row) and the shapes the defect breaks."""
    for view in VIEWS:
        for label, sql in {
            "全部行": f"select count(*),sum(hash(t)::hugeint) from {view} t where case_id=?",
            "分币种合计": f"select currency,count(*),sum(amount),min(amount),max(amount) from {view} where case_id=? group by 1",
            "分付款户合计": f"select payer_account,currency,count(*),sum(amount) from {view} where case_id=? group by 1,2",
            "合计大于零的户": f"select payer_account from {view} where case_id=? group by 1 having sum(amount)>0",
            "计数大于零的户": f"select payer_account from {view} where case_id=? group by 1 having sum(case when amount>=0 then 1 else 0 end)>0",
            "取一行": f"select id from {view} where case_id=? limit 1",
            "排序取七行": f"select id from {view} where case_id=? order by id limit 7",
        }.items():
            compare(sql, [case], f"视图 {view} {label}")


def fill(value, name):
    return {"case_id": value["case"], "cid": value["case"], "canvas_id": value["canvas"], "account": value["account"],
            "flow_id": value["flow"], "anchor_id": value["flow"], "limit": 7, "page": 1, "page_size": 50}.get(name)


report = {"cases": 0, "routes": collections.Counter()}
with TestClient(app, raise_server_exceptions=False) as client:
    with contextlib.suppress(Exception):
        from app import account_identity
        account_identity.wait_idle(3600)
    if not chosen:
        chosen = [row["id"] for row in db.q_raw("select distinct case_id id from flows order by 1")]
    for name in ("q", "q_raw"):
        wrap(name)
    paths = client.get("/openapi.json").json()["paths"]
    for case in map(int, chosen):
        report["cases"] += 1
        views(case)
        anchors = db.q_raw("""select id,self_account account from effective_visible_flows where case_id=? and amount>0
            and coalesce(payer_account,'')<>'' and coalesce(payee_account,'')<>'' order by hash(id) limit 5 offset 0""", [case])
        if not anchors:
            continue
        canvas = client.post("/api/canvases/save", json={"case_id": case, "name": "对比", "snapshot": {}}).json()["canvas_id"]
        client.post("/api/track", json={"case_id": case, "flow_ids": [row["id"] for row in anchors], "canvas_id": canvas})
        for index, anchor in enumerate(anchors):
            value = {"case": case, "canvas": canvas, "flow": anchor["id"], "account": anchor["account"]}
            for path, operations in sorted(paths.items()):
                if "get" not in operations or re.search(r"export|template|model|knowledge|agent|photo|license|update|jobs", path):
                    continue
                # The case's own pages once; what hangs on one record or account for each of the 5.
                wanted = [item for item in operations["get"].get("parameters", []) if item["in"] == "path" or item.get("required")
                          or item["name"] in ("case_id", "canvas_id", "account")]
                if index and not {"flow_id", "anchor_id", "account"} & {item["name"] for item in wanted}:
                    continue
                known = {item["name"]: fill(value, item["name"]) for item in wanted}
                if None in known.values():
                    continue
                url = path
                for item in wanted:
                    if item["in"] == "path":
                        url = url.replace("{" + item["name"] + "}", str(known[item["name"]]))
                answer = client.get(url, params={item["name"]: known[item["name"]] for item in wanted if item["in"] == "query"})
                report["routes"][f"{answer.status_code}"] += 1
            print(f"第 {report['cases']}/{len(chosen)} 个案件，第 {index + 1}/{len(anchors)} 笔，已比 {sum(item['runs'] for item in sites.values())} 条",
                  flush=True)

lines = [{"site": site, "runs": item["runs"], "differ": item["differ"], "kinds": sorted(item["kinds"]), "rows_on_off": item["rows"],
          "on_s": round(item["on_s"], 2), "off_s": round(item["off_s"], 2)} for site, item in sites.items()]
result = {"cases": report["cases"], "routes": dict(report["routes"]), "statements": sum(item["runs"] for item in lines),
          "failures": dict(failures), "different": [item for item in lines if item["differ"]],
          "slower_than_a_fifth": sorted((item for item in lines if item["on_s"] >= .5 and item["off_s"] > 1.2 * item["on_s"]),
                                        key=lambda item: item["on_s"] - item["off_s"]),
          "seconds_on": round(sum(item["on_s"] for item in lines), 1), "seconds_off": round(sum(item["off_s"] for item in lines), 1)}
with open(out, "w", encoding="utf-8") as target:
    json.dump(result, target, ensure_ascii=False, indent=1)
print(f"共 {result['statements']} 条，开 {result['seconds_on']} 秒、关 {result['seconds_off']} 秒；不同的位置 {len(result['different'])} 处，见 {out}")
