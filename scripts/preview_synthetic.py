"""Preview the built UI on loopback with disposable, synthetic state only."""
import argparse
import csv
from contextlib import contextmanager
from decimal import Decimal
import hashlib
from html import escape
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
from urllib.parse import unquote, urlsplit


GRAPH_ASSET_FILES = ("index.html", "app.js", "graph-view.js", "graph-layout.js", "graph-layout-worker.js", "graph-layout-quality.js", "graph-layout-motion.js", "graph-routing.js", "graph-route-quality.js", "graph-gpu.js", "graph-viewport.js", "graph-selection.js", "graph-benchmark.js",
                     "graph-relations.js", "graph-presentation.js", "graph-label-geometry.js", "ribbon-commands.js", "canvas-investigation.js", "ribbon.js", "workspace-shell.js",
                     "style.css", "vendor/g6.min.js", "money.js", "logo.png", "favicon.ico", "favicon-32.png")


class _StaticReferences(HTMLParser):
    def __init__(self):
        super().__init__()
        self.paths = set()

    def handle_starttag(self, tag, attrs):
        for name, value in attrs:
            if name not in ("src", "href") or not value:
                continue
            url = urlsplit(value)
            if not url.scheme and not url.netloc and url.path.startswith("/static/"):
                self.paths.add(unquote(url.path[len("/static/"):]))


def validate_graph_assets(directory):
    """An explicit renderer override is a complete static tree, never runtime data."""
    directory = Path(directory)
    if not directory.is_absolute():
        raise ValueError("graph-assets must be an absolute path to a complete static directory")
    if not directory.is_dir():
        raise ValueError("graph-assets must name an existing static directory")
    directory = directory.resolve()
    missing = [name for name in GRAPH_ASSET_FILES if not (directory / name).is_file()]
    if missing:
        raise ValueError("graph-assets is incomplete; missing: " + ", ".join(missing))
    references = _StaticReferences()
    references.feed((directory / "index.html").read_text(encoding="utf-8"))
    for name in sorted(set(GRAPH_ASSET_FILES) | references.paths):
        asset = (directory / name).resolve()
        if not asset.is_relative_to(directory) or not asset.is_file():
            raise ValueError("graph-assets contains a missing or outside static reference: " + name)
    return directory


def configure_preview_assets(app, directory):
    """Replace only this preview instance's static mount and legacy HTML entry."""
    from fastapi.responses import FileResponse
    from fastapi.routing import APIRoute
    from fastapi.staticfiles import StaticFiles
    from starlette.routing import Mount

    def graph_index():
        return FileResponse(directory / "index.html", headers={"Cache-Control": "no-store"})

    found_static = found_index = False
    for index, route in enumerate(app.router.routes):
        if isinstance(route, Mount) and route.path == "/static":
            route.app = StaticFiles(directory=str(directory))
            found_static = True
        elif isinstance(route, APIRoute) and route.path == "/" and "GET" in route.methods:
            app.router.routes[index] = APIRoute("/", graph_index, methods=["GET"],
                                               include_in_schema=route.include_in_schema)
            found_index = True
    if not found_static:
        app.mount("/static", StaticFiles(directory=str(directory)), name="static")
    if not found_index:
        app.add_api_route("/", graph_index, methods=["GET"], include_in_schema=False)


def graph_fixture_links(nodes, shape):
    """Pairs of payer and payee positions; the first accounts are the centers."""
    if shape == "hub":
        return [(0, index + 1) for index in range(nodes - 1)]
    links = [(index, index + 1) for index in range(nodes - 1)]
    if shape == "ring":
        links.append((nodes - 1, 0))
    elif shape == "flow":
        links = [((index - 1) // 2, index) for index in range(1, nodes)]
        links += [(index, index + 3) for index in range(2, nodes - 3, 4)]
    elif shape in ("two-centers", "centers"):
        centers = 2 if shape == "two-centers" else max(3, min(120, nodes // 45))
        links = [(index // 2, index + 1) for index in range(centers - 1)]
        for index in range(centers, nodes):
            center = (index * index + index // 7) % centers if shape == "centers" else index % 2
            links.append((center, index) if index % 5 else (index, center))
            if index % 9 == 0:
                links.append((index, (center + 1) % centers))
    return links


def graph_fixture_rows(nodes, shape="chain", seed=2026, isolated=False):
    """Deterministic exact-money fixtures; never derive rows from a runtime DB."""
    amounts = (["8888888888888888.88", "0.02", "0.30", "0.40"] if isolated else
               ["9999999999999999.99", "0.01", "0.10", "0.20"])
    rows = []
    for index, (source, target) in enumerate(graph_fixture_links(nodes, shape)):
        rows.append(dict(
            trade_no=f"SYN-GRAPH-{seed}-{index:05d}",
            trade_time=f"2026-01-{index % 28 + 1:02d} 10:{index % 60:02d}:00",
            payer_account=f"000GRAPH-{source:05d}", payer_name=f"合成节点 {source}", payer_bank="合成银行",
            payee_account=f"000GRAPH-{target:05d}", payee_name=f"合成节点 {target}", payee_bank="合成银行",
            amount=Decimal(amounts[(index + seed) % len(amounts)]), balance=None,
            currency="USD" if (index + seed) % 4 == 3 else "CNY",
            summary="合成测试数据 · 非真实交易", channel="synthetic",
            self_account=f"000GRAPH-{source:05d}", self_name=f"合成节点 {source}",
        ))
    return rows


def fixture_summary(case_id, rows, shape, seed):
    totals = {}
    accounts = set()
    for row in rows:
        currency = row["currency"]
        totals[currency] = totals.get(currency, Decimal(0)) + row["amount"]
        accounts.update((row["payer_account"], row["payee_account"]))
    return {"caseId": str(case_id), "nodes": len(accounts), "edges": len(rows), "shape": shape,
            "seed": seed, "totalsByCurrency": {key: format(value, ".2f") for key, value in sorted(totals.items())}}


@contextmanager
def preview_bot_sdk(root, origin, enabled):
    """Own the optional offline SDK for exactly this preview process."""
    if not enabled:
        yield 0
        return
    node = os.environ.get("FT_DSH_NODE")
    cli = os.environ.get("FT_DSH_CLI")
    if not node or not cli:
        raise SystemExit("--agent-bot-sdk requires FT_DSH_NODE and FT_DSH_CLI")
    with subprocess.Popen(
        [node, str(root / "scripts/agent_preview/sdk.mjs"), origin],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        env={"FT_DSH_CLI": cli, "PATH": os.defpath, "TMPDIR": tempfile.gettempdir()},
    ) as child:
        try:
            value = child.stdout.readline().strip()
            if not value.isdecimal() or not 0 < int(value) <= 65535:
                raise SystemExit("Isolated Bot SDK failed to start")
            yield int(value)
        finally:
            child.stdin.close()
            if child.poll() is None:
                child.wait(timeout=10)


def register_preview_routes(app, root, metadata, graph_assets=None, *, agent_workbench=False, dsh_settings_origin=None, settings_socket=None):
    """Only the disposable preview registers this route, never app.main itself."""
    from fastapi.responses import HTMLResponse

    directory = validate_graph_assets(graph_assets) if graph_assets is not None else root / "static"
    if graph_assets is not None:
        configure_preview_assets(app, directory)

    if settings_socket:
        from scripts.agent_preview.settings_http import register_settings
        register_settings(app, settings_socket)

    if agent_workbench:
        from fastapi.staticfiles import StaticFiles

        class PanelPreviewFiles(StaticFiles):
            async def get_response(self, path, scope):
                response = await super().get_response(path, scope)
                response.headers["Cache-Control"] = "no-cache"
                return response

        app.mount("/synthetic/agent-panel", PanelPreviewFiles(
            directory=root / "docs/prototypes/agent-workbench", html=True,
        ), name="synthetic-agent-panel")

        @app.get("/synthetic/agent-workbench", include_in_schema=False)
        def agent_workspace():
            html = (directory / "index.html").read_text(encoding="utf-8")
            case_id = int(metadata["cases"][0]["caseId"])
            bot_port = getattr(app.state, "bot_sdk_port", 0)
            if settings_socket:
                html = html.replace('<head>', '<head><meta name="funds-conversation-settings" content="/synthetic/settings"><meta name="funds-session-history" content="/synthetic/history">', 1)
            management = f' data-dsh-settings-origin="{escape(dsh_settings_origin, quote=True)}"' if dsh_settings_origin else ""
            dock = (
                '<link rel="stylesheet" href="/synthetic/agent-panel/dock.css">'
                f'<script defer{management} data-demo-case="{case_id}" data-bot-port="{bot_port}" src="/synthetic/agent-panel/dock.js"></script>'
            )
            return HTMLResponse(html.replace("</head>", dock + "</head>", 1),
                                headers={"Cache-Control": "no-store"})

    @app.get("/synthetic/graph-benchmark", include_in_schema=False)
    def graph_benchmark():
        html = (directory / "index.html").read_text(encoding="utf-8")
        encoded = json.dumps(metadata, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
        injection = (f'<script type="application/json" id="graphBenchmarkFixture">{encoded}</script>\n'
                     '<script src="/static/graph-benchmark.js?v=1"></script>\n')
        marker = '<script src="/static/app.js'
        if marker not in html:
            raise RuntimeError("Legacy graph entry is missing; benchmark instrumentation was not installed")
        return HTMLResponse(html.replace(marker, injection + marker, 1), headers={"Cache-Control": "no-store"})


def source_fingerprint(root, graph_assets=None):
    directory = graph_assets if graph_assets is not None else root / "static"
    return {"static/" + path.relative_to(directory).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(directory.rglob("*"))
            if path.is_file() and path.suffix in (".js", ".css", ".html", ".svg")}


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=0, help="Loopback port; 0 chooses a free port")
    parser.add_argument("--graph-nodes", type=int, default=0, help="Seed two tracked synthetic graphs (2–10000 nodes)")
    parser.add_argument("--search-accounts", type=int, default=0, help="Seed 0–100000 untracked synthetic candidate accounts")
    parser.add_argument("--graph-shape", choices=("chain", "hub", "ring", "flow", "two-centers", "centers"), default="chain")
    parser.add_argument("--graph-seed", type=int, default=2026, help="Deterministic public fixture seed")
    parser.add_argument("--settings-socket", help=argparse.SUPPRESS)
    parser.add_argument("--agent-settings-origin", help="Origin of the local DSH Web management host paired with this preview")
    parser.add_argument("--agent-workbench", action="store_true",
                        help="Add the interactive Agent panel to the disposable G6 workbench")
    parser.add_argument("--agent-bot-sdk", action="store_true",
                        help="Drive workbench Bots from pinned DSH using only local synthetic replies")
    parser.add_argument("--graph-assets", type=Path, default=None,
                        help="Synthetic preview only: absolute path to a complete comparison static directory")
    args = parser.parse_args(argv)
    if args.settings_socket and not args.agent_workbench:
        parser.error('--settings-socket requires --agent-workbench')
    if args.agent_settings_origin:
        try:
            url = urlsplit(args.agent_settings_origin)
            origin = f"http://127.0.0.1:{url.port}" if url.port else ""
        except ValueError:
            origin = ""
        if not args.agent_workbench or not origin or args.agent_settings_origin != origin:
            parser.error("--agent-settings-origin requires --agent-workbench and http://127.0.0.1:<port>")

    if args.agent_bot_sdk and not args.agent_workbench:
        parser.error("--agent-bot-sdk requires --agent-workbench")
    if not 0 <= args.port <= 65535:
        parser.error("port must be between 0 and 65535")
    if not 0 <= args.search_accounts <= 100000:
        parser.error("search-accounts must be between 0 and 100000")
    if args.graph_nodes and not 2 <= args.graph_nodes <= 10000:
        parser.error("graph-nodes must be between 2 and 10000")
    if not 0 <= args.graph_seed <= 2**31 - 1:
        parser.error("graph-seed must be between 0 and 2147483647")
    if args.graph_assets is not None:
        try:
            args.graph_assets = validate_graph_assets(args.graph_assets)
        except (OSError, UnicodeError, ValueError) as error:
            parser.error(str(error))
    return args


def main():
    args = parse_args()
    root = Path(__file__).resolve().parents[1]
    if args.agent_workbench:
        transcript = root / "docs/prototypes/agent-workbench/dsh"
        if not all((transcript / name).is_file() for name in ("command-menu.js", "command-menu.css")):
            raise SystemExit("Build the Agent preview first: npm --prefix scripts/agent_preview/native-ui ci "
                               "&& npm --prefix scripts/agent_preview/native-ui run build")
        # The build makes the command menu only. The seeded transcript view (dsh/app.js, dsh/app.css) is no longer
        # built from the pinned Harness: without files left by an older build, this preview has nothing to show.
        if not all((transcript / name).is_file() for name in ("app.js", "app.css")):
            raise SystemExit("The Agent panel preview is not available from this checkout: its transcript view "
                               "(docs/prototypes/agent-workbench/dsh/app.js, app.css) is no longer built. "
                               "See the panel in the desktop workbench: npm --prefix desktop run agent-workbench")

    if not (root / "frontend/dist/index.html").is_file():
        raise SystemExit("Build frontend first: cd frontend && npm ci && npm run build")
    sys.path.insert(0, str(root))
    with tempfile.TemporaryDirectory(prefix="funds-trace-preview-") as temporary:
        directory = Path(temporary)
        # Public fixtures replace inherited settings; never use a business runtime.
        os.environ["FUND_DATA_DIR"] = str(directory / "data")
        os.environ["MPLCONFIGDIR"] = str(directory / "matplotlib")
        os.environ["FUNDS_TRACE_LICENSE_SECRET"] = "synthetic-preview-key-not-for-use"
        os.environ.pop("FUNDS_TRACE_LICENSE_PUBLIC_KEY_FILE", None)
        from app import db, importer, license as licensing
        from app.main import app
        import uvicorn

        db._start_ckpt = lambda: None
        try:
            licensing.save_key(licensing.issue(licensing.machine_code()))
            case_id = db.q("insert into cases(name) values (?) returning id", ["合成演示 · 流水核对"])[0]["id"]
            other_id = db.q("insert into cases(name) values (?) returning id", ["合成演示 · 同账号隔离对照"])[0]["id"]
            empty_id = db.q("insert into cases(name) values (?) returning id", ["合成演示 · 空白案件"])[0]["id"]
            rows = []
            for index, amount in enumerate(["12800.25", "3600.00", "9999999999999999.99"]):
                rows.append(dict(trade_no=f"SYN-DEMO-{index + 1:03d}", trade_time=f"2026-01-0{index + 1} 10:30:00",
                    payer_name="合成甲公司", payer_account="000SYN-A", payer_bank="合成银行",
                    payee_name=f"合成收款方{index + 1}", payee_account=f"000SYN-B{index + 1}", payee_bank="合成银行",
                    amount=Decimal(amount), balance=None, currency="CNY", summary="合成测试数据 · 非真实交易",
                    channel="synthetic", self_account="", self_name=""))
            if args.graph_nodes:
                rows = graph_fixture_rows(args.graph_nodes, args.graph_shape, args.graph_seed)
                other_rows = graph_fixture_rows(args.graph_nodes, args.graph_shape, args.graph_seed, isolated=True)
            else:
                other_rows = [dict(row, amount=Decimal("0.01")) for row in rows]
            importer.commit_rows("synthetic-seed.csv", "A", rows, case_id=case_id)
            importer.commit_rows("synthetic-isolation.csv", "A", other_rows, case_id=other_id)
            if args.graph_nodes:
                for graph_case in (case_id, other_id):
                    db.x("insert into tracked_flows(case_id,flow_id,canvas_id) select case_id,id,0 from flows where case_id=?", [graph_case])
            if args.search_accounts:
                # Independent from tracked graph size: candidate latency is not layout latency.
                with db._lock:
                    db._con.execute("""insert into account_ids(case_id,account,id_no)
                        select ?, '000SYN-SEARCH-' || lpad(cast(i as varchar), 8, '0'),
                            'SYN-ID-' || lpad(cast(i as varchar), 12, '0')
                        from range(?) t(i)""", [case_id, args.search_accounts])
                    db._con.execute("""insert into flows(case_id,trade_no,trade_time,payer_account,payer_name,payee_account,payee_name,amount,currency,summary)
                        select ?, 'SYN-SEARCH-' || cast(i as varchar), timestamp '2026-01-01 10:00:00',
                            '000SYN-SEARCH-' || lpad(cast(i as varchar),8,'0'),
                            case when i % 3 = 0 then '合成张三丰' when i % 3 = 1 then '合成张三' else '合成张长名称测试' end,
                            '000GRAPH-00000','合成节点 0',1.01,'CNY','合成检索测试'
                        from range(?) t(i)""", [case_id, args.search_accounts])
            metadata = {"syntheticOnly": True, "fixtureVersion": "graph-interaction.v1",
                        "cases": [fixture_summary(case_id, rows, args.graph_shape, args.graph_seed),
                                  fixture_summary(other_id, other_rows, args.graph_shape, args.graph_seed),
                                  {"caseId": str(empty_id), "nodes": 0, "edges": 0}],
                        "searchAccounts": args.search_accounts,
                        "rendererAssetsOverride": args.graph_assets is not None,
                        "sourceSha256": source_fingerprint(root, args.graph_assets)}
            register_preview_routes(app, root, metadata, graph_assets=args.graph_assets,
                                    agent_workbench=args.agent_workbench, dsh_settings_origin=args.agent_settings_origin, settings_socket=args.settings_socket)
            sample = directory / "synthetic-import.csv"
            with sample.open("w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(["交易流水号", "交易时间", "付款户名", "付款账号", "收款户名", "收款账号", "交易金额", "币种", "摘要"])
                writer.writerow(["SYN-UPLOAD-001", "2026-01-10 09:00:00", "合成甲公司", "000SYN-A", "合成丁公司", "000SYN-D", "7654.32", "CNY", "合成上传示例"])
                writer.writerow(["SYN-UPLOAD-002", "2026-01-11 09:00:00", "合成丁公司", "000SYN-D", "合成戊公司", "000SYN-E", "100.01", "CNY", "合成上传示例"])
            with socket.socket() as listener:
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                listener.bind(("127.0.0.1", args.port))
                origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
                print(f"Synthetic UI: {origin}/workspace/?case_id={case_id}", flush=True)
                print(f"Synthetic G6: {origin}/?case_id={case_id}", flush=True)
                if args.agent_workbench:
                    print(f"Agent workbench: {origin}/synthetic/agent-workbench?case_id={case_id}", flush=True)
                print(f"Synthetic graph benchmark: {origin}/synthetic/graph-benchmark?case_id={case_id}&label_mode=auto", flush=True)
                print(f"Synthetic all-label baseline: {origin}/synthetic/graph-benchmark?case_id={case_id}&label_mode=all", flush=True)
                print(f"Synthetic CSV: {sample}", flush=True)
                print("Disposable synthetic state only. Ctrl-C stops and removes it.", flush=True)
                with preview_bot_sdk(root, origin, args.agent_bot_sdk) as bot_port:
                    app.state.bot_sdk_port = bot_port
                    uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False)).run(sockets=[listener])
        finally:
            with db._lock:
                if db._con is not None:
                    db._con.close()
                    db._con = None


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
