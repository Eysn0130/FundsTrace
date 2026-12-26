"""逐路径清点：整列核证单独作准时，会不会认错列，还剩几列要问模型。

只在隔离数据目录里预览原件，不入账、不启动模型、不连接业务库。用于决定
``calibration.RULE_PATHS`` 开哪几条：某条路径要有 300 道反例、放行为零才能开。

    TMPDIR=<构建盘目录> python scripts/rule_path_census.py count <文件或目录>... --output 计数.json \\
        [--remaining <仓库外>/剩余题.json] [--detail <仓库外>/放行位置.jsonl] \\
        [--renamed <仓库外>/陌生表头题.json]

反例：取规则已按表头认定用途的表区，把某个用途的真列拿掉，给另一列换上这个用途认得的表头，再交核证。
真列也这样换一次表头，看核证认不认得出。同一表头族每条路径最多取 5 个表区；``capped`` 按每族最多计 5 道。
换上去的列多数内容就装不下这个用途（户名、柜员号当金额），拦下它们说明不了什么；``near_columns``、``near_capped`` 只计
整列内容都装得下的反例，还差几道（``missing``）按它算。
交易时间的四条规则路径（``whole_column``、``only_date`` 和带 ``unfamiliar_`` 的两条）都要表头写明是本笔交易才成立，换表头
试不出它们会不会认错：``by_given_heading`` 是只凭换上的表头才放行的列，按路径分计，不算试过，也不算过关；
``other_day_by_heading`` 是原表头就写明是交易时间、日子却与真列不同的列。这四条路径都要另把真件里的表头逐一看过才能谈开，
``near_capped`` 够数不等于可以开。
``same_values`` 是那一列与真列逐行相同，认了也不改变读数，另计。

``missed`` 是真列没认出的原因：核证的原因码，或与它并列、排除不掉的列（按表头认得的用途计，认不得的记 unfamiliar）。
``unread`` 是没有读成流水表的原件里各行的原因码。

``--renamed`` 另把每张表的金额列、日期列表头逐一改成规则不认得的写法，再从头预览：表开不开、列问不问、核证认不认，
并写出这些题和它们的真值（同名加 .truth.json）。这是陌生表头上“模型加核证”能多办几列的开发题，``models`` 用 ``--truth`` 读它。

计数结果只有路径、数目和原因码。``--remaining`` 是核证定不了、仍要问模型的题，**含原表内容**，
只能留在本机，用完即删；``--detail`` 只有文件序号和行列位置。

剩余题可直接交给三个模型作答（同一台电脑）：

    python scripts/model_portability_probe.py --server ... --role d1-2b --model ... --questions 剩余题.json --run 4 --out a.json
    （--role d3-nano、--role qwen35-9b 各一遍；复核模型另加 --backwards 再跑一遍，选项倒序）
    python scripts/rule_path_census.py models 剩余题.json a.json b.json c.json [--backwards d.json] [--truth 真值.json]

``models`` 分四档报题数，给了真值再报对几题、错几题：``firsts_sure`` 两份首判同选且把握都不低于 0.75；``review_sure``
复核正反两种次序同选、领先都不低于 1.0（没有倒序那份时，单序领先不低于 2.0）；``three_agree_sure`` 两者都成立且同选；
``estimate`` 是离线估算：首判过线的听首判，其余听复核。成品另要求过该单元登记的门槛，复核还要带查证重答并有引证，
所以这个数不等于成品能写回的数，只用来看值不值得标定。
真值为 {题号: 标准字段 | "NEW" | "NONE"}，或 {题号: {"truth": 同前, "proved": [核证通过的字段]}}；后一种另报模型选定且核证通过、
也就是有可能写回的有几题。
"""
import argparse
from collections import Counter, defaultdict
import hashlib
from html import escape
import io
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time
import warnings
import zipfile

SUFFIXES = {".csv", ".txt", ".tsv", ".xlsx", ".xls", ".zip", ".rar", ".7z"}
# 每个用途两三种核证认得、规则还不直接认的表头。
HEADINGS = {
    "amount": ("本笔发生额", "账面金额", "实际金额"),
    "income_amt": ("本笔转入金额", "入账额", "贷方金额"),
    "expense_amt": ("本笔转出金额", "出账额", "借方金额"),
    "balance": ("本次余额", "结存余额", "交易后余额"),
    # 后三种是规则不登记、但表头自己写明是本笔交易的：走 unfamiliar_ 的两条路径。
    "trade_time": ("本次日期", "发生时间", "业务时间戳", "款项发生日", "走账日期", "TXN_WHEN"),
    "time_part": ("业务时点", "本笔时分秒", "交易时刻"),
    "currency": ("记账币种", "交易货币代码", "资金币别"),
}
# 规则与近义词表都不认得的写法，用来看表开不开、模型认不认。
UNFAMILIAR = {
    "amount": ("钱数", "本笔款额", "动用款项", "数目", "TXN_VAL"),
    "trade_time": ("款项发生时间", "走账日期", "动帐时点", "TXN_WHEN", "经办日"),
}
FAMILY_REGIONS = FAMILY_COUNTED = 5
NEEDED = 300
THRESHOLD, LEAD, BOTH_ORDERS = .75, 2.0, 1.0


_CLOCK = re.compile(r"\d{1,2}[:：]\d{2}(?:[:：]\d{2}(?:\.\d+)?)?|\d{6}")


def told(region):
    """分成两列写的日期和时间，规则都记作交易时间；只写时刻的那列是时间列。"""
    clocks = [column for column, use in region.decided.items() if use == "trade_time"
              and (written := [text for cell in region.cells.get(column, ()) if (text := str(cell or "").strip())])
              and all(_CLOCK.fullmatch(text) for text in written)]
    return region._replace(decided={**region.decided, **dict.fromkeys(clocks, "time_part")})


def swaps(region, field, covers, open_uses):
    """(列号, 是否真列, 换过表头的表区)：真列各一次，其余有内容、用途不是它的列各一次。"""
    covered = covers[field]
    true = [column for column, use in region.decided.items() if use == field]
    if not true:
        return
    for position, column in enumerate(sorted(region.cells)):
        use = region.decided.get(column)
        if not any(str(text or "").strip() for text in region.cells[column]):
            continue
        # 表头本来就像这个用途而规则没认的，真假不知道，不当反例。
        if use is None and field in open_uses(region.headings.get(column, "")):
            if field == "trade_time" and not _same(region, column, field):
                yield column, None, region
            continue
        words = HEADINGS[field]
        gone = {n for n, other in region.decided.items() if other in covered and n != column}
        yield column, column in true, region._replace(
            headings={**{n: text for n, text in region.headings.items() if n not in gone},
                      column: words[position % len(words)]},
            cells={n: texts for n, texts in region.cells.items() if n not in gone},
            decided={n: other for n, other in region.decided.items() if n not in gone and n != column})


def _same(region, column, field):
    """这一列与真列的读数是否逐行相同：时间不论写法，日期与时刻分列的合起来比；币种空格即人民币。"""
    from app import table_financial, table_import

    def written(n):
        texts = [str(text or "").strip() for text in region.cells[n]]
        if field == "currency":
            return [table_import._source_currency(text) if text else "CNY" for text in texts]
        if field != "trade_time":
            return texts
        clocks = [other for other, use in region.decided.items() if use == "time_part"]
        found = []
        for i, text in enumerate(texts):
            stamp = table_import._time(text) if text else None
            if stamp is not None and table_import._date_only(text) and len(clocks) == 1 and (
                    clock := table_financial.clock(str(region.cells[clocks[0]][i] or "").strip())):
                stamp = stamp.combine(stamp.date(), clock)
            found.append(text if stamp is None else stamp.replace(microsecond=0))
        return found

    return any(use == field and written(n) == written(column) for n, use in region.decided.items())


def _why(check, region, open_uses):
    """真列没认出的原因码；有别的列排除不掉时，写明那些列是什么。"""
    rivals = [int(item.rival.split(":")[1]) for item in check.exclusions if not item.excluded]
    if not rivals:
        return {check.reason: 1}
    return {"beside:" + (",".join(open_uses(region.headings.get(column, ""))) or "unfamiliar") for column in rivals}


class Census:
    def __init__(self):
        self.paths = {field: Counter() for field in HEADINGS}
        self.families, self.near = defaultdict(Counter), defaultdict(Counter)
        self.regions = Counter()
        self.natural, self.reasons, self.files, self.unread = Counter(), Counter(), Counter(), Counter()
        self.missed = {field: Counter() for field in HEADINGS}
        self.renamed, self.renamed_families = {field: Counter() for field in UNFAMILIAR}, Counter()
        self.passed, self.remaining, self.unfamiliar, self.truth = [], [], [], {}

    def region(self, family, region, verify, covers, open_uses, place, holds):
        if self.regions[family] >= FAMILY_REGIONS:
            return
        self.regions[family] += 1
        region = told(region)
        for field in HEADINGS:
            found = self.paths[field]
            for column, true, changed in swaps(region, field, covers, open_uses):
                if true is None:
                    # 表头本来就认作交易时间、日子却与真列不同：规则在真列缺席时会认它。真假要人看，不算过关。
                    found["other_day_by_heading"] += 1
                    continue
                check = verify(changed, field, column)
                status = check.status
                if true:
                    found["true_columns"] += 1
                    found["true_supported"] += status == "supported"
                    if status == "supported" and check.path:
                        found["true_on:" + check.path.split("__")[1]] += 1
                    if status != "supported":
                        self.missed[field].update(_why(check, changed, open_uses))
                    continue
                if status == "supported" and _same(region, column, field):
                    found["same_values"] += 1
                    continue
                if status == "supported" and field == "trade_time":
                    # 这条路径的依据就是表头写明了本笔交易，换上去的表头不能算数：换回原表头再核一次。
                    found["by_given_heading"] += 1
                    found["by_given_heading:" + check.path.split("__")[1]] += 1
                    own = changed._replace(headings={**changed.headings, column: region.headings.get(column, "")})
                    check = verify(own, field, column)
                    if (status := check.status) != "supported" or (check.path or "").endswith("heading_answered"):
                        continue  # 拦下它的是表头，不是核证，不计作反例；表头要靠作答的，规则不写
                found["wrong_columns"] += 1
                found["wrong_" + status] += 1
                if status == "supported" and check.path:
                    found["wrong_on:" + check.path.split("__")[1]] += 1
                self.families[field][family] += 1
                # 交易时间的列只有编号写着日子的，才试得出核证拦不拦得住。
                if holds(changed, field, column) and (field != "trade_time" or status == "supported"
                                                      or check.reason == "assessed_rows_state_another_day"):
                    found["near_columns"] += 1
                    self.near[field][family] += 1
                if status == "supported":
                    self.passed.append({**place, "field": field, "column": column})

    def report(self):
        rows = {}
        for field, found in self.paths.items():
            capped, near = (sum(min(FAMILY_COUNTED, count) for count in fed[field].values()) for fed in (self.families, self.near))
            rows[field] = {**found, "near_columns": found["near_columns"], "capped": capped, "near_capped": near, "missing": max(0, NEEDED - near),
                           "families": len(self.families[field]), "wrong_supported": found["wrong_supported"]}
        return {"files": dict(self.files), "unread": dict(self.unread), "header_families": len(self.regions), "paths": rows,
                "missed": {field: dict(found) for field, found in self.missed.items() if found},
                "asked": dict(self.natural), "skipped": dict(self.reasons),
                "renamed": {field: dict(found) for field, found in self.renamed.items() if found}}


def _natural(census, asks, regions, verify, text_uses, question, name):
    """这份预览自己要问的列：核证能唯一认定的，按表头认的，剩下的。"""
    chosen = defaultdict(list)
    for position, key, columns, scope, headings in asks:
        region = regions(scope)
        column = int(key[2][1:])
        fields = [field for field in scope["fields"] if region and verify(region, field, column).supported]
        chosen[key[:2]].append((position, column, fields, columns, scope, headings))
    for cells in chosen.values():
        uses = Counter(field for _p, _c, fields, *_rest in cells for field in fields)
        for position, column, fields, columns, scope, headings in cells:
            census.natural["columns"] += 1
            told = text_uses(headings[column], scope["fields"])
            if len(fields) == 1 and uses[fields[0]] == 1:
                census.natural["verified:" + fields[0]] += 1
            elif len(told) == 1:
                census.natural["heading:" + told[0]] += 1
            else:
                census.natural["remaining"] += 1
                census.natural["remaining:" + ",".join(sorted(scope["fields"]))] += 1
                asked = question(column, columns, scope)
                if not isinstance(asked, str):
                    census.remaining.append(_packet(f"{name}:{position.split(':', 1)[1]}", asked))


def _reworded(name, data, old, new):
    """同一份原件，只把一格表头改成另一种写法；改不准就不改。"""
    if name.lower().endswith(".xlsx"):
        source, target, found = zipfile.ZipFile(io.BytesIO(data)), io.BytesIO(), 0
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as packed:
            for item in source.infolist():
                part = source.read(item)
                if item.filename.endswith(".xml"):
                    before, after = (f">{escape(text)}<".encode() for text in (old, new))
                    found += part.count(before)
                    part = part.replace(before, after)
                packed.writestr(item, part)
        return target.getvalue() if found == 1 else None
    if not name.lower().endswith((".csv", ".txt", ".tsv")):
        return None
    for encoding in ("utf-8-sig", "gb18030", "utf-16"):
        try:
            text = data.decode(encoding)
        except UnicodeError:
            continue
        cell = re.compile(r'(?m)(^|[,\t;|"])' + re.escape(old) + r'(?=$|[,\t;|"\r])')
        return cell.sub(lambda found: found[1] + new, text).encode(encoding) if len(cell.findall(text)) == 1 else None
    return None


def rename_headings(census, client, path, data, columns, region):
    """把这张表的金额列、日期列表头改成不认得的写法，从头预览，记下开表、出题和核证的结果。"""
    from app.services import imports
    from app.services.decisions import import_assessed, import_queue

    for field, words in UNFAMILIAR.items():
        found, family = census.renamed[field], (field, *map(str, columns))
        true = [column for column, use in region.decided.items() if use == field]
        if len(true) != 1 or census.renamed_families[family] >= FAMILY_COUNTED:
            continue
        word = words[sum(found[key] for key in ("tables", "not_reworded")) % len(words)]
        changed = _reworded(path.name, data, region.headings[true[0]], word)
        if changed is None:
            found["not_reworded"] += 1
            continue
        census.renamed_families[family] += 1
        found["tables"] += 1
        case = int(client.post("/api/v1/cases", json={"name": f"CENSUS-{time.time_ns()}"}).json()["id"])
        view = client.post(f"/api/v1/cases/{case}/imports/preview", files={"file": (path.name, changed)}).json()
        layout = import_queue._layout(case, view["import_id"], view) if "import_id" in view else None
        if layout is None:
            found["not_opened"] += 1
            continue
        found["opened"] += 1
        # 余额逐行接得上时，规则不看表头也能认出金额列。
        found["read_by_rule"] += bool((view.get("table_summary") or {}).get("accepted"))
        profile = imports._table_profile(layout[0])
        for position, key, others, scope, headings in import_queue.plan(case, view["import_id"], view, layout=layout)[0]:
            column = int(key[2][1:])
            if field not in scope["fields"]:
                continue
            opened = import_queue._whole_region(case, view["import_id"], scope)
            proved = [use for use in scope["fields"] if opened and import_assessed.verify(opened, use, column, profile).supported]
            kind = "true" if column == true[0] else "other"
            found[f"{kind}_asked"] += 1
            found[f"{kind}_proved"] += field in proved
            asked = import_queue._question(column, others, scope["fields"], scope["header_row"], scope["sample_rows"], first=scope["first"],
                                           region_fields=scope["region_fields"] if scope["fields"] != scope["region_fields"] else None,
                                           unread=scope.get("unread"))
            if not isinstance(asked, str):
                name = f"{hashlib.sha256(changed).hexdigest()[:12]}:{position.split(':', 1)[1]}"
                census.unfamiliar.append(_packet(name, asked))
                census.truth[name] = {"truth": field if kind == "true" else "NONE", "proved": proved, "heading": word if kind == "true" else None}


def _packet(name, asked):
    return {"id": name, "packet": {"state": asked.text, "questions": {"choice": {
        "type": "choice", "instructions": asked.question, "criteria": dict(asked.options)}}}}


def look(census, client, number, path, rename=False):
    """预览一份原件并清点它的表区和待问的列。"""
    from app import table_import
    from app.services import imports
    from app.services.decisions import import_assessed, import_queue

    data = path.read_bytes()
    case = client.post("/api/v1/cases", json={"name": f"CENSUS-{time.time_ns()}"}).json()["id"]
    answer = client.post(f"/api/v1/cases/{case}/imports/preview", files={"file": (path.name, data)})
    if answer.status_code != 200:
        census.files["refused"] += 1
        return
    view, case = answer.json(), int(case)
    layout = import_queue._layout(case, view["import_id"], view)
    if layout is None:
        census.files["not_a_table"] += 1
        summary = view.get("table_summary") or {}
        census.unread.update((summary.get("reason_counts") or {"no_summary": 1}).keys())
        return
    census.files["read"] += 1
    session, manifest, revision, members, regions, *_rest = layout
    profile, ends = imports._table_profile(session), import_queue._region_ends(manifest, view.get("table_summary") or {})

    def verify(region, field, column):
        return import_assessed.verify(region, field, column, profile)

    def open_uses(heading):
        uses = import_queue._open_uses(heading, profile)
        # 款项发生日 beside the decided time is a true or doubtful time, no counterexample.
        return (*uses, "trade_time") if "trade_time" not in uses and import_assessed._names_posting(heading, profile) else uses

    def read(scope):
        return import_queue._whole_region(case, view["import_id"], scope)

    for (member, header), last in sorted(ends.items(), key=lambda item: (members.index(item[0][0]), item[0][1])):
        if (member, header) not in regions or last <= header:
            continue
        columns = regions[member, header]["document"].get("columns") or ()
        # 表头族见够五个表区就不再整区回读。
        guess = ("columns", *map(str, columns))
        if census.regions[guess] >= FAMILY_REGIONS:
            continue
        region = read({"source_sha256": session["sha256"], "member_path": member, "header_row": header,
                       "region_last_row": last, "preview_revision": revision})
        if region:
            census.region(guess, region, verify, table_import._MODEL_COVERS, open_uses,
                          {"file": number, "member": members.index(member) + 1, "header_row": header},
                          lambda changed, field, column: import_assessed._carries(field, column, changed, profile))
        if region and rename and len(ends) == 1:
            rename_headings(census, client, path, data, columns, region)
    asks, skipped = import_queue.plan(case, view["import_id"], view, layout=layout)
    census.reasons.update(reason for *_rest, reason in skipped)
    _natural(census, asks, read, verify,
             lambda heading, fields: [use for use in open_uses(heading) if use in ("summary", "channel") and use in fields],
             lambda column, columns, scope: import_queue._question(
                 column, columns, scope["fields"], scope["header_row"], scope["sample_rows"], first=scope["first"],
                 region_fields=scope["region_fields"] if scope["fields"] != scope["region_fields"] else None,
                 unread=scope.get("unread")),
             hashlib.sha256(data).hexdigest()[:12])


def count(args, parser):
    root = Path(__file__).resolve().parent.parent
    truth = args.renamed and args.renamed.with_suffix(".truth.json")
    for target in filter(None, (args.output, args.remaining, args.detail, args.renamed, truth)):
        if target.exists():
            parser.error("输出文件已存在")
    for target in filter(None, (args.remaining, args.detail, args.renamed)):
        if target.resolve().is_relative_to(root):
            parser.error("剩余题和位置清单不得放在仓库内")
    files = {}
    for path in args.paths:
        for item in sorted(path.rglob("*")) if path.is_dir() else [path]:
            if item.is_file() and item.suffix.lower() in SUFFIXES and not item.name.startswith("."):
                files.setdefault(hashlib.sha256(item.read_bytes()).digest(), item)
    warnings.simplefilter("ignore")  # 读取库的告警会带出格内原值
    census = Census()
    with tempfile.TemporaryDirectory(prefix="funds-trace-census-") as scratch:
        os.environ.update(FUND_DATA_DIR=str(Path(scratch) / "data"), MPLCONFIGDIR=scratch,
                          FUNDS_TRACE_LICENSE_SECRET="synthetic-regression-key-not-for-use")
        sys.path.insert(0, str(root))
        from fastapi.testclient import TestClient

        from app.main import app

        with TestClient(app, raise_server_exceptions=False) as client:
            for number, path in enumerate(sorted(files.values(), key=lambda item: item.stat().st_size), 1):
                try:
                    look(census, client, number, path, bool(args.renamed))
                except Exception as error:  # 单份失败不丢其余；只记类型，不记可能含原值的消息
                    census.files[f"tool_error:{type(error).__name__}"] += 1
    report = census.report()
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    if args.detail:
        args.detail.write_text("".join(json.dumps(row) + "\n" for row in census.passed), encoding="utf-8")
    for target, content in ((args.remaining, census.remaining), (args.renamed, census.unfamiliar), (truth, census.truth)):
        if target:
            target.touch(mode=0o600)
            target.write_text(json.dumps(content, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return 0


def judged(questions, answers, truth=None):
    """三个模型对这些题能办几题。answers 依次为两份首判、一份复核的首轮作答，可再加一份选项倒序的复核。"""
    first, second, review, *turned = answers
    found = Counter()
    for item in questions:
        key = item["id"]
        votes, verdicts = [first.get(key), second.get(key)], [side.get(key) or {} for side in (review, *turned)]
        if None in votes or any((one.get("verdict") or {}).get("choice") is None or one.get("lead") is None for one in verdicts):
            found["unanswered"] += 1
            continue
        found["answered"] += 1
        told = (truth or {}).get(key)
        told = told if told is None or isinstance(told, dict) else {"truth": told}
        choice = verdicts[0]["verdict"]["choice"]
        firsts = votes[0]["choice"] == votes[1]["choice"] and all(vote["confidence"] >= THRESHOLD for vote in votes)
        sure = (all(one["verdict"]["choice"] == choice for one in verdicts)
                and min(one["lead"] for one in verdicts) >= (BOTH_ORDERS if turned else LEAD))
        levels = {"firsts_sure": firsts and votes[0]["choice"], "review_sure": sure and choice,
                  "three_agree_sure": firsts and sure and votes[0]["choice"] == choice and choice,
                  "estimate": votes[0]["choice"] if firsts else sure and choice}
        for name, chosen in levels.items():
            if not chosen:
                continue
            found[name] += 1
            found[f"{name}:none"] += chosen == "NONE"
            if told is None:
                continue
            right = "right" if chosen == told["truth"] or {chosen, told["truth"]} <= {"NONE", "NEW"} else "wrong"
            found[f"{name}:{right}"] += 1
            if chosen in told.get("proved", ()):
                found[f"{name}:written_{right}"] += 1
    return dict(found)


def models(args, _parser):
    def first_run(path):
        return next(iter(json.loads(path.read_text(encoding="utf-8"))["runs"].values()))["answers"]

    questions = json.loads(args.questions.read_text(encoding="utf-8"))
    truth = json.loads(args.truth.read_text(encoding="utf-8")) if args.truth else None
    reports = [*args.reports, *([args.backwards] if args.backwards else [])]
    print(json.dumps(judged(questions, [first_run(path) for path in reports], truth), indent=1))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    counting = commands.add_parser("count")
    counting.add_argument("paths", nargs="+", type=Path)
    counting.add_argument("--output", type=Path, required=True)
    counting.add_argument("--remaining", type=Path)
    counting.add_argument("--detail", type=Path)
    counting.add_argument("--renamed", type=Path)
    asking = commands.add_parser("models")
    asking.add_argument("questions", type=Path)
    asking.add_argument("reports", type=Path, nargs=3)
    asking.add_argument("--backwards", type=Path, help="复核模型在选项倒序下的作答")
    asking.add_argument("--truth", type=Path)
    args = parser.parse_args(argv)
    return {"count": count, "models": models}[args.command](args, parser)


if __name__ == "__main__":
    raise SystemExit(main())
