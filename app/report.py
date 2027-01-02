# -*- coding: utf-8 -*-
"""分析报告生成：matplotlib 统计图 + 自包含 HTML（文字+图片，可直接打印/另存 PDF）"""
import base64
import html
import io
import json
import os
import sys
from collections import Counter
from datetime import datetime

from .confirmed_totals import UNSETTLED
from .money import money_display, wire_money


def _ensure_mpl_dir():
    """matplotlib 首次导入会在用户主目录写配置；内网锁定账户常无写权限导致崩溃。
    打包运行时把配置目录指到 exe 旁的 mpl-cache（必定可写）。"""
    if os.environ.get("MPLCONFIGDIR"):
        return
    from .paths import DATA_DIR
    d = str(DATA_DIR / "cache" / "matplotlib")
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        import tempfile
        d = tempfile.gettempdir()
    os.environ.setdefault("MPLCONFIGDIR", d)


_ensure_mpl_dir()

import matplotlib  # noqa: E402

matplotlib.use("Agg")
matplotlib.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei"]
matplotlib.rcParams["axes.unicode_minus"] = False
import matplotlib.pyplot as plt  # noqa: E402


def _fig64(fig):
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=130, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def _hist(values, title, xlabel, bins=24, color="#3d7bff"):
    if not values:
        return None
    fig, ax = plt.subplots(figsize=(9, 3.2))
    # Plot coordinates may be approximate; never reuse them for amounts/totals.
    ax.hist([float(value) for value in values], bins=bins, color=color, edgecolor="white")
    ax.set_title(title, fontsize=12)
    ax.set_xlabel(xlabel)
    ax.set_ylabel("笔数")
    ax.spines[["top", "right"]].set_visible(False)
    return _fig64(fig)


def _balance_chart(flows, account, name):
    """Approximate display coordinates for a single-currency balance curve."""
    currencies = {f.get("currency") or "" for f in flows
                  if f.get("self_account") == account and f.get("balance") is not None}
    if len(currencies) > 1:
        raise ValueError("Balance charts require one currency; no implicit conversion")
    from . import transaction_time
    if len(transaction_time.domains([f for f in flows if f.get("self_account") == account])) > 1:
        return None
    pts = [(transaction_time.public(f)["trade_time_utc"] or f["trade_time"], f["balance"]) for f in flows
           if f.get("self_account") == account and f.get("balance") is not None]
    if len(pts) < 3:
        return None
    pts.sort(key=lambda x: x[0])
    xs = [t if isinstance(t, datetime) else datetime.fromisoformat(t) for t, _ in pts]
    ys = [float(b) for _, b in pts]
    fig, ax = plt.subplots(figsize=(9, 3.4))
    ax.plot(xs, ys, color="#e25656", linewidth=1.2, marker="o", markersize=2.5)
    ax.set_title(f"账户余额曲线：{name or account}（{len(pts)} 笔含余额）", fontsize=12)
    ax.set_ylabel("余额（元）")
    ax.grid(axis="y", alpha=0.3)
    ax.spines[["top", "right"]].set_visible(False)
    fig.autofmt_xdate()
    return _fig64(fig)


def _escape_text(value):
    """Escape data at the HTML boundary while preserving numeric formatting."""
    if isinstance(value, str):
        return html.escape(value, quote=True)
    if isinstance(value, dict):
        return {key: _escape_text(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_escape_text(item) for item in value]
    return value


def _search_note(result):
    search = result.get("search", {})
    limits = []
    if search.get("complete") is False:
        limits.append("搜索受预算、邻居数或起点数限制，可能还有未发现的结果")
    if search.get("result_limited"):
        limits.append("仅显示候选中的前若干项")
    return "结果按币种分别排序，顺序限于本次有界搜索候选。" + "；".join(limits) + ("。" if limits else "")


def _span_days(cycle):
    """A cycle's span; a record with only its day known gives the shortest–longest days."""
    if cycle.get("span_days") is not None:
        return f"{cycle['span_days']} 天"
    if cycle.get("span_days_min") is not None:
        return f"{cycle['span_days_min']}–{cycle['span_days_max']} 天"
    return "— 天"


_TIME_SOURCES = {"counterparty_ledger": "时间取自对方账簿", "unattributed": "时间所属账簿未标明"}
_HOP_ORDERS = {"credit_first": "先入后出", "debit_first": "先出后入", "unknown": "先后未定"}


def _time_source_note(source, label=""):
    return f"（{label}{_TIME_SOURCES[source]}）" if source in _TIME_SOURCES else ""


PATH_TIMING = {True: "时序连续", False: "时序不连续", None: "时序未确定"}


def _hop_checks(item):
    """The pair of times compared on each transit account, as the conclusion used them."""
    lines = []
    for check in item.get("hop_checks") or []:
        sides = [(check.get(f"{side}_time") or "未确定")
                 + (" 00:00:00" if check.get(f"{side}_written_midnight") else "（仅日期）" if check.get(f"{side}_time_precision") == "date" else "")
                 + _time_source_note(check.get(f"{side}_time_source")) for side in ("credit", "debit")]
        lines.append(f"<br><span class='small'>{check.get('display_account', check['account'])}：入账 {sides[0]} → 出账 {sides[1]}"
                     f"（{_HOP_ORDERS[check['order']]}）</span>")
    return "".join(lines)


def _money(value, currency=None):
    return f"{currency or '未标明币种'} {money_display(value)}" if value is not None else f"{currency or '未标明币种'} 金额待定"


def _totals(totals):
    return " / ".join(_money(row["amount"], row["currency"]) for row in totals) or "0.00"


def _overview(stats):
    """The case's transactions: what is certain first, what an open question may take away beside it."""
    split = stats.get("certainty") or {}
    counted = f"{stats.get('flows', 0):,} 笔　{_totals(stats.get('amount_totals') or [])}"
    if split.get("state", "settled") != "settled":
        return f"{counted}（{UNSETTLED}）"
    waiting = split.get("open") or {}
    if not waiting.get("cnt") and not waiting.get("amount_totals"):
        return counted
    return (f"已确认 {split['confirmed']['cnt']:,} 笔　{_totals(split['confirmed']['amount_totals'])}"
            + (f"　另待认定 {waiting['cnt']:,} 笔" if waiting.get("cnt") else "　另有金额待认定")
            + (f"　{_totals(split['open']['amount_totals'])}" if split["open"]["amount_totals"] else ""))


def _waiting(finding):
    """Beside a finding's amount: the groups it still counts apart and its payments in question with another, or nothing."""
    parts = [f"{finding[key]:,} {unit}" for key, unit in (("undecided_groups", "组"), ("undecided_payments", "笔")) if finding.get(key)]
    return f"<br><span class='small'>待认定 {'、'.join(parts)}</span>" if parts else ""


def _outlier_value(row):
    if row["dim"] in ("total", "avg_amount"):
        return _money(row["value"], row.get("currency"))
    return format(row["value"], ",")


def build_report(case_id, results, case_info):
    """组装自包含 HTML 报告，返回 bytes"""
    # application/json is still a raw-text HTML element: escape script-closing
    # characters without changing the JSON values obtained during readback.
    snapshot = json.dumps(wire_money({"schema_version": "funds-report.v1", "case_id": str(case_id),
                                      "case": case_info, "results": results}), ensure_ascii=False)
    snapshot = (snapshot.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
                .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))
    cases = _escape_text(results)
    case_info = _escape_text(case_info)
    names = {"cycles": "资金回流环路检测", "fast_flows": "快进快出容差配对",
             "outliers": "交易行为离群账户", "paths": "多跳资金路径追踪"}
    algorithms = cases.get("algorithms", [name for name in names if name in cases])
    scope = "、".join(names[name] for name in algorithms)
    sec = []
    add = sec.append

    # ---------- 概览 ----------
    stats = case_info.get("stats", {})
    coverage = stats.get("import_coverage")
    add(f"""
    <div class="meta">
      <div><b>案件名称：</b>{case_info.get('case_name', case_id)}</div>
      <div><b>流水总量：</b>{_overview(stats)}　<b>账户数：</b>{stats.get('accounts', 0):,} 个</div>
      <div><b>本次分析范围：</b>{scope}</div>
      <div><b>生成时间：</b>{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}　<b>生成工具：</b>FundsTrace</div>
    </div>
    <p class="note">本报告由 FundsTrace 自动生成，基于当前案件的有效流水数据。
    仅执行上列分析项目；未选项目未分析，不作“未发现”的结论。
    各项结果均为算法辅助判断，供侦查参考，最终定案以人工核实为准。</p>
    <p class="note">金额按币种分别分析，不自动换汇。金额和笔数按当前认定计，精确到分；流水总量中，可能与别的同一笔、答案未定的笔数和金额列为待认定，不算在已确认里；各项结果中同笔尚未认定的先按原始记录分别计，并注明待认定组数；路径及环路合计是各交易段之和，
    不代表实际本金。排序、容差配对与评分基于本次候选，仅作复核线索；代表记录时间不证明经济事件先后。单笔均额按十进制计算并以四舍六入五成双保留两位；Z 分数、时间跨度和图表坐标为近似统计或展示值。
    本报告内嵌可回读的事件、观察粒度和资金范围快照。</p>""")
    add('<p class="note">已匹配的冲正／撤销双方退出有效统计，普通退款仍保留；资金效果未确定记录不计入金额。本报告不代表结算净额或完整清算结果。</p>')
    add('<p class="note">已认定为同一笔的双方流水计一次，其余流水各计一次；原账簿记录与余额不变。</p>')
    from .mirror_pairs import least_count_note, undecided_count
    if note := least_count_note(undecided_count(case_id)):
        add(f'<p class="note">{_escape_text(note)}。</p>')
    from . import same_side_pairs
    if note := same_side_pairs.note(same_side_pairs.undecided_count(case_id)):
        add(f'<p class="note">{_escape_text(note)}。</p>')
    if coverage is not None:
        if unread := "、".join(f"{coverage[key]:,} 个{name}" for key, name in (("unread_files", "文件"), ("unread_sheets", "工作表")) if coverage.get(key)):
            add(f'<p class="note">{unread}未导入，内容未计入本报告。</p>')
        add(f"""<p class="note">已导入反馈来源中，资金效果未确定记录 {coverage['unresolved_records'] - coverage.get('unread_file_records', 0):,} 条，
        未计入流水统计；已匹配冲正／撤销记录 {coverage.get('cancelled_records', 0) + coverage.get('reversed_records', 0):,} 条，来源标记未成功 {coverage.get('failed_records', 0):,} 条，
        保留原始流水中退出分析 {coverage.get('excluded_flows', 0):,} 笔；非资金事件 {coverage['non_monetary_records']:,} 条单独保留，不计入金额与交易笔数。
        此完整性范围仅限已导入反馈来源的资金语义，不表示银行提供的数据齐全。</p>""")
    else:
        add('<p class="note">未提供已导入反馈来源的资金语义覆盖信息，不能据此认定资金解释完整。</p>')

    for name in algorithms:
        date_only = cases.get(name, {}).get("date_only_observations", 0)
        missing = cases.get(name, {}).get("unassessed_observations", 0) - date_only
        if date_only:
            add(f'<p class="note">{names[name]}：{date_only:,} 条观察只写日期或零点，未参与按时刻的候选计算；仍保留在来源资金范围中。</p>')
        if missing:
            add(f'<p class="note">{names[name]}：{missing:,} 条观察缺少本规则所需的有效金额或时间，未参与候选计算；仍保留在来源资金范围中。</p>')

    # ---------- 路径追踪 ----------
    paths = cases.get("paths")
    if "paths" in algorithms and paths is not None:
        time_order = paths.get("order") == "time"
        rows = ""
        for index, item in enumerate(paths["paths"]):
            currency = item.get("currency") or "未标明币种"
            steps = "<br>".join(
                f"{step['from_name'] or step.get('from_display_account', step['from'])} → {step['to_name'] or step.get('to_display_account', step['to'])}："
                f"{_money(step['amount'], step.get('currency'))}（{step['time']}）" for step in item["path"])
            span = f"{item.get('start_time') or '—'} → {item.get('end_time') or '—'}"
            timing = f"<td>{span}（{PATH_TIMING[item.get('continuous')]}）{_hop_checks(item)}</td>"
            rows += (f"<tr><td>{index + 1}</td><td>{steps}</td><td>{item['hops']} 跳</td>"
                     f"<td>{_money(item['total'], item.get('currency'))}{_waiting(item)}</td>{timing}</tr>")

        def endpoint(label, matched):
            """Expand a name entry point to the accounts it resolved to."""
            if len(matched) > 1:
                return f"{label}（户名匹配 {len(matched)} 个账号：{'、'.join(matched)}）"
            return label

        order_note = "按首跳时间排序，时序连续的路径排在前面。" if time_order else ""
        add(f"""<h3>多跳资金路径追踪</h3>
        <p>起点 <span class="mono">{endpoint(paths.get('src_display_account', paths['src']), paths.get('src_display_accounts', paths.get('src_accounts')) or [])}</span> → 终点 <span class="mono">{endpoint(paths.get('dst_display_account', paths['dst']), paths.get('dst_display_accounts', paths.get('dst_accounts')) or [])}</span>；
        最多 {paths['max_hops']} 跳，本次返回 {paths['count']} 条同币种路径。{order_note}各边金额合计不等于守恒本金。
        {_search_note(paths)}</p>""")
        if rows:
            add("<table><tr><th>#</th><th>交易路径及金额</th><th>跳数</th><th>各边金额合计</th>"
                f"<th>首跳 → 末跳；各中转账户比较的入账、出账时刻</th></tr>{rows}</table>")
        else:
            add("<p>当前搜索范围内未找到同币种可达路径。</p>")

    # ---------- 环路 ----------
    cyc = cases.get("cycles", {})
    possible = cyc.get("possible_cycles") or []

    def cycle_rows(items):
        return "".join(
            f"<tr><td>{k + 1}</td><td>{' → '.join(c.get('loop_names') or c['accounts_names'] + c['accounts_names'][:1])}</td>"
            f"<td>{c['len']} 跳</td><td>{_money(c['total'], c.get('currency'))}{_waiting(c)}</td>"
            f"<td>{'—' if c.get('return_ratio') is None else format(c['return_ratio'] * 100, '.1f') + '%'}</td>"
            f"<td>{c.get('start_time', '—')} → {c.get('end_time', '—')}（{_span_days(c)}）"
            f"{'（时序未确定）' if c.get('continuous') is None else ''}</td></tr>"
            for k, c in enumerate(items))
    cycle_head = "<tr><th>#</th><th>资金闭环路径</th><th>跳数</th><th>环路金额合计</th><th>回转比例</th><th>时序（起 → 止）</th></tr>"
    if "cycles" in algorithms and (cyc.get("count") or possible):
        rows = cycle_rows(cyc["cycles"])
        sub_txt = "、".join(cases.get("subjects") or []) or "全案件"
        add(f"""<h3>资金回流环路检测（{cyc.get('window_days', 7)} 天内的时序相容线索）—— 分析对象：{sub_txt}</h3>
        <p>原理：交易方向构成<b>回到起点</b>的闭环，记录时间跨度在时限内，且未发现已确证的逆序。
        只写日期或零点的记录当天几点发生不明，跨度按它可能落在当天的任何时刻计算，最长跨度也在时限内才计入环路。
        分析对象筛选包含该账户的闭环；有明确先后时展示从实际时序起点开始。同一账户环保留本次候选中回转比例最接近 100% 的交易组合。
        同刻交易缺少共同账簿的明确顺序时标为时序未确定，不认定已按该顺序流转。
        <b>回转比例（近似值）</b> = 最后一笔回流 ÷ 第一笔转出，结果按该比例接近 100% 的程度排序。
        时序和比例仅作为复核线索，不证明同一笔本金流转或交易异常性质。
        本次返回 <b>{cyc['count']} 个环路</b>。{_search_note(cyc)}</p>""")
        add(f"<table>{cycle_head}{rows}</table>" if rows else
            f"<p>没有确定在 {cyc.get('window_days', 7)} 天内走完的资金闭环。</p>")
        if possible:
            add(f"""<h4>可能成环（时刻未知）· {len(possible)} 个</h4>
            <p>这些闭环里有只写日期或零点的记录，当天几点发生不明，记录跨度可能在 {cyc.get('window_days', 7)} 天内，也可能超出，
            不计入上面的环路数。括号内为跨度的最短与最长天数。</p>
            <table>{cycle_head}{cycle_rows(possible)}</table>""")
    elif "cycles" in algorithms:
        add(f"<h3>资金回流环路检测</h3><p>本次搜索未发现符合环路参数的资金闭环。{_search_note(cyc)}</p>")

    # ---------- 快进快出配对 ----------
    ff = cases.get("fast_flows", {})
    if "fast_flows" in algorithms and ff.get("count"):
        rows = ""
        for p in ff["pairs"]:
            currency = p.get('currency') or '未标明币种'
            ins = f"{_money(p['in_flow']['amount'], p['in_flow'].get('currency'))}（{p['in_flow']['time'][5:16]} 来自 {p['in_flow']['from'] or p['in_flow'].get('from_acct_display_account', p['in_flow']['from_acct']) or '—'}）{_time_source_note(p['in_flow'].get('time_source'), '入账')}"
            outs = "<br>".join(f"{_money(o['amount'], o.get('currency'))} → {o['to'] or o.get('to_acct_display_account', o['to_acct'])}{_time_source_note(o.get('time_source'), '出账')}" for o in p["out_flows"])
            rows += (f"<tr><td>{p.get('display_account', p['account'])[-6:]}<br><span class='mono'>{p.get('display_account', p['account'])}</span></td>"
                     f"<td>{ins}</td><td>{outs}</td><td>{_money(p['out_total'], p.get('currency'))}"
                     f"<br><span class='small'>差额 {money_display(p['diff'])}</span>{_waiting(p)}</td>"
                     f"<td>{p['max_delay_min']} 分钟</td></tr>")
        sub_txt2 = "、".join(ff.get("subjects") or []) if isinstance(ff.get("subjects"), list) else ""
        add(f"""<h3>快进快出容差配对—— 分析对象：{sub_txt2 or '全案件'}</h3>
        <p>原理：按设定的最低转入金额，匹配账户转入后 {ff['window_minutes']} 分钟内的转出，
        转出合计与转入金额的相对差额在 ±{ff['tolerance']:.0%} 内。
        本算法未使用余额或来源容量约束；差额与时间仅作为复核线索，不证明同一笔本金归属或交易性质。
        共配对成功 <b>{ff['count']} 组</b>。</p>
        <table><tr><th>配对账户</th><th>转入</th><th>短窗内转出</th><th>转出合计/差额</th><th>最大延迟</th></tr>{rows}</table>""")
    elif "fast_flows" in algorithms:
        add("<h3>快进快出容差配对</h3><p>未发现符合本次快进快出参数的配对。</p>")

    # ---------- 离群画像 ----------
    ol = cases.get("outliers", {})
    if "outliers" in algorithms and ol.get("count"):
        rows = "".join(
            f"<tr><td>{o['name'] or ''}<br><span class='mono'>{o.get('display_account', o['account'])}</span></td>"
            f"<td>{o['explain']}</td><td>"
            f"{_outlier_value(o)}{_waiting(o)}"
            f"</td><td><b>{o['z']}</b></td></tr>"
            for o in ol["outliers"])
        add(f"""<h3>交易行为离群账户</h3>
        <p>原理：对每个账户提取行为特征（交易笔数、总额、深夜交易笔数、整数金额交易笔数、对手数量、单笔均额），
        与本次分析范围内的同币种账户基准分布对比，高于均值至少 {ol['sigma']} 个标准差的账户标记为离群。
        结果仅表示相对本次账户基准的统计差异，不能据此判断经营是否正常或交易性质。</p>
        <table><tr><th>账户</th><th>离群维度</th><th>数值</th><th>Z 分数</th></tr>{rows}</table>""")
    elif "outliers" in algorithms:
        add("<h3>交易行为离群账户</h3><p>未发现超过本次离群阈值的账户。</p>")

    # ---------- 总结 ----------
    summary = []
    if "paths" in algorithms and paths and paths.get("count"):
        # Money that left an account before it came in did not take that path, so those are told apart.
        timings = Counter(item.get("continuous") for item in paths["paths"])
        parts = "、".join(f"{label} {timings[key]} 条" for key, label in PATH_TIMING.items() if timings[key])
        summary.append(f"找到 {paths['count']} 条同币种资金路径" + (f"（{parts}）" if timings.keys() - {True} else ""))
    if "cycles" in algorithms and cyc.get("count"):
        summary.append(f"发现 {cyc['count']} 个资金回流环路")
    if "cycles" in algorithms and possible:
        summary.append(f"{'另有 ' if cyc.get('count') else ''}{len(possible)} 个可能成环（时刻未知）的资金闭环")
    if "fast_flows" in algorithms and ff.get("count"):
        summary.append(f"{ff['count']} 组符合金额容差的快进快出配对")
    if "outliers" in algorithms and ol.get("count"):
        summary.append(f"{ol['count']} 个行为离群账户")
    concl = "；".join(summary) + "。" if summary else "未发现符合本次所选算法及参数的结果。"
    add(f"<h2>分析结论</h2><p class=\"concl\">在本次分析范围（{scope}）内，{concl}</p>")

    css = """
    body{font-family:"Microsoft YaHei",sans-serif;max-width:960px;margin:24px auto;padding:0 16px;color:#222;line-height:1.6}
    h1{font-size:22px;border-bottom:3px solid #2f6fe0;padding-bottom:8px}
    h2{font-size:17px;margin-top:28px;background:#eef4ff;padding:6px 10px;border-left:4px solid #2f6fe0}
    h3{font-size:14px;margin-top:18px}
    .meta{display:flex;flex-wrap:wrap;gap:6px 24px;background:#f5f7fa;padding:10px 12px;border-radius:6px;font-size:13px}
    .note{font-size:12px;color:#888;border-left:3px solid #ddd;padding-left:8px}
    .concl{background:#fffbe6;border:1px solid #f0e0a0;padding:10px 14px;border-radius:6px}
    table{width:100%;border-collapse:collapse;font-size:12px;margin:8px 0}
    th{background:#f0f3f7;padding:5px 8px;border:1px solid #dde;text-align:left}
    td{padding:5px 8px;border:1px solid #e4e8ee;vertical-align:top}
    .chart{width:100%;margin:10px 0;border:1px solid #eee}
    .mono{font-family:Consolas,monospace;font-size:11px;color:#555}
    .small{font-size:11px;color:#666}
    .wm{position:fixed;right:12px;bottom:10px;color:#bbb;font-size:11px}
    @media print{body{margin:0}}"""
    html = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>资金追踪分析报告 - 案件{case_id}</title><style>{css}</style></head><body>
<h1>资金追踪分析报告</h1>
{''.join(sec)}
<script type="application/json" id="funds-trace-report-data">{snapshot}</script>
<div class="wm">FundsTrace · 资金流水追踪与关联分析</div>
</body></html>"""
    return html.encode("utf-8")
