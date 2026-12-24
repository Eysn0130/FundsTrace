"""The installed desktop's knowledge base: engine, models, cases and Harness, as the desktop bootstrap names them.

Nothing here fails the backend's start. Without a checked engine, the product
Qwen or the reviewed Harness, the page opens and reports what is unavailable.
"""
from contextlib import asynccontextmanager
import os
from pathlib import Path
import sys
import threading
from urllib.parse import urlsplit

from ... import db, paths as app_paths
from .. import agent_model, model_runtime
from . import engine as engine_files, paths, routes
from .service import KnowledgeService


class EngineCheck:
    """The engine folder, usable once its executable matches the digest Main was given. Checked off the start, and
    hashed only when the executable is new or changed (first run, an update): a record of the size and modification
    time it was verified at skips reading the 278 MB again. This guards against a damaged file; whoever can replace
    the engine can replace the application as well."""

    def __init__(self, entry, record=None):
        self._record = record
        self.folder = Path(entry["path"]) if entry else app_paths.BUNDLE_DIR / "knowledge-engine"
        self._expected = entry["sha256"] if entry else None
        self._result = None if entry else False
        self._done = threading.Event()
        if entry:
            threading.Thread(target=self._check, daemon=True, name="knowledge-engine-check").start()
        else:
            self._done.set()

    def _check(self):
        executable = self.folder / engine_files.EXECUTABLE
        try:
            stat = executable.stat()
            seen = {"path": str(executable), "sha256": self._expected, "size": stat.st_size, "mtime_ns": stat.st_mtime_ns}
            try:
                if self._record is not None and engine_files.read(self._record) == seen:
                    self._result = True
                    return
            except (OSError, ValueError):
                pass
            engine_files.verify(executable, self._expected)
            self._result = True
            if self._record is not None:
                try:
                    self._record.parent.mkdir(parents=True, exist_ok=True)
                    engine_files.write(self._record, seen)
                except OSError:
                    pass  # checked again at the next start
        except (OSError, ValueError):
            self._result = False
        finally:
            self._done.set()

    def reason(self):
        if not self._done.is_set():
            return "engine_checking"
        return None if self._result else "engine_unavailable"


class ProductModels:
    """models.KnowledgeModels over the desktop's model runtime: the product Qwen is the one chat model, and the embed
    role (Qwen3-Embedding-0.6B) the embedding model. Questions use the knowledge base's "chat" forwarder; indexing
    and Wiki extraction its "batch" forwarder, below the 2+1 review (agent_model.route)."""

    params = None

    def __init__(self, app, engine):
        self._app = app
        self._engine = engine

    def _route(self, kind="chat"):
        return agent_model.route(self._app, kind)

    def engine_reason(self):
        """Why the engine cannot run now (history checks start it), or None."""
        return self._engine.reason()

    def available(self):
        if reason := self._engine.reason():
            return reason
        route = self._route()
        return None if route.get("available") else route.get("reason") or "runtime_absent"

    def batch_ready(self):
        return bool(self._route("batch").get("available"))

    @property
    def embedding_model_id(self):
        # Ready on its own (the fourth download). Until it is in, nothing can be added to a library: the engine
        # indexes every chunk with it.
        return self._route("batch").get("embedding")

    def chat_models(self):
        # Only an installed runtime offers the product Qwen; there is no second size.
        return {"9b": model_runtime.RECHECK} if hasattr(model_runtime.current(self._app), "front") else {}

    def upstream_spec(self, priority, embedding_only=False):
        # Each tier's forwarder answers 429/503 with Retry-After while a higher tier holds the model, which the
        # relay treats as Yield, and cuts requests in flight when it must give way. Indexing alone needs only the
        # embedding model, which the forwarder serves while Qwen cannot run.
        route = self._route("chat" if priority == "foreground" else "batch")
        if not (route.get("available") or embedding_only and route.get("embedding")):
            raise RuntimeError("Local model unavailable")
        return {"kind": "loopback", "port": urlsplit(route["baseUrl"]).port, "key": route["apiKey"]}


def _case(case_id):
    # created_at as /api/cases gives it: the Agent's case incarnation key (id-created_at) must match the library's.
    rows = db.q("SELECT id, created_at FROM cases WHERE id = ?", [int(case_id)])
    return (rows[0]["id"], rows[0]["created_at"]) if rows else None


def attach(app, engine=None, node=None):
    """Mount /api/knowledge on `app` and return the service, or None when its libraries cannot be opened.

    The case library is not opened here: that is for the service's own start.

    `engine` is the bootstrap's {"path", "sha256"} (None: no engine with this run), `node` the Harness's
    Node for the Markdown link helper. Questions use the background review's checked Harness tree."""
    if node:
        # The workers inherit it; it names a file of the installation, never a secret.
        os.environ["FUNDS_TRACE_NODE"] = node
    check = EngineCheck(engine, paths.knowledge_root() / "engine-verified.json")

    def harness():
        locations = getattr(model_runtime.current(app), "review_locations", None)
        return locations() if locations else None

    try:
        service = KnowledgeService(check.folder, ProductModels(app, check), _case, harness=harness)
    except (OSError, RuntimeError, ValueError):
        print("FundsTrace knowledge base unavailable.", file=sys.stderr, flush=True)
        return None
    routes.attach(app, service)
    started = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(application):
        # Asks the case library, so it waits for the service's own start, which opens (and may first upgrade) it.
        # Done before the backend reports ready: Main then sends knowledge/removed to the Recycle Bin.
        async with started(application) as state:
            try:
                service.retire_deleted()
            except OSError:
                pass
            yield state

    app.router.lifespan_context = lifespan
    # DELETE /api/cases/{id} hands the deleted case to the knowledge base (app/main.py).
    app.state.knowledge = service
    return service
