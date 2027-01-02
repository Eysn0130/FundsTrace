"""Owned desktop sidecar. Bootstrap is private stdin, never a command-line token."""
import hmac
import json
import os
from pathlib import Path
import re
import socket
import stat
import sys
import threading
import time


PROTOCOL = 1
STARTING_REPORT_SECONDS = 5
TOKEN_HEADER = b"x-fundstrace-desktop"
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; "
       "worker-src 'self' blob:; object-src 'none'; base-uri 'none'; "
       "frame-src 'self'; frame-ancestors 'self'; form-action 'self'")


_OFFICIAL_REVIEW_FIELDS = {
    "officialBalanceReviewFile", "officialCounterpartyReviewFile", "officialTraceReviewFile",
    "officialPairReviewFile", "officialPdfCellReviewFile", "officialDirectionReviewFile", "officialSubaccountReviewFile", "officialResidenceReviewFile", "officialOpeningReplyReviewFile",
}


def inherit_folder_access():
    """Windows: a private temporary folder keeps the access list of the folder it is made in.

    For mode 0o700 newer Pythons write a list of their own, which lets in everything of the same user, the Agent
    too, and so undoes what desktop/agent-guard set on the app's folders. The folder's own list is the narrower one.
    """
    if os.name != "nt" or getattr(os.mkdir, "inherits", False):
        return
    made = os.mkdir

    def mkdir(path, mode=0o777, *, dir_fd=None):
        return made(path, 0o777 if mode == 0o700 else mode, dir_fd=dir_fd)

    mkdir.inherits = True
    os.mkdir = mkdir


def read_bootstrap(stream):
    line = stream.readline(4097)
    if len(line) > 4096 or not line.endswith("\n"):
        raise ValueError("Invalid desktop bootstrap")
    value = json.loads(line)
    required = {"protocol", "token", "dataDir", "synthetic"}
    optional = {"modelTrial", "modelRuntime", "referenceReviewScopeFile", "bookScopeFile", "knowledgeEngine",
                "knowledgeNode", *_OFFICIAL_REVIEW_FIELDS}
    if (not isinstance(value, dict) or not required <= set(value) <= required | optional
            or type(value["protocol"]) is not int or value["protocol"] != PROTOCOL
            or not isinstance(value["token"], str) or not re.fullmatch(r"[0-9a-f]{64}", value["token"])
            or not isinstance(value["dataDir"], str) or not Path(value["dataDir"]).is_absolute()
            or type(value["synthetic"]) is not bool):
        raise ValueError("Invalid desktop bootstrap")
    if value["synthetic"] and getattr(sys, "frozen", False):
        raise ValueError("Synthetic mode is unavailable in distributed applications")
    if "modelRuntime" in value and (value["synthetic"] or "modelTrial" in value
                                    or not _valid_model_runtime(value["modelRuntime"])):
        raise ValueError("Invalid local model runtime")
    if "knowledgeEngine" in value and not _valid_knowledge_engine(value["knowledgeEngine"]):
        raise ValueError("Invalid knowledge engine")
    if "knowledgeNode" in value and (type(value["knowledgeNode"]) is not str
                                     or not Path(value["knowledgeNode"]).is_absolute()):
        raise ValueError("Invalid knowledge engine")
    if "modelTrial" in value:
        trial = value["modelTrial"]
        directory = Path(value["dataDir"]).resolve()
        if (getattr(sys, "frozen", False) or directory.name != "data"
                or not directory.parent.name.startswith("funds-trace-model-trial-")
                or trial is not None and (type(trial) is not str or len(trial.encode("utf-8")) > 2048)):
            raise ValueError("Model trial requires an isolated source profile")
    if "bookScopeFile" in value and (sys.platform != "darwin" or value["synthetic"]
            or "modelTrial" not in value or value["modelTrial"] is not None
            or value.keys() & _OFFICIAL_REVIEW_FIELDS or "referenceReviewScopeFile" in value
            or type(value["bookScopeFile"]) is not str or not Path(value["bookScopeFile"]).is_absolute()):
        raise ValueError("Book scope requires an isolated owner session")
    if "referenceReviewScopeFile" in value:
        scope = value["referenceReviewScopeFile"]
        if (sys.platform != "darwin" or not value.get("modelTrial") or type(scope) is not str
                or not Path(scope).is_absolute() or len(scope.encode("utf-8")) > 1024):
            raise ValueError("Reference review requires a private Mac model trial scope")
    for field in value.keys() & _OFFICIAL_REVIEW_FIELDS:
        scope = value[field]
        if (sys.platform != "darwin" or value["synthetic"] or not value.get("modelTrial") or type(scope) is not str
                or not Path(scope).is_absolute() or len(scope.encode("utf-8")) > 1024):
            raise ValueError("Official review requires a private Mac model trial scope")
    return value


_MODEL_ROLES = ("d1-2b", "d3-nano", "qwen35-9b")
# The knowledge base's embedding model, when the manifest lists it.
_EMBED_ROLE = "qwen3-embedding-06b"


def _valid_knowledge_engine(value):
    """The installed knowledge engine: its folder and the executable's digest the build verified."""
    return (type(value) is dict and set(value) == {"path", "sha256"} and type(value["path"]) is str
            and Path(value["path"]).is_absolute() and type(value["sha256"]) is str
            and re.fullmatch(r"[0-9a-f]{64}", value["sha256"]) is not None)


def _valid_model_runtime(value):
    """The shape Main sends: one server, three expected weights (and the embedding model's), the memory verdict."""
    def absolute(path):
        return type(path) is str and Path(path).is_absolute()

    if (type(value) is not dict or not {"server", "lowMemory", "weights"} <= value.keys()
            <= {"server", "lowMemory", "weights", "review"} or not absolute(value["server"])
            or type(value["lowMemory"]) is not bool or type(value["weights"]) is not dict
            or set(value["weights"]) - {_EMBED_ROLE} != set(_MODEL_ROLES)):
        return False
    review = value.get("review")
    # The packaged review: its archive, the folder the backend unpacks it into, and its Node.
    if review is not None and (type(review) is not dict or set(review) != {"archive", "unpackRoot", "node"}
                               or not all(absolute(path) for path in review.values())):
        return False
    return all(type(weight) is dict and set(weight) == {"path", "bytes", "sha256"} and absolute(weight["path"])
               and type(weight["bytes"]) is int and weight["bytes"] > 0
               and type(weight["sha256"]) is str and re.fullmatch(r"[0-9a-f]{64}", weight["sha256"])
               for weight in value["weights"].values())


def _read_private_review_file(path, limit):
    """Read only the owner-controlled startup approval, never a renderer path."""
    from ctypes import CDLL, c_int, c_void_p, get_errno
    from errno import ENOENT

    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as source:
        entry = os.fstat(source.fileno())
        if not stat.S_ISREG(entry.st_mode) or entry.st_uid != os.geteuid() or entry.st_mode & 0o077:
            raise ValueError("Review scope must be a private regular file")
        # Darwin's permission bits do not include extended access grants.
        system = CDLL("/usr/lib/libSystem.B.dylib", use_errno=True)
        read_acl = system.acl_get_fd_np
        read_acl.argtypes, read_acl.restype = (c_int, c_int), c_void_p
        acl = read_acl(source.fileno(), 0x100)  # ACL_TYPE_EXTENDED, <sys/acl.h>
        if acl:
            release_acl = system.acl_free
            release_acl.argtypes, release_acl.restype = (c_void_p,), c_int
            release_acl(acl)
            raise ValueError("Review scope must not have an extended ACL")
        if get_errno() != ENOENT:
            raise ValueError("Review scope ACL could not be verified")
        raw = source.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("Review scope is too large")
    return json.loads(raw)


def read_reference_review_scope(path):
    return _read_private_review_file(path, 2048)


class DesktopBoundary:
    """All HTTP requests, including static files, belong to one owned session.

    This boundary is for the standalone product. It grants no Analytix authority.
    The token is injected by Electron Main into this exact loopback origin only.
    """

    def __init__(self, application, token, port):
        self.application = application
        self.canvas_queries = None
        self.token = token.encode("ascii")
        self.host = f"127.0.0.1:{port}".encode("ascii")
        self.origin = b"http://" + self.host

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            return await self.application(scope, receive, send)
        if scope["type"] != "http":
            await send({"type": "websocket.close", "code": 1008})
            return
        headers = scope.get("headers", [])
        values = lambda name: [v for k, v in headers if k.lower() == name]
        tokens, hosts, origins = values(TOKEN_HEADER), values(b"host"), values(b"origin")
        authorized = (len(tokens) == 1 and hmac.compare_digest(tokens[0], self.token)
                      and hosts == [self.host]
                      and (not origins or origins == [self.origin])
                      and all(v in (b"same-origin", b"none") for v in values(b"sec-fetch-site")))

        async def secured_send(message):
            if message["type"] == "http.response.start":
                message = dict(message)
                original = [(k, v) for k, v in message.get("headers", [])
                            if k.lower() not in (b"content-security-policy", b"cache-control")]
                message["headers"] = original + [
                    (b"content-security-policy", CSP.encode("ascii")),
                    (b"cache-control", b"no-store"),
                    (b"x-content-type-options", b"nosniff"),
                    (b"referrer-policy", b"no-referrer"),
                ]
            await send(message)

        async def reply(status, body):
            payload = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            await secured_send({"type": "http.response.start", "status": status,
                                "headers": [(b"content-type", b"application/json")]})
            await secured_send({"type": "http.response.body", "body": payload})

        if not authorized:
            return await reply(403, {"error": "desktop_session_required"})
        if scope["path"] == "/__desktop/health" and scope["method"] == "GET":
            return await reply(200, {"protocol": PROTOCOL, "service": "FundsTrace", "ready": True})
        if scope["path"] == "/__desktop/agent-model" and scope["method"] == "GET":
            # The panel's default model is for Main only, which asks with Node's http. Chromium sends
            # Sec-Fetch-* on every request a page makes here and a script cannot remove them, so the
            # key never reaches a renderer (Main adds the session token to its pages' requests too).
            if any(name.lower().startswith(b"sec-fetch-") for name, _ in headers):
                return await reply(403, {"error": "desktop_main_required"})
            from app.services import agent_model
            return await reply(200, agent_model.describe(self.application))
        from app.services import book_scope
        books = book_scope.active
        if books and not books.permits_http(scope):
            return await reply(403, {"error":"book_scope_required"})
        if scope["path"] == "/__desktop/canvas-query" and scope["method"] == "POST":
            if (books or origins or values(b"x-ft-canvas-owner") != [b"desktop-main"]
                    or any(name.lower().startswith(b"sec-fetch-") for name, _ in headers)):
                return await reply(403, {"error": "desktop_main_required"})
            if self.canvas_queries is None:
                from app.services.canvas_query import CanvasQueries
                self.canvas_queries = CanvasQueries()
                self.application.state.canvas_queries = self.canvas_queries
            return await self.canvas_queries.serve(receive, reply)
        if scope["path"] == "/__desktop/read-document" and scope["method"] == "POST":
            # A file of the case folder, handed over by Main as bytes and read in a process of its own. No case is opened.
            if (books or origins or values(b"x-ft-canvas-owner") != [b"desktop-main"]
                    or any(name.lower().startswith(b"sec-fetch-") for name, _ in headers)):
                return await reply(403, {"error": "desktop_main_required"})
            from app.services.file_reading import serve
            return await serve(receive, reply)
        return await self.application(scope, receive, secured_send)


def main():
    # Configure state before importing any application module. No CWD discovery,
    # browser opener, fixed port, or connection to an already-running service.
    # Node writes UTF-8 bytes; frozen Python ignores PYTHONUTF8 and Windows pipes
    # otherwise inherit the locale encoding, corrupting Chinese data directories.
    sys.stdin.reconfigure(encoding="utf-8", errors="strict")
    bootstrap = read_bootstrap(sys.stdin)
    protocol_output = sys.stdout
    sys.stdout = sys.stderr
    server = port = runtime = None
    lost = False

    def report(value):
        # A closed channel means the host is gone: stop instead of
        # serving on as an orphan that holds the database.
        nonlocal lost
        try:
            print(json.dumps(value), file=protocol_output, flush=True)
            return True
        except (OSError, ValueError):
            lost = True
            if server is not None:
                server.should_exit = True
            return False

    def supervise():
        # Preparing an upgraded case library can outlast the host's stall timer. Report progress (no values) from
        # here until the server is serving, whichever step opens the library first. A start that fails ends the
        # main thread, and with it these reports: the host then sees the process exit.
        reported = time.monotonic()
        while server is None or not (server.started or server.should_exit):
            time.sleep(0.025)
            if not threading.main_thread().is_alive():
                return
            if time.monotonic() - reported >= STARTING_REPORT_SECONDS:
                reported = time.monotonic()
                if not report({"protocol": PROTOCOL, "starting": True}):
                    return
        if not server.started:
            return
        # Application diagnostics belong to stderr; the bootstrap channel
        # never contains session tokens or business values.
        if not report({"protocol": PROTOCOL, "port": port}):
            return
        try:
            for _ in sys.stdin:
                break
        finally:
            # The host waits only seconds for this process before it gives
            # up on an update: end the models first, failing their requests.
            try:
                if runtime is not None:
                    runtime.close()
            finally:
                server.should_exit = True

    threading.Thread(target=supervise, daemon=True, name="desktop-parent").start()
    directory = Path(bootstrap["dataDir"]).resolve()
    os.environ["FUND_DATA_DIR"] = str(directory)
    os.environ["MPLCONFIGDIR"] = str(directory / ".cache" / "matplotlib")
    if bootstrap["synthetic"]:
        import importlib
        importlib.import_module("desktop_synthetic").seed()

    from app.main import app
    from app import db
    from app.services import imports as import_service
    # An import redone at start writes after this window's first screen (P6).
    import_service.expect_first_screen()
    if "modelRuntime" in bootstrap:
        from app.services import model_runtime

        runtime = app.state.model_runtime = model_runtime.from_bootstrap(bootstrap["modelRuntime"])
        # A long write short of memory first asks the local models to make way; on a small computer every large one.
        db.set_memory_relief(getattr(runtime, "hold_for_write", None), always=getattr(runtime, "small_memory", False))
    if sys.platform == "darwin" and not bootstrap["synthetic"] and "modelTrial" not in bootstrap:
        from app.services import ordinary_book_review
        ordinary_book_review.active = ordinary_book_review.BookReview(directory, _read_private_review_file)
        from app.services import ordinary_posting_review
        ordinary_posting_review.active = ordinary_posting_review.PostingReview(directory, _read_private_review_file)
    if "modelTrial" in bootstrap:
        from app.services.desktop_model_trial import parse_model_endpoints

        endpoints = parse_model_endpoints(bootstrap["modelTrial"])
        app.state.desktop_model_trial = (endpoints,)
        if "referenceReviewScopeFile" in bootstrap:
            from app.services.import_reference_trial import DesktopReferenceScope
            from app.services.import_verbatim_balance import _host_allowed

            if not _host_allowed(endpoints):
                raise ValueError("Reference review requires an approved local runtime")
            path = Path(bootstrap["referenceReviewScopeFile"])
            approval = read_reference_review_scope(path)
            if isinstance(approval, dict) and "install" in approval and bootstrap["synthetic"]:
                raise ValueError("Official reference review requires an owned source trial")
            app.state.desktop_reference_review_scope = DesktopReferenceScope(approval, path.parent, endpoints)
        official = bootstrap.keys() & _OFFICIAL_REVIEW_FIELDS
        if official:
            from app.services.desktop_official_balance import DesktopOfficialBalanceScope, DesktopOfficialCounterpartyScope
            from app.services.desktop_official_trace import DesktopOfficialTraceScope
            from app.services.desktop_official_pair import DesktopOfficialPairScope
            from app.services.import_source_direction_review import DesktopOfficialDirectionScope
            from app.services.subaccount_choice import DesktopSubaccountScope
            from app.services.reported_residence import DesktopResidenceScope
            from app.services.opening_name_response import DesktopOpeningReplyScope
            from app.services.import_verbatim_balance import _host_allowed

            if not _host_allowed(endpoints):
                raise ValueError("Official review requires an approved local runtime")
            scopes = {
                "officialBalanceReviewFile": ("desktop_official_balance_scope", DesktopOfficialBalanceScope),
                "officialCounterpartyReviewFile": ("desktop_official_counterparty_scope", DesktopOfficialCounterpartyScope),
                "officialTraceReviewFile": ("desktop_official_trace_scope", DesktopOfficialTraceScope),
                "officialPairReviewFile": ("desktop_official_pair_scope", DesktopOfficialPairScope),
                "officialOpeningReplyReviewFile": ("desktop_opening_reply_scope", DesktopOpeningReplyScope),
                "officialResidenceReviewFile": ("desktop_residence_scope", DesktopResidenceScope),
                "officialSubaccountReviewFile": ("desktop_subaccount_scope", DesktopSubaccountScope),
                "officialDirectionReviewFile": ("desktop_official_direction_scope", DesktopOfficialDirectionScope),
            }
            if "officialPdfCellReviewFile" in official:
                from app.services.pdf_cell_review import ApprovedCell
                path = Path(bootstrap["officialPdfCellReviewFile"])
                app.state.approved_pdf_cell = ApprovedCell.from_owner(
                    path, _read_private_review_file, directory, endpoints)
            for field in official - {"officialPdfCellReviewFile"}:
                state, scope_type = scopes[field]
                path = Path(bootstrap[field])
                setattr(app.state, state, scope_type(_read_private_review_file(path, 16384), path.parent, endpoints))
    from app.services import book_scope
    marker = directory / "book-bound"
    if marker.exists() or "bookScopeFile" in bootstrap:
        owner = _read_private_review_file(bootstrap["bookScopeFile"],8192)
        grant_path = Path(owner["binding"])
        grant = _read_private_review_file(grant_path,8192)
        commitment = grant["account_set_commitment_sha256"]
        if (directory != Path(owner["data_dir"]).resolve() or grant["student_scope_sha256"] != owner["student_scope_sha256"]
                or marker.read_text() != commitment or owner["source_sha256"] != grant["archive_sha256"]):
            raise ValueError("Book scope does not bind this owner profile")
        bound = book_scope.BookScope(grant,directory,owner["case_id"],owner["canvas_id"])
        live = directory / "pair-live.json"
        if live.exists():
            from app.services import imports
            original = imports._registered_original(bound.case_id, json.loads(live.read_bytes())["source_id"])
            if original["active"] and original["active_batch_id"] is not None:
                with imports._source(original, snapshot=True) as source:
                    bound.bind(source)
        book_scope.active = bound
    from app.services.knowledge import ENTRY_OPEN as KNOWLEDGE_OPEN
    knowledge = None
    # While the knowledge base is closed nothing of it runs: no engine digest, library, lock or routes, and nothing
    # in the data folder (the entry script stays the empty one). The packaging checks the engine's digest.
    if KNOWLEDGE_OPEN:
        from app.services.knowledge import desktop as knowledge_desktop
        # Without an engine (source runs) the page opens and reports the engine unavailable.
        knowledge = knowledge_desktop.attach(app, bootstrap.get("knowledgeEngine"), bootstrap.get("knowledgeNode"))
    import uvicorn

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        wrapped = DesktopBoundary(app, bootstrap["token"], port)
        server = uvicorn.Server(uvicorn.Config(wrapped, log_level="error", access_log=False,
                                              ws="none", lifespan="on", timeout_graceful_shutdown=10))
        try:
            if not lost:
                server.run(sockets=[listener])
        finally:
            server.should_exit = True  # a failed start is not reported as starting while it closes
            if knowledge is not None:
                # Its workers use the model forwarder below: end them first.
                knowledge.close()
            if runtime is not None:
                from app.services import agent_model
                agent_model.close(app)
                runtime.close()
            db.close()


def knowledge_child(argv):
    """A frozen backend also runs its isolated workers (knowledge base, PDF text, tables of an archive), which read no bootstrap."""
    if argv == ["--knowledge-worker"]:
        from app.services.knowledge import worker
        worker.main()
        return True
    if argv == ["--knowledge-intake"]:
        from app.services.knowledge import intake
        intake.main()
        return True
    if argv[:1] == ["--table-reader"] and len(argv) == 2 and argv[1].isdecimal():
        from app import member_readers
        member_readers.main(int(argv[1]))
        return True
    if argv == ["--pdf-glyphs"]:
        from app import pdf_glyphs
        pdf_glyphs.main()
        return True
    return False


if __name__ == "__main__":
    inherit_folder_access()
    if knowledge_child(sys.argv[1:]):
        sys.exit(0)
    try:
        main()
    except (KeyboardInterrupt, BrokenPipeError):
        pass
    except Exception as error:
        # Do not echo bootstrap, paths, signing configuration or import values.
        print("FundsTrace backend failed to start or stopped unexpectedly.", file=sys.stderr, flush=True)
        # Record only once the database module (and so the bootstrap's data
        # directory) is loaded; the record holds the class and code
        # locations, never values.
        if "app.db" in sys.modules:
            try:
                from app import diagnostics
                diagnostics.record("backend_stopped", error=error)
            except Exception:
                pass
        sys.exit(1)
