"""The knowledge page's state and operations: one window, one session, one task at a time.

Two scopes, each its own workspace: "case" (the library of the case the window is
bound to) and "general". A window epoch token is issued each time the page script
loads. Every bind replaces the page session. A submitted publication keeps
its original case and workspace lock until it settles. A new page can follow
it only in that same case and scope. Agent questions belong to the case they
were asked in, not to a page: each case has its own desk for them, and what the
pages open, switch or reload leaves a question alone.
"""
import base64
import collections
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import signal
import subprocess
import sys
import threading
import time

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder

from ... import paths as app_paths
from . import agent, engine as engine_files, evidence, intake, library, lookup, materials, notes, offline, organize, paths, review
from . import staging as staging_files, vault

CHANGED = "当前案件或会话已经改变。"
SCOPES = ("case", "general")
# A page polls its task's status every 0.5–1.7 seconds; one silent this long has been closed, reloaded or hidden.
PAGE_SILENT_SECONDS = 8
NO_EMBEDDING = "本机检索模型尚未下载完成，下载完成后才能导入资料和写笔记。"
SOURCE_UNAVAILABLE = "未找到可核对的原件，或文件内容已改变。"
OTHER_WINDOW_BUSY = "另一个窗口正在处理知识库任务，完成后再打开。"
# Why a question ended without an answer, by the worker's failure code; anything else keeps the general text.
ASK_FAILED = {
    "harness_exit": "本机查证助手中途停止，可能是本机模型仍在加载或正被其他任务占用。请稍后重试。",
    "model_failed": "本机模型多次未能响应，本次查证已停止。请稍后重试。",
    "no_evidence": "本次查证未完成，未能形成可核对的答复。请稍后重试。",
    "stale": "知识库版本已更新，请重新提问。",
    "source": SOURCE_UNAVAILABLE,
}

STALE_QUESTION = "查证请求已经失效。"
STALE_CITATION = "无法核对这份引文的案件、版本或原件，请在主页重新查证。"
_LOCATOR = re.compile(r"(case|general)-v([1-9][0-9]{0,15})-r([0-9]{1,8})"
                      r"(?:-b([0-9]{1,8})-([0-9]{1,8})-([0-9]{1,8}))?-([0-9a-f]{64})")


def _expired():
    # Distinguish a revoked page from a retryable conflict (e.g. a busy library).
    return HTTPException(409, CHANGED, headers={"X-FTKB-Binding": "expired"})


def _seal(key, *fields):
    data = json.dumps(fields, ensure_ascii=True, separators=(",", ":"), sort_keys=True).encode()
    return hmac.digest(key, data, "sha256").hex()


def _citation_key(case_root, *, issue=False):
    # Local to this case incarnation. Never use a relay, model or desktop credential.
    path = paths.check_workspace(case_root) / "citation.json"
    if path.is_symlink():
        raise ValueError("Invalid citation marker")
    if issue and not path.exists():
        engine_files.write(path, secrets.token_hex(32))
    marker = engine_files.read(path)
    if not isinstance(marker, str) or not re.fullmatch("[0-9a-f]{64}", marker):
        raise ValueError("Invalid citation marker")
    return bytes.fromhex(marker)


def _locator(key, case, scope, version, ordinal, doc, point):
    target = f"{scope}-v{version['sequence']}-r{ordinal}"
    if point is not None:
        block, start, end = point
        if (any(type(n) is not int for n in point) or not 0 <= block < len(doc["locations"])
                or not 0 <= start < end <= len(doc["locations"][block]["text"])):
            raise ValueError("Invalid source position")
        target += f"-b{block}-{start}-{end}"
    # The raw snapshot and the reader projection differ by display-only worksheet cells.
    rows = [(row["where"], row["text"]) for row in doc["locations"]]
    proof = _seal(key, case, version["head"], target, doc["id"], doc["name"], doc["sha256"], doc.get("parts"), rows)
    return target + "-" + proof


def _resolve_citation(locator, case, scope, version, docs):
    try:
        match = _LOCATOR.fullmatch(locator)
        if not match or match[1] != scope or int(match[2]) != version["sequence"] or not version["head"]:
            raise ValueError("Stale citation")
        ordinal = int(match[3])
        point = [int(match[i]) for i in (4, 5, 6)] if match[4] else None
        doc = docs[ordinal]
        case_root = paths.case_root(case["id"])
        key = _citation_key(case_root)
        if not doc.get("locations"):
            root = case_root if scope == "case" else paths.general_root()
            doc = {**doc, "locations": materials.reread(root / version["head"], doc)}
        expected = _locator(key, case, scope, version, ordinal, doc, point)
        if not hmac.compare_digest(locator, expected):
            raise ValueError("Changed source")
        return doc, point
    except (OSError, ValueError, TypeError, KeyError, IndexError):
        raise HTTPException(409, STALE_CITATION) from None


def _ask_documents(workspace, head):
    try:
        documents = library.snapshot(workspace, head)["documents"]
        if not isinstance(documents, list):
            raise ValueError("Invalid document list")
        return documents
    except (OSError, ValueError, KeyError, TypeError):
        raise HTTPException(409, SOURCE_UNAVAILABLE) from None


def _stamp(path):
    try:
        info = path.lstat()
        return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns
    except OSError:
        return None


def _desk_view(root, head):
    view = library.snapshot(root, head)
    if not head:
        return view
    view = review.project(view, root / head, workspace=True)
    view.pop("_decision_keys", None)
    # A receipt may predate current source checks. Resolve its label only
    # against this edition's published page, never the current head or slug.
    change = view.get("change")
    if change is not None:
        version = change.get("version")
        title = next((p["title"] for p in view["pages"] if p["id"] == change.get("id")
                      and type(version) is int and p["version"] == version), None)
        view["change"] = {**change, "title": title or "变更标题无法核验"}
    if "desk_edges" in view:
        view["desk_edges"] = len(view["graph"]["edges"])
    return view


def _edition_summary(view):
    generation = view.get("generation", {})
    return {"names": [d["name"] for d in view["documents"]], "pages": len(view["pages"]),
            "notes": sum(bool(p.get("manual")) for p in view["pages"]),
            "edges": len(view["graph"]["edges"]), "change": view.get("change"),
            "model": generation.get("model"), "mode": generation.get("mode"),
            "target": next((d["name"] for d in view["documents"] if d["id"] == generation.get("target")), None)}


def spawn_worker(payload):
    """Start one worker process, hand it `payload` and return the running process."""
    if getattr(sys, "frozen", False):
        # desktop_backend.py runs worker.main() for this argument, before it reads any bootstrap.
        command = [sys.executable, "--knowledge-worker"]
    else:
        # -I drops the working directory from sys.path, so name the source root explicitly.
        entry = ("import runpy, sys; sys.path.insert(0, sys.argv.pop(1)); "
                 "runpy.run_module('app.services.knowledge.worker', run_name='__main__', alter_sys=True)")
        command = [sys.executable, "-I", "-u", "-c", entry, str(app_paths.ROOT)]
    options = {}
    if os.name == "nt":
        # A console of its own: the engine's CTRL_BREAK stays inside this worker's group.
        info = subprocess.STARTUPINFO()
        info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        info.wShowWindow = subprocess.SW_HIDE
        options.update(creationflags=subprocess.CREATE_NEW_CONSOLE, startupinfo=info)
    else:
        # Its own process group, so cancelling ends its descendants too.
        options.update(start_new_session=True)
    proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            cwd=app_paths.ROOT, env={**os.environ, **engine_files.BLACKHOLE}, **options)
    try:
        proc.stdin.write(json.dumps(payload).encode())
        proc.stdin.close()
    except OSError:
        terminate(proc)
        raise
    return proc


def terminate(proc):
    """End a worker and everything it started. On Windows its nested kill-on-close job ends the rest."""
    if proc.poll() is None:
        try:
            if os.name == "nt":
                proc.terminate()
            else:
                os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        proc.wait(timeout=5)


class KnowledgeService:
    """`engine`: the WeKnora folder. `models`: a models.KnowledgeModels. `case_lookup(case_id)`:
    the open case's (id, created_at) from the cases table, or None. `harness`: the verified
    Harness locations {"files", "node", "profile"} for questions, or None, or a callable that
    returns them when a question starts (the desktop's review tree may be checked later)."""

    def __init__(self, engine, models, case_lookup, *, harness=None):
        self.engine = Path(engine)
        self.models = models
        self.case_lookup = case_lookup
        self.harness = harness
        general = paths.general_root()
        if not general.exists():
            library.seed(general)
        self.owners = {"general": library.own(general)}
        # The case libraries held here, by case id: for the page, for a publication, for questions.
        self.held = {}
        self.workspaces = {"case": None, "general": general}
        self.recovered = {"general": staging_files.reconcile(general)}
        # How the last import of a library ended if something was left out, until a page has shown it (`status`).
        self.ended = {}
        self.root = None
        # Window tokens of pages that loaded the entry script, newest last; only these can bind.
        # Every workbench page waits for its entry script, so noting a token has a lock of its own, held for that alone.
        self.issued = collections.OrderedDict()
        self.issuing = threading.Lock()
        # A draft can change (including save then discard) without a publication.
        self.draft_changes = collections.Counter()
        self.home_key = secrets.token_bytes(32)
        self.harness_check = None
        # Held through whole requests, so nothing done under it may wait for the database's writer (an import holds
        # that for minutes): `case_lookup` reads what is committed. A thread that needs both takes the writer first.
        self.lock = threading.RLock()
        self.active = {"generation": -1, "session": "", "request": 0, "window": None, "scope": "case",
                       "case": None, "seen": 0.0, "left": False}
        # Each case's questions, by case id (`_desk`), whatever case the pages show.
        self.desks = {}
        self.closed = False
        self.task = {"busy": False, "event": None}
        self.staging = {}
        self.last_export = {}
        self.scan_lock = threading.Lock()
        self.journal = paths.knowledge_root() / "events.jsonl"
        self.journal_failed = False
        lookup.owners[paths.knowledge_root()] = self
        # The library lock above is held, so no question of another process is using these.
        if left := agent.sweep(paths.knowledge_root() / "scratch"):
            self.record("scratch_left", folders=left)

    # -- bookkeeping

    def record(self, event, **data):
        # A diagnostic stream is not a commit receipt. In particular a sharing
        # violation must not strand a task or turn a durable publication into an error.
        try:
            with self.journal.open("a", encoding="utf8") as out:
                out.write(json.dumps(dict(event=event, at=time.time(), **data)) + "\n")
        except OSError:
            self.journal_failed = True

    def prepared_harness(self, wait):
        """The Harness locations or None, or False while they are still being checked.

        Unpacking and checking the tree takes seconds after an installation. The page's status probe and the
        Agent's request both have time limits, so the check runs on its own thread; a caller waits for at
        most `wait` seconds."""
        if not callable(self.harness):
            return self.harness
        check = self.harness_check
        if check is None:
            check = self.harness_check = {}

            def run():
                try:
                    check["found"] = self.harness()
                except Exception as error:
                    check["error"] = error

            check["thread"] = threading.Thread(target=run, name="knowledge-harness", daemon=True)
            check["thread"].start()
        check["thread"].join(wait)
        if check["thread"].is_alive():
            return False
        self.harness_check = None
        if "error" in check:
            raise check["error"]
        return check["found"]

    def invalidate(self, reason="superseded"):
        self.staging.clear()
        self.last_export.clear()
        if reason != "cancelled":
            self.active.pop("registered", None)
            self.active.update(session="", page_binding=None, displayed=None)
        # Revoking page access never transfers or discards a submitted write.
        # Losing the originating case, cancellation and shutdown still stop it.
        if self.task.get("home_id") and reason != "shutdown":
            return
        if self.task["busy"] and self.task.get("case"):
            if reason == "superseded":
                return
            if reason in ("case_changed", "case_deleted") and self.task["case"] != self.active["case"]:
                return
        self.stop_task(reason)

    def stop_task(self, reason):
        old = self.task
        self.task = {"busy": False, "event": None}
        proc = old.get("process")
        if old["busy"]:
            self.record(reason, action=old["action"], seq=old["seq"])
            if proc:
                terminate(proc)
        if old.get("home_id"):
            for desk in self.desks.values():
                if desk["asked"].get(old["home_id"]) is old:
                    del desk["asked"][old["home_id"]]
        self.release()

    def hold(self, case, root):
        """Own a case library. What an interrupted publication left is settled before anything else uses it."""
        if case["id"] in self.held:
            return
        owner = library.own(root)
        try:
            found = staging_files.reconcile(root)
        except BaseException:
            owner.close()
            raise
        self.held[case["id"]] = owner
        # Shown when the case's page opens, also when a question held the library first.
        if any(found.values()) or case["id"] not in self.recovered:
            self.recovered[case["id"]] = found

    def release(self):
        """Let go of the case libraries that no page, publication or question uses."""
        used = {case["id"] for case in (self.active["case"], self.task["busy"] and self.task.get("case")) if case}
        for key in [key for key in self.held if key not in used and key not in self.desks]:
            self.held.pop(key).close()

    def open_page(self):
        """The entry script (rail.js) with a new window token. Loading it changes nothing else: a running task and
        the bound session go on until a page with another token really binds (`bind`)."""
        source = (paths.web_assets() / "rail.js").read_text("utf8")
        if source.count("__FTKB_WINDOW__") != 1:
            raise RuntimeError("The knowledge entry needs exactly one window binding")
        window = secrets.token_hex(16)
        with self.issuing:
            self.issued[window] = ((-1, -1), None)
            if len(self.issued) > 32:
                self.issued.popitem(last=False)
        return source.replace("__FTKB_WINDOW__", window)

    def note_order(self, window, order, target):
        """Remember a window's last request, unless its token has been retired meanwhile."""
        with self.issuing:
            if window in self.issued:
                self.issued[window] = (order, target)

    def leave(self, body):
        """A page is going away (a reload, a closed window). Its session stands until another page binds, but a
        background bind may now take the library over."""
        with self.lock:
            window = body.get("window")
            if isinstance(window, str) and window == self.active["window"]:
                self.active["left"] = True
        return {"ok": True}

    # -- case binding

    def lookup(self, case_id):
        """The case as {"id", "created_at"} if it exists now, else None."""
        if not isinstance(case_id, str):
            return None
        try:
            paths.case_root(case_id)
        except ValueError:
            return None
        row = self.case_lookup(case_id)
        if row is None:
            return None
        key, created = row
        if str(key) != case_id:
            return None
        return {"id": case_id, "created_at": str(jsonable_encoder(created))}

    def open_case(self, case):
        """The case library, created on first use. A library of a deleted case with the same id is not read."""
        root = paths.case_root(case["id"])
        marker = root / "case.json"
        expected = {"case_id": case["id"], "created_at": case["created_at"]}
        try:
            if not root.exists():
                library.seed(root)
                engine_files.write(marker, expected)
            elif not marker.exists() and library.state(root)["sequence"] == 0:
                # Seeded but interrupted before the case was recorded; nothing was ever stored.
                engine_files.write(marker, expected)
            stored = engine_files.read(marker) if marker.exists() else None
        except (OSError, ValueError):
            raise HTTPException(409, "无法读取当前资料版本，请检查本机目录后重新打开。") from None
        if stored != expected:
            raise HTTPException(409, "该案件编号的知识库属于已删除的案件，未读取。")
        return root

    def retire_deleted(self):
        """Move libraries of deleted cases to knowledge/removed; Main sends that folder's entries to the Recycle Bin.

        A library belongs to a deleted case when no case has its id, or the case with that id was created at another
        time (case.json). A library that is open elsewhere, or whose marker cannot be read, stays where it is."""
        folder = paths.knowledge_root() / "cases"
        moved = 0
        if not folder.is_dir():
            return moved
        removed = paths.knowledge_root() / "removed"
        for root in sorted(folder.iterdir()):
            if root.is_symlink() or not root.is_dir():
                continue
            try:
                paths.case_root(root.name)
                marker = engine_files.read(root / "case.json")
            except (OSError, ValueError):
                continue
            case = self.lookup(root.name)
            if case and {"case_id": case["id"], "created_at": case["created_at"]} == marker:
                continue
            try:
                owner = paths.own(root)
            except (OSError, RuntimeError):
                continue
            owner.close()
            removed.mkdir(exist_ok=True)
            try:
                os.replace(root, removed / (root.name + "-" + secrets.token_hex(4)))
                moved += 1
            except OSError:
                continue
        return moved

    def case_deleted(self, case_id):
        """Right after a case is deleted: its library leaves knowledge/cases at once (Main sends it to the
        Recycle Bin). An open library is closed first; its running task stops."""
        with self.lock:
            desk = self.desks.get(str(case_id))
            if desk and self.task.get("home_id") in desk["asked"]:
                self.stop_task("case_deleted")
            self.desks.pop(str(case_id), None)
            case = self.active["case"]
            if case and case["id"] == str(case_id):
                self.invalidate("case_deleted")
                self.workspaces["case"] = None
                self.active["case"] = None
                if self.active["scope"] == "case":
                    self.root = None
            elif (self.task.get("case") or {}).get("id") == str(case_id):
                self.stop_task("case_deleted")
            self.recovered.pop(str(case_id), None)
            self.ended.pop(str(case_id), None)
            self.release()
            return self.retire_deleted()

    def switch_case(self, case, root):
        if self.active["case"] == case:
            return
        self.workspaces["case"] = None
        self.active["case"] = None
        try:
            self.hold(case, root)
        except (RuntimeError, OSError):
            self.release()
            raise HTTPException(409, "知识库正由其他程序使用，请关闭后重试。") from None
        self.workspaces["case"] = root
        self.active["case"] = case
        self.release()

    def valid_case(self, case, root):
        if not case or not root:
            return False
        try:
            marker = paths.check_workspace(root) / "case.json"
            expected = {"case_id": case["id"], "created_at": case["created_at"]}
            if self.lookup(case["id"]) == case and not marker.is_symlink() and engine_files.read(marker) == expected:
                return True
        except (OSError, ValueError):
            pass
        return False

    def valid(self):
        if self.valid_case(self.active["case"], self.workspaces["case"]):
            return True
        self.invalidate("case_changed")
        return False

    def _desk(self, case, asking):
        """The desk of the case a question is asked in. Looking up the catalog, a question's first step, opens
        the library itself: no page has to be opened first and no page loses its own.
        None when another program has the library."""
        desk = self.desks.get(case["id"])
        if desk and desk["case"] == case:
            return desk
        if not asking:
            raise HTTPException(409, STALE_QUESTION)
        root = self.open_case(case)
        try:
            self.hold(case, root)
        except (RuntimeError, OSError):
            return None
        desk = self.desks[case["id"]] = {"case": case, "root": root, "token": secrets.token_hex(16),
                                         "waiting": {}, "asked": collections.OrderedDict()}
        return desk

    def _library(self, desk, scope):
        return desk["root"] if scope == "case" else self.workspaces["general"]

    def _version(self, desk, scope):
        if self.desks.get(desk["case"]["id"]) is not desk or not self.valid_case(desk["case"], desk["root"]):
            raise _expired()
        return self._state(self._library(desk, scope))

    def same_case(self, body):
        case = self.active["case"]
        if not case or body.get("case") != case["id"]:
            raise _expired()

    def current(self, session, workspace=None):
        if not self.active["session"] or session != self.active["session"] or not self.valid():
            raise _expired()
        return self._state(workspace or self.root)

    def _state(self, workspace):
        try:
            return library.state(paths.check_workspace(workspace))
        except (OSError, ValueError):
            raise HTTPException(409, "无法读取当前资料版本，请检查本机目录后重新打开。") from None

    def session(self, body):
        self.same_case(body)
        # The multipart preview and native clients pass only the per-bind session.
        # A supplied page or scope must agree with it, including on status and cancel.
        if ("page_binding" in body or "scope" in body) and (
                body.get("scope") != self.active["scope"] or not body.get("page_binding")
                or body["page_binding"] != self.active.get("page_binding")):
            raise _expired()
        version = self.current(body.get("session"))
        self.active["seen"] = time.monotonic()
        return version

    def revision(self, body):
        version = self.session(body)
        if type(body.get("seq")) is not int or version["sequence"] != body["seq"]:
            raise HTTPException(409, "版本已更新，请重新打开本页。")
        return version

    def checked(self, body):
        version = self.revision(body)
        return version, library.snapshot(self.root, version["head"])

    def checked_page(self, body, *, draft=False):
        version, view = self.checked(body)
        # Native note clients predate page bindings. A Wiki revision, including
        # clearing its draft, always needs the binding returned by the desk.
        item = body.get("draft") if draft else body
        if item is None:
            item = organize.draft(self.root, version) or {}
        if (isinstance(item, dict) and "page_binding" not in body and "scope" not in body and not item.get("wiki")
                and (item.get("id") is None or item["id"] in view.get("note_ids", []))):
            return version, view
        if not body.get("page_binding"):
            raise _expired()
        return version, view

    def nine(self):
        return "9b" in self.models.chat_models()

    def draft_revision(self, version, draft):
        return _seal(self.home_key, "draft_revision", self.active["case"], self.active["scope"],
                     version["head"], version["sequence"], self.draft_changes[self.root], draft)

    def manifest(self, version):
        root = self.root
        failures = (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError,
                    RuntimeError, subprocess.SubprocessError)
        folder = root / version["head"] if version["head"] else None
        registry = _stamp(folder / "view.json") if folder else None
        try:
            view = _desk_view(root, version["head"])
            summaries = {version["head"]: _edition_summary(view)}
        except failures:
            raise HTTPException(409, "原件校验未通过，已停止显示该版本。") from None

        def preview(head):
            # Reuse only small summaries within this manifest. Each distinct
            # edition must pass its own original and revision checks.
            if head not in summaries:
                try:
                    earlier = _desk_view(root, head)
                    # Returning to an edition still takes every original of it (library.verify_snapshot).
                    summaries[head] = ({"unavailable": True} if any(d.get("unavailable") for d in earlier["documents"])
                                       else _edition_summary(earlier))
                except failures:
                    summaries[head] = {"unavailable": True}
            return summaries[head]

        history = [preview(head) for head in version["lineage"]]
        undone = version.get("undone", [])
        branches = []
        for branch in reversed(version.get("branches", [])):
            chain = branch["lineage"]
            item = preview(chain[-1] if chain else None)
            if item.get("unavailable"):
                branches.append({"number": branch["number"], "unavailable": True})
                continue
            branches.append({"number": branch["number"], "editions": len(chain), "pages": item["pages"],
                             "notes": item["notes"], "restorable": len(branch.get("undone", [])),
                             "names": item["names"], "edges": item["edges"],
                             "title": (item["change"] or {}).get("title") or item["target"]})
        nine = self.nine()
        draft = organize.draft(root, version)
        if folder:
            visible = [d for d in view["documents"] if not d.get("unavailable")]
            files = (folder / "originals" / d["sha256"] for d in visible)
            watched = {path: _stamp(path) for path in files}
            if materials.lost(folder, visible) or not registry or registry != _stamp(folder / "view.json"):
                raise HTTPException(409, SOURCE_UNAVAILABLE)
            self.active["displayed"] = version["sequence"], folder, registry, watched
        else:
            self.active["displayed"] = None
        return {"seq": version["sequence"], "scope": self.active["scope"], "history": history, "view": view,
                # Correlate local text for read-only recovery. No operation
                # accepts this in place of a session, edition or draft revision.
                "draft_scope": _seal(self.home_key, "draft_scope", self.active["case"], self.active["scope"]),
                "draft_context": _seal(self.home_key, "draft", self.active["case"], self.active["scope"],
                                       version["head"], version["sequence"]),
                "diagnostics_unavailable": self.journal_failed, "branches": branches,
                "desk": organize.visible(organize.load(root), view["pages"]),
                "reading": organize.reading(self.workspaces["general"], nine),
                "draft": draft, "draft_revision": self.draft_revision(version, draft),
                "restorable": len(undone), "redo": bool(undone), "restore_preview": preview(undone[0]) if undone else None,
                "nine": nine, "choice": False,
                "batch": self.models.batch_ready(), "embedding": bool(self.models.embedding_model_id)}

    def bind(self, body):
        with self.lock:
            if self.closed:
                raise _expired()
            # A question never holds a page up: it goes on beside whatever the page opens.
            busy = self.task["busy"] and not self.task.get("home_id")
            generation = body.get("generation")
            seq = body.get("request")
            window = body.get("window")
            with self.issuing:
                last = self.issued.get(window) if isinstance(window, str) else None
            if last is None:
                raise HTTPException(409, "原页面已关闭。")
            if type(generation) is not int or type(seq) is not int or generation < 0 or seq < 0:
                raise HTTPException(400, "无效会话")
            # A peer takeover must not reset the previous window's ordering.
            order = (generation, seq)
            seen, retry = last
            if order < seen or (order == seen and retry is None):
                raise HTTPException(409, "旧会话已失效")
            if "citation" in body:
                # A link carries a position, never a right to take over another page or switch cases.
                self.same_case(body)
                scope = body.get("scope")
                if (window != self.active["window"] or generation != self.active["generation"]
                        or not body.get("page_binding") or body["page_binding"] != self.active.get("page_binding")
                        or scope not in SCOPES or body.get("background")):
                    raise HTTPException(409, STALE_CITATION)
                workspace = self.workspaces[scope]
                edition = self.current(self.active["session"], workspace)
                doc, _ = _resolve_citation(body["citation"], self.active["case"], scope, edition,
                                           _ask_documents(workspace, edition["head"]))
                # 冻结的坐标可以校验引文，不能证明原件仍在。先核对，再交出当前页面。
                if materials.lost(workspace / edition["head"], [doc]):
                    raise HTTPException(409, STALE_CITATION)
            case = self.lookup(body.get("case"))
            valid = case is not None
            requested = body.get("scope", "case") if valid else "case"
            if not isinstance(requested, str) or requested not in SCOPES:
                raise HTTPException(400, "请选择可访问的知识库。")
            # A busy refusal retires earlier requests without granting the
            # window a session. Only that refused target can retry this order.
            target = (case, requested, body.get("background") is True, body.get("citation"))
            if order == seen and target != retry:
                raise HTTPException(409, OTHER_WINDOW_BUSY if busy else "旧会话已失效")
            self.note_order(window, order, target)
            if window != self.active["window"]:
                # Another page (a reload or another window). A background bind never takes over a library that
                # a page has bound, unless that page has said it is gone (`leave`). A running task is never taken
                # from a page that still follows it; once that page has gone quiet, a page for the same library
                # can take over the task.
                if body.get("background") is True and self.active["session"]:
                    if not self.active["left"]:
                        self.note_order(window, order, None)
                        return {"allowed": False, "busy": True}
                    if (self.active.get("page_binding") and case and case == self.active["case"]
                            and requested == self.active["scope"] and self.valid()):
                        # The same library after a reload: the new page carries the binding on, and with it
                        # the background lookups that are using it.
                        self.note_order(window, order, None)
                        self.active.update(window=window, generation=generation, request=seq, draft_stamp=-1,
                                           left=False)
                        return {"allowed": True, "page_binding": self.active["page_binding"]}
                if busy:
                    quiet = time.monotonic() - self.active["seen"] > PAGE_SILENT_SECONDS
                    same = valid and self.active["case"] == case and requested == self.active["scope"]
                    if not (quiet and same):
                        raise HTTPException(409, OTHER_WINDOW_BUSY)
            elif (valid and generation == self.active["generation"] and case == self.active["case"]
                    and requested != self.active["scope"] and busy):
                raise HTTPException(409, "当前任务尚未结束，请稍后再切换知识库。")
            self.note_order(window, order, None)
            self.invalidate()
            self.active.update(window=window, generation=generation, request=seq, draft_stamp=-1, scope=requested,
                               left=False)
            if not valid:
                self.root = None
                self.record("other_case_denied")
                return {"allowed": False}
            self.switch_case(case, self.open_case(case))
            self.root = self.workspaces[requested]
            # The session also protects clients without a separate page field, including
            # multipart previews. Do not grant access to a page that failed to open.
            session = self.active["session"] = secrets.token_hex(20)
            page_binding = secrets.token_hex(16)
            if body.get("background") is True:
                self.active["page_binding"] = page_binding
                return {"allowed": True, "page_binding": page_binding}
            try:
                version = self.current(session)
                result = self.manifest(version)
                if "citation" in body:
                    doc, point = _resolve_citation(body["citation"], case, requested, version, result["view"]["documents"])
                    result["source"] = doc["id"]
                    if point:
                        block, start, end = point
                        result.update(sourceBlock=block, sourceTerm=doc["locations"][block]["text"][start:end])
                if self.current(session) != version or self._originals_changed(version):
                    raise _expired()
            except Exception:
                if self.active["session"] == session:
                    self.invalidate()
                raise
            self.active.update(page_binding=page_binding, seen=time.monotonic())
            if self.task.get("case") == case and self.task["scope"] == requested:
                self.task["session"] = session
            self.record("bound", generation=generation, seq=version["sequence"], scope=requested)
            return {"allowed": True, "session": session, "page_binding": page_binding,
                    "case_name": "本案知识库" if requested == "case" else "通用资料 · 独立存储",
                    **result,
                    "interrupted": self.recovered.pop(case["id"] if requested == "case" else requested, None)}

    # -- tasks

    def _display_files(self, version):
        shown = self.active.get("displayed")
        if not shown or shown[0] != version["sequence"]:
            return {}
        _, folder, registry, watched = shown
        if (not version["head"] or self.root / version["head"] != folder
                or registry != _stamp(folder / "view.json")):
            self.invalidate()
            raise _expired()
        return watched

    def _originals_changed(self, version):
        return any(_stamp(p) != old for p, old in self._display_files(version).items())

    def status(self, body):
        with self.lock:
            version = self.session(body)
            task = self.task
            if task.get("home_id"):
                # The regular Agent owns this conversation.
                result = {"busy": task["busy"], "action": "consult", "event": "consulting"}
            elif task.get("case") and task["session"] != body["session"]:
                # Another case can see availability, never job details or the cancel handle.
                result = {"busy": task["busy"], "event": None}
            else:
                result = {k: v for k, v in task.items() if k not in ("case", "answer", "session", "process", "started")}
                if task["busy"]:
                    result["seconds"] = int(time.monotonic() - task["started"])
            library_key = self.active["case"]["id"] if self.active["scope"] == "case" else self.active["scope"]
            ended = self.ended.get(library_key)
            if ended and body.get("shown") == ended["id"]:
                self.ended.pop(library_key)
            elif ended:
                result["ended"] = ended
            # The page waits for the embedding model's download and opens adding as soon as it is in.
            result["embedding"] = bool(self.models.embedding_model_id)
            # 焦点恢复与每秒轮询共用此入口。文件身份有变时重新核验并遮住旧内容。
            same = version["sequence"] == body.get("seq")
            if not same or self._originals_changed(version):
                shown = self.active.get("displayed")
                result["manifest"] = self.manifest(version)
                if self.session(body) != version or self._originals_changed(version):
                    raise _expired()
                if same:
                    # 旧轮询的回包可能被丢弃。同一序号无法确认页面已换，仍按原显示检查。
                    self.active["displayed"] = shown
            if self.journal_failed:
                result["diagnostics_unavailable"] = True
            return result

    def cancel(self, body):
        with self.lock:
            self.revision(body)
            task = self.task
            if (not task["busy"] or task.get("home_id")
                    or task.get("run") != body.get("run") or task.get("session") != body["session"]):
                raise HTTPException(409, "任务已经完成或已更换。")
            self.invalidate("cancelled")
            return {"cancelled": True}

    def payload(self, workspace, version, action, model, scope, args, harness=None):
        try:
            keys = engine_files.read(workspace / "private.json")
        except (OSError, ValueError):
            raise HTTPException(409, "无法读取当前资料版本，请检查本机目录后重新打开。") from None
        choices = self.models.chat_models()
        payload = {"engine": str(self.engine), "root": str(workspace), "base": version, "action": action,
                   "model": model, "scope": scope,
                   # A note only names the library's model when it creates the library.
                   "chat_model": choices[model] if model else next(iter(choices.values()), None),
                   "embedding_model": self.models.embedding_model_id,
                   "relay": {"port": keys["port"], "key": keys["key"]},
                   "params": getattr(self.models, "params", None), **args}
        if action in ("upload", "compile", "ask"):
            index_only = action == "upload" and args.get("index_only") is True
            payload["upstream"] = (self.models.upstream_spec("batch", embedding_only=True) if index_only else
                                   self.models.upstream_spec("foreground" if action == "ask" else "batch"))
        if action == "ask":
            payload["harness"] = {k: str(v) for k, v in harness.items()}
            payload["scratch"] = str(paths.knowledge_root() / "scratch")
        else:
            payload["operation"] = secrets.token_hex(16)
        return payload

    def begin(self, session, seq, action, model, *, scope=None, harness=None, desk=None, **args):
        with self.lock:
            if not scope:
                scope = self.active["scope"]
            workspace = self._library(desk, scope) if desk else self.workspaces[scope]
            version = self._version(desk, scope) if desk else self.current(session, workspace)
            if ("home_id" in args
                    and args.pop("home_binding") != self._home_binding(desk, args["home_id"], scope, version)):
                raise HTTPException(409, STALE_QUESTION)
            if version["sequence"] != seq or self.task["busy"]:
                raise HTTPException(409, "资料正在更新或版本已变，请重新查看。")
            # The engine indexes every chunk with the embedding model (keyword indexing too): without the local
            # embedding model nothing can be added, and the engine's own error would mean nothing to the user.
            if action in ("upload", "compile", "note") and not self.models.embedding_model_id:
                raise HTTPException(409, NO_EMBEDDING)
            extracting = action == "compile" or action == "upload" and not args.get("index_only")
            if extracting and not self.models.batch_ready():
                raise HTTPException(409, "Wiki 提炼暂未开放，可先建立索引并在主页查证。")
            # Indexing alone needs the engine and the embedding model (checked above), not Qwen.
            index_only = action == "upload" and args.get("index_only") is True
            if action not in ("note", "review") and (
                    (self.models.engine_reason() if index_only else self.models.available())
                    or model not in self.models.chat_models()):
                raise HTTPException(400, "该模型未就绪。")
            if action == "ask" and not harness:
                # The review's Harness tree is being prepared or a review holds it; never waited for here.
                raise HTTPException(409, "查证环境正在准备，请稍后再试。")
            if action in ("upload", "review", "compile") and organize.draft(self.root, version):
                raise HTTPException(409, "请先保存或放弃未完成的笔记。")
            if action == "ask":
                documents = _ask_documents(workspace, version["head"])
                if not documents:
                    raise HTTPException(409, "还没有可查询的资料。")
                # A returned document id alone cannot attest to the original seen by the worker.
                sources = _seal(self.home_key, documents)
            payload = self.payload(workspace, version, action, model, scope, args, harness)
            # A new record each time: an answer that was not collected yet stays with its question.
            task = self.task = {}
            task.update(session=session, scope=scope, run=secrets.token_hex(8), started=time.monotonic(),
                        index_only=args.get("index_only", False), total=len(args.get("inputs", [])), finished=0,
                        busy=True, event="writing" if action == "note" else "loading", action=action, model=model,
                        seq=seq)
            if action != "ask":
                task["case"] = self.active["case"]
            if "home_id" in args:
                task["home_id"] = args["home_id"]
                task["home_sources"] = sources
                task["home_token"] = desk["token"]
                desk["asked"][args["home_id"]] = task
                while len(desk["asked"]) > 8:
                    desk["asked"].popitem(last=False)
                    # 已淘汰的题号不能重获旧凭据；保留中的答复仍用原凭据。
                    desk["token"] = secrets.token_hex(16)
                self.record("home_ask", seq=seq, model=model, scope=scope, chars=len(args["question"]),
                            context_rows=args["skipped"],
                            input_sha256=hashlib.sha256(args["question"].encode()).hexdigest())
            self.record("started", action=action, seq=seq, model=model, scope=scope)
            try:
                thread = threading.Thread(target=self.execute, args=(session, payload, task, desk), daemon=True)
                thread.start()
            except (RuntimeError, OSError):
                task.update(busy=False, event="failed")
                raise HTTPException(503, "本机未能启动处理任务，当前版本未变。") from None
            return {"started": True}

    def left_out(self, work, message):
        """The files a batch went on without: their names for the page, only their causes for the journal."""
        files = message.get("rejected") or []
        if files:
            work["rejected"] = [{"name": row["name"], "reason": row["code"]} for row in files]
            self.record("files_left_out", total=work["total"],
                        files=[{key: row[key] for key in ("code", "kind", "answer")} for row in files])

    def keep_ending(self, work):
        if work["action"] not in ("upload", "compile"):
            return
        key = work["case"]["id"] if work["scope"] == "case" else work["scope"]
        self.ended.pop(key, None)
        if work["event"] == "failed" or work.get("rejected"):
            self.ended[key] = {"id": work["run"], **{k: work.get(k) for k in ("event", "total", "rejected", "reason")}}

    def execute(self, session, payload, work, desk=None):
        started = time.monotonic()
        result = None
        try:
            with spawn_worker(payload) as proc:
                with self.lock:
                    if work is not self.task:
                        terminate(proc)
                        return
                    work["process"] = proc
                for raw in proc.stdout:
                    message = json.loads(raw)
                    event = message["event"]
                    if event in ("answer", "candidate_done"):
                        result = message
                        continue
                    with self.lock:
                        work["event"] = "finalizing" if "wiki:finalize" in (message.get("wiki_tasks") or {}) else event
                        if event == "uploaded":
                            work.update(part=message.get("part"), parts=message.get("parts"))
                        work["waiting"] = message.get("waiting") is True
                        if event in ("chunks", "skipped"):
                            work["finished"] += 1
                            work.update(part=None, parts=None)
                        if "calls" in message:
                            work["calls"] = message["calls"].get("wiki")
                        if event == "failed":
                            work["reason"] = message.get("code")
                            self.left_out(work, message)
                            # Exception messages and engine output may quote paths or originals.
                            self.record("worker_error", kind=message.get("reason"), stage=message.get("stage"),
                                        reason_code=message.get("code"), answer=message.get("answer"),
                                        requests=message.get("requests"),
                                        harness=message.get("harness"))
                if proc.wait() or not result:
                    raise RuntimeError("Child failed")
            with self.lock:
                if work is not self.task:
                    raise RuntimeError("Stale task")
                if result["event"] == "candidate_done":
                    case = work["case"]
                    root = paths.case_root(case["id"])
                    workspace = root if work["scope"] == "case" else paths.general_root()
                    valid = self.valid() if case == self.active["case"] else self.valid_case(case, root)
                    if (not valid or str(workspace) != payload["root"]
                            or library.state(paths.check_workspace(workspace)) != payload["base"]
                            or result["head"] != staging_files.paths(workspace, payload["operation"])[1].name):
                        raise RuntimeError("Changed workspace or unregistered candidate")
                    library.activate(workspace, payload["base"], result["head"])
                    work["event"] = "published"
                    work["mode"] = result.get("mode")
                    self.left_out(work, result)
                    if "change" in result:
                        work["change"] = result["change"]
                    self.record("published", action=payload["action"], scope=payload["scope"],
                                counts=result["counts"], model=payload["model"], seq=payload["base"]["sequence"] + 1,
                                elapsed=round(time.monotonic() - started, 1), requests=result.get("requests"))
                else:
                    workspace = self._library(desk, payload["scope"])
                    if str(workspace) != payload["root"] or self._version(desk, payload["scope"]) != payload["base"]:
                        raise RuntimeError("Stale answer")
                    work["answer"] = {"text": result["text"], "ids": result["ids"], "positions": result["positions"],
                                      "excerpts": result.get("excerpts"),
                                      "blocked": result["trace"]["source_guard"], "model": payload["model"],
                                      "head": payload["base"]["head"]}
                    work["event"] = "answered"
                    self.record("answered", sources=len(result["ids"]), trace=result["trace"])
        except Exception as error:
            with self.lock:
                if work is self.task:
                    work["event"] = "failed"
                    self.record("failed", error=type(error).__name__)
        finally:
            with self.lock:
                if payload.get("operation"):
                    # The Popen context has waited for the child, including after cancellation.
                    cleanup = staging_files.reconcile(Path(payload["root"]), payload["operation"])
                    if any(cleanup.values()):
                        work["cleanup"] = cleanup
                work.pop("process", None)
                work["busy"] = False
                if work is self.task:  # not of a case that was deleted meanwhile
                    self.keep_ending(work)
                self.release()
                work["elapsed"] = round(time.monotonic() - started, 1)

    # -- reading and organizing

    def source(self, body):
        with self.lock:
            version = self.revision(body)
            root = self.root
            scope = self.active["scope"]
            self._display_files(version)
            if not version["head"] or not body.get("page_binding"):
                raise HTTPException(409, "来源已变化。")
            docs = _ask_documents(root, version["head"])
            point = None
            if "citation" in body:
                item, point = _resolve_citation(body["citation"], self.active["case"], scope, version, docs)
                if item["id"] != body.get("id"):
                    raise HTTPException(409, STALE_CITATION)
            else:
                item = next((doc for doc in docs if doc["id"] == body.get("id")), None)
            if not item:
                raise HTTPException(404, "本版本没有这份原文。")
            try:
                folder = root / version["head"]
                page = body.get("page")
                if page is not None:
                    original = materials.read_original(folder, item)
                    suffix = Path(item["name"]).suffix.lower()
                    if type(page) is not int:
                        raise ValueError("Invalid page")
                    if suffix in materials.IMAGES and page == 1:
                        image = base64.b64encode(materials.bitmap(original)).decode("ascii")
                    elif suffix == ".pdf":
                        image = materials.preview_pdf(original, page)
                    else:
                        raise ValueError("Invalid page")
                    self.record("source_image" if suffix != ".pdf" else "pdf_open", page=page, source=item["sha256"])
                    result = {"image": image}
                else:
                    where = materials.reread(folder, item, with_cells=True)
                    self.record("readback", bytes=item["bytes"], source=item["sha256"])
                    result = {"blocks": where}
                    if point:
                        result["position"] = point
            except (OSError, ValueError, TypeError, KeyError, IndexError):
                raise HTTPException(409, SOURCE_UNAVAILABLE) from None
            if _ask_documents(root, version["head"]) != docs or materials.lost(folder, [item]):
                raise HTTPException(409, SOURCE_UNAVAILABLE)
            if (self.current(body["session"]) != version or self.root != root
                    or body["page_binding"] != self.active["page_binding"]):
                raise _expired()
            return result

    def reading(self, body):
        with self.lock:
            if not self.active["window"] or body.get("window") != self.active["window"]:
                raise _expired()
            self.same_case(body)
            if (not body.get("page_binding") or body["page_binding"] != self.active.get("page_binding")
                    or not self.valid()):
                raise _expired()
            try:
                return organize.reading(self.workspaces["general"], self.nine(), body.get("patch"))
            except ValueError as error:
                raise HTTPException(400, str(error))
            except OSError:
                raise HTTPException(409, "知识库设置未能写入，请重试。")

    def organize(self, body):
        with self.lock:
            _, view = self.checked(body)
            try:
                desk = organize.update(self.root, view["pages"], body)
            except ValueError as error:
                raise HTTPException(400, str(error))
            except OSError:
                raise HTTPException(409, "整理信息未能写入，请检查知识库目录和磁盘空间。")
            if body["action"] != "recent":
                self.record("organized", action=body["action"], seq=body["seq"])
            return desk

    def save_draft(self, body):
        with self.lock:
            version, view = self.checked_page(body, draft=True)
            stamp = body.get("stamp")
            task = self.task
            if (type(stamp) is not int or stamp <= self.active["draft_stamp"]
                    or type(body.get("request")) is not int or body["request"] != self.active["request"]
                    or "draft" not in body
                    or task["busy"] and task["action"] != "ask"):
                raise HTTPException(409, "草稿版本已更新。")
            try:
                # Recovery compares the exact draft that was shown, under the same
                # lock as the write. Ordinary editor writes are ordered by stamp.
                if "draft_revision" in body:
                    current = self.draft_revision(version, organize.draft(self.root, version))
                    if body["draft_revision"] != current:
                        raise HTTPException(409, "草稿已改变，请重新打开知识库核对。")
                saved = organize.save_draft(self.root, version, view, body["draft"])
            except ValueError as error:
                raise HTTPException(400, str(error))
            except (KeyError, TypeError, RuntimeError, subprocess.SubprocessError):
                raise HTTPException(409, "无法核对当前页面，草稿未保存。") from None
            except OSError:
                raise HTTPException(409, "草稿写入失败，请检查可用空间和目录。")
            self.active["draft_stamp"] = stamp
            self.draft_changes[self.root] += 1
            return {"saved": True, "draft_revision": self.draft_revision(version, saved)}

    def note(self, body):
        with self.lock:
            version, _ = self.checked_page(body)
            draft = organize.draft(self.root, version)
            if draft and (body.get("restore") is not None or draft.get("id") != body.get("id")
                          or draft.get("wiki") and any(body.get(k) != v for k, v in draft.items())):
                raise HTTPException(409, "请先处理当前草稿，再保存或恢复其他内容。")
            try:
                note = notes.prepare(self.root, version, body)
            except ValueError as error:
                raise HTTPException(400, str(error))
            except (KeyError, OSError, TypeError, RuntimeError, subprocess.SubprocessError):
                raise HTTPException(409, "页面或原件核验未通过。") from None
            return self.begin(body["session"], version["sequence"], "note", None, note=note)

    def versions(self, body):
        with self.lock:
            version, view = self.checked_page(body)
            if not any(p["id"] == body.get("id") and p.get("status") == "published" for p in view["pages"]):
                raise HTTPException(404, "当前版本中没有此页。")
            try:
                records = notes.versions(self.root, version, body["id"])
            except (KeyError, OSError, ValueError, TypeError, RuntimeError, subprocess.SubprocessError):
                raise HTTPException(409, "往期原文核验失败，未能显示历史。")
            self.record("viewed_history", revisions=len(records), seq=version["sequence"])
            return {"versions": records}

    def export(self, body):
        with self.lock:
            version, view = self.checked(body)
            root, scope = self.root, self.active["scope"]
            if not version["head"] or self.task["busy"]:
                raise HTTPException(409, "请等待当前版本完成。")
            try:
                projected = review.project(view, root / version["head"], workspace=True)
                desk = organize.visible(organize.load(root), projected["pages"])
                count = len(projected["pages"])
                if body.get("reader") is True:
                    previews = body.get("previews") is True
                    target = offline.export(root, version, projected, desk["tags"], previews=previews)
                    self.record("exported_reader", seq=version["sequence"], scope=scope, files=count)
                    self.last_export.update(target=target.parent, seq=version["sequence"], scope=scope)
                    return {"reader": True, "previews": previews, "folder": target.relative_to(root).as_posix(),
                            "count": count, "files": len(projected["documents"])}
                target = vault.export(root, version["sequence"], projected, desk)
                self.last_export.update(target=target, seq=version["sequence"], scope=scope)
                links = json.loads((target / "manifest.json").read_text("utf8"))
            except offline.SnapshotTooLarge:
                raise HTTPException(409, "快照超过离线阅读容量，请取消图片预览或改用 Markdown 导出。")
            except (ValueError, OSError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError):
                raise HTTPException(409, "导出核验未通过，请检查文件引用。")
            self.record("exported", seq=version["sequence"], files=count, types=len(links["types"]),
                        resolved=links["resolved"], unlinked=links["unlinked"])
            return {"folder": target.relative_to(root).as_posix(), "count": count,
                    "links": links["resolved"], "unlinked": links["unlinked"], "types": len(links["types"])}

    def show_export(self, body):
        with self.lock:
            version, _ = self.checked(body)
            target = self.last_export.get("target")
            folder = self.root / "exports"
            if (not target or self.last_export.get("scope") != self.active["scope"]
                    or self.last_export.get("seq") != version["sequence"]
                    or target.resolve() != target or not target.is_dir() or not target.is_relative_to(folder)):
                raise HTTPException(409, "导出目录不可用，请检查文件是否移动。")
            # No file path or command is accepted from the renderer.
            # TODO(host): reveal through Electron Main on every platform.
            try:
                if not hasattr(os, "startfile"):
                    raise OSError("No shell on this platform")
                os.startfile(target, "explore")
            except OSError:
                raise HTTPException(409, "请在知识库目录中手动打开导出文件夹。")
            return {"ok": True}

    def review(self, body):
        with self.lock:
            version, view = self.checked(body)
            if type(body.get("resolved")) is not bool or not any(p["id"] == body.get("id") for p in view["pages"]):
                raise HTTPException(409, "请重新打开要核对的页面。")
            return self.begin(body["session"], version["sequence"], "review", None,
                              page_id=body["id"], resolved=body["resolved"])

    # -- adding documents

    def plan(self, case, session, seq, documents):
        with self.lock:
            before, view = self.checked({"case": case, "session": session, "seq": seq})
            root = self.root
            if self.task["busy"] or organize.draft(root, before):
                raise HTTPException(409, "请完成当前任务或保存草稿。")
            if not self.scan_lock.acquire(blocking=False):
                raise HTTPException(409, "上一批文件还在检查，请稍后重试。")
            entry = self.active["request"]
            self.staging.clear()
        try:
            gone = materials.lost(root / before["head"], view["documents"]) if before["head"] else set()
            known = [{**d, "unavailable": True} if d["id"] in gone else d for d in view["documents"]]
            result = intake.inspect(root, before, known, documents)
            with self.lock:
                if self.root != root or self.current(session) != before or self.active["request"] != entry:
                    raise HTTPException(409, "知识库已切换，请重新选择文档。")
                self.staging.update(result, session=session, request=entry)
                return {"ticket": result["ticket"], "items": result["items"]}
        except ValueError as error:
            raise HTTPException(400, str(error))
        except (OSError, subprocess.SubprocessError):
            raise HTTPException(409, "未能完成文件检查，请尝试分批添加。")
        finally:
            self.scan_lock.release()

    def supply(self, case, session, seq, ident, document):
        """Take the missing or damaged original of one document again. Only the very same file is accepted."""
        with self.lock:
            version, view = self.checked({"case": case, "session": session, "seq": seq})
            if self.task["busy"]:
                raise HTTPException(409, "请等待当前任务完成。")
            doc = next((d for d in view["documents"] if d["id"] == ident), None)
            if not doc:
                raise HTTPException(404, "本版本没有这份原文。")
            data = document.file.read(doc["bytes"] + 1)
            if hashlib.sha256(data).hexdigest() != doc["sha256"]:
                raise HTTPException(400, f"这份文件与导入《{doc['name']}》时的原件不一致，未作改动。请选择当初导入的同一份文件。")
            try:
                library.supply(self.root, version, doc["sha256"], data)
            except (OSError, ValueError):
                raise HTTPException(409, "原件未能写回，请检查可用空间和目录。") from None
            self.record("source_supplied", source=doc["sha256"], seq=version["sequence"])
            return {"manifest": self.manifest(version)}

    def discard_plan(self, body):
        with self.lock:
            self.session(body)
            if self.staging and self.staging["ticket"] == body.get("ticket"):
                self.staging.clear()
            return {"ok": True}

    def upload(self, body):
        with self.lock:
            before, _ = self.checked(body)
            if self.staging.get("request") != self.active["request"]:
                raise HTTPException(409, "本次预览已失效，请重新选择文件。")
            try:
                inputs = intake.confirm(self.staging, body, before)
                library.require_capacity(self.root, before["head"], sum(len(x["data"]) for x in inputs))
            except ValueError as error:
                if str(error).startswith("Insufficient space"):
                    raise HTTPException(409, "磁盘不足以保留原版本和本次导入，请先腾出空间。")
                raise HTTPException(409, str(error))
            if type(body.get("index_only")) is not bool:
                raise HTTPException(400, "请选择是否自动提炼。")
            result = self.begin(body["session"], before["sequence"], "upload", body.get("model"), inputs=inputs,
                                index_only=body["index_only"])
            self.staging.clear()
            return result

    def compile(self, body):
        with self.lock:
            version, view = self.checked(body)
            doc = next((doc for doc in view["documents"] if doc["id"] == body.get("id")), None)
            if not doc or not doc.get("index_only"):
                raise HTTPException(409, "这份文档已提炼或不属于当前版本。")
            return self.begin(body["session"], version["sequence"], "compile", body.get("model"), document=doc["id"])

    # -- the regular Agent's questions, through Electron Main

    def home(self, body):
        # A refusal is answered as text: the Agent panel shows it in place of a generic failure, and the local
        # task journal keeps which step refused (op, status and the user-facing reason, never the question).
        op = body.get("op")
        if op not in ("start", "status", "cancel", "catalog"):
            op = "invalid"
        try:
            return self._home(body)
        except HTTPException as refused:
            self.record("home_refused", op=op, status=refused.status_code, reason=refused.detail)
            return {"text": refused.detail}
        except Exception as error:
            # The type and errno only: a message can carry a path with the user's name.
            self.record("home_failed", op=op, error=type(error).__name__,
                        errno=getattr(error, "errno", None))
            raise

    def _home_binding(self, desk, key, scope, version):
        token = desk["asked"].get(key, {}).get("home_token", desk["token"])
        return _seal(self.home_key, key, desk["case"], token, scope,
                     version["head"], version["sequence"])

    def _confirm_answer(self, desk, key, scope, version, task):
        workspace = self._library(desk, scope)
        documents = _ask_documents(workspace, version["head"])
        ids = set(task["answer"]["ids"])
        if (_seal(self.home_key, documents) != task["home_sources"]
                or materials.lost(workspace / version["head"], (d for d in documents if d["id"] in ids))):
            raise HTTPException(409, SOURCE_UNAVAILABLE)
        if self._version(desk, scope) != version or desk["asked"].get(key) is not task:
            raise HTTPException(409, STALE_QUESTION)

    def _home(self, body):
        with self.lock:
            if self.closed:
                raise _expired()
            op = body.get("op")
            case = self.lookup(body.get("case"))
            if case is None or body.get("case_key") != case["id"] + "-" + case["created_at"]:
                return {"enabled": False, "text": "案件已变更，请重新打开本案后再查证。"}
            key = body.get("id")
            if not isinstance(key, str) or not re.fullmatch("[a-f0-9-]{36}", key):
                raise HTTPException(400, "请求无效。")
            scope = body.get("scope")
            if not isinstance(scope, str) or scope not in SCOPES:
                raise HTTPException(400, "知识库范围无效。")
            desk = self._desk(case, op == "catalog")
            if desk is None:
                return {"enabled": False, "text": "本案资料正在处理，请在当前任务完成后再查询。"}
            workspace = self._library(desk, scope)
            version = self._version(desk, scope)
            binding = self._home_binding(desk, key, scope, version)
            if op == "catalog":
                # 主页收到答复后还会用原题号核对一次目录，期间原件可能已被替换。
                task = desk["asked"].get(key)
                if task and task.get("delivered") == binding:
                    self._confirm_answer(desk, key, scope, version, task)
                return {"enabled": True, "case_key": body["case_key"], "nine": self.nine(),
                        "binding": binding}
            waiting = desk["waiting"].pop(key, None)
            if body.get("binding") != binding:
                raise HTTPException(409, STALE_QUESTION)
            if waiting and op == "cancel":
                return {"busy": False}
            if waiting and op == "status":
                body, op = waiting, "start"
            elif op == "start" and self.harness_check and not self.harness_check["thread"].is_alive():
                # Its question was withdrawn; what it found then may no longer hold.
                self.harness_check = None
            if op == "start":
                q = body.get("question")
                if not isinstance(q, str) or not 1 <= len(q.strip()) <= 600:
                    raise HTTPException(400, "请输入要查证的问题。")
                if self.task["busy"]:
                    elsewhere = self.task.get("home_id") and self.task["home_id"] not in desk["asked"]
                    return {"text": "另一个案件正在查证，请稍后再问。" if elsewhere
                            else "本案资料正在处理，请在当前任务完成后再查询。"}
                if not _ask_documents(workspace, version["head"]):
                    name = "通用知识库" if scope == "general" else "本案知识库"
                    return {"text": name + "还没有原文。请先在左侧知识库中添加文档。"}
                skipped = body.get("skipped")
                if type(skipped) is not int or not 0 <= skipped <= 10000:
                    raise HTTPException(400, "无效会话。")
                harness = self.prepared_harness(0 if waiting else 0.5)
                if harness is False:
                    desk["waiting"][key] = body
                    return {"busy": True}
                self.begin("", version["sequence"], "ask", body.get("model"), scope=scope, harness=harness,
                           desk=desk, question=q.strip(), home_id=key, home_binding=binding, skipped=skipped)
                return {"busy": True}
            task = desk["asked"].get(key)
            if (task is None or task.get("scope") != scope
                    or task.get("seq") != version["sequence"]
                    or (task.get("answer") and task["answer"].get("head") != version["head"])):
                raise HTTPException(409, STALE_QUESTION)
            if op == "cancel":
                if task["busy"]:
                    self.stop_task("cancelled")
                return {"busy": False}
            if op != "status":
                raise HTTPException(400, "无效操作。")
            if task["busy"]:
                return {"busy": True}
            answer = task.get("answer")
            if not answer:
                return {"text": ASK_FAILED.get(task.get("reason"), "本次查询未能完成，没有可核对的答复。")}
            try:
                documents = _ask_documents(workspace, version["head"])
                sources = _seal(self.home_key, documents)
                if not set(answer["ids"]).issubset(doc["id"] for doc in documents):
                    raise ValueError("Missing answer source")
                for doc in documents:
                    if doc["id"] in answer["ids"]:
                        doc["locations"] = materials.reread(workspace / version["head"], doc)
                if sources != task.get("home_sources"):
                    raise ValueError("Changed source registration")
                references, cited = evidence.reference_links(documents, answer)
                listed = answer.get("excerpts") and evidence.excerpt_links(documents, answer["excerpts"])
                links = [*(cited or references), *(
                    [*listed["rows"], *(f for note in listed["notes"] for f in note["files"])] if listed else [])]
                if links:
                    if desk["asked"].get(key) is not task or self._version(desk, scope) != version:
                        raise HTTPException(409, STALE_QUESTION)
                    marker = _citation_key(desk["root"], issue=True)
                    for ref in links:
                        ordinal = ref["ordinal"]
                        ref["locator"] = _locator(marker, case, scope, version, ordinal, documents[ordinal],
                                                  ref.get("position"))
            except (OSError, ValueError, KeyError, TypeError, IndexError):
                raise HTTPException(409, SOURCE_UNAVAILABLE) from None
            self._confirm_answer(desk, key, scope, version, task)
            if self._home_binding(desk, key, scope, version) != binding:
                raise HTTPException(409, STALE_QUESTION)
            task["delivered"] = binding
            self.record("home_return", seq=version["sequence"], model=answer["model"], sources=len(references),
                        scope=scope, cited=[d["ordinal"] for d in cited], guarded=answer["blocked"],
                        positioned=len(answer["positions"]))
            return {"text": answer["text"], "binding": binding, "caption": "引用原文" if cited else "已查阅的原文",
                    "scope": scope, "revision": version["sequence"], "references": cited or references,
                    **({"excerpts": listed} if listed else {})}

    # -- versions

    def usage(self, body):
        with self.lock:
            version, _ = self.checked(body)
            try:
                return library.usage(self.root, version)
            except (ValueError, OSError):
                raise HTTPException(409, "暂时无法统计磁盘占用，请稍后重试。") from None

    def engine_installed(self):
        return (self.engine / engine_files.EXECUTABLE).is_file()

    def need_engine(self):
        """History changes are checked by starting the engine on the older edition."""
        if reason := self.models.engine_reason():
            raise HTTPException(503, "知识库引擎正在核验，请稍后重试。" if reason == "engine_checking"
                                else "知识库引擎不可用，请重新安装 FundsTrace。当前版本保持不变。")

    def branch(self, body):
        with self.lock:
            before, _ = self.checked(body)
            self.need_engine()
            root = self.root
            if self.task["busy"] or organize.draft(root, before):
                raise HTTPException(409, "请先完成当前任务并处理笔记草稿。")
            try:
                library.select_branch(root, before, body.get("number"), engine=self.engine)
            except (OSError, ValueError, RuntimeError):
                raise HTTPException(409, "无法核验所选历史，已保留当前版本。")
            self.task = {}
            self.task.update(event="restored", busy=False)
            self.record("selected_history", seq=before["sequence"] + 1)
            return self.manifest(library.state(root))

    def rollback(self, body):
        with self.lock:
            before = self.revision(body)
            self.need_engine()
            root = self.root
            if not before["head"] or self.task["busy"]:
                raise HTTPException(409, "任务尚未结束或版本已更新。")
            if organize.draft(root, before):
                raise HTTPException(409, "请先保存或放弃笔记草稿。")
            try:
                library.rollback(root, before, body.get("steps", 1), engine=self.engine)
            except (OSError, ValueError, RuntimeError):
                raise HTTPException(409, "未能核验旧版本，已保留当前版本。")
            self.task = {}
            self.task.update(event="rolled_back", busy=False)
            self.record("rolled_back", seq=before["sequence"] + 1)
            return self.manifest(library.state(root))

    def restore(self, body):
        with self.lock:
            before = self.revision(body)
            self.need_engine()
            root = self.root
            if not before.get("undone") or self.task["busy"]:
                raise HTTPException(409, "没有可用的已撤回版本。")
            if organize.draft(root, before):
                raise HTTPException(409, "请先保存或放弃笔记草稿。")
            try:
                library.restore(root, before, engine=self.engine)
            except (OSError, ValueError, RuntimeError):
                raise HTTPException(409, "恢复前核验失败。")
            self.task = {}
            self.task.update(event="restored", busy=False)
            self.record("restored", seq=before["sequence"] + 1)
            return self.manifest(library.state(root))

    def close(self):
        """Stop the running task and release the workspace locks."""
        with self.lock:
            self.closed = True
            self.desks.clear()
            self.invalidate("shutdown")
            for owner in [*self.owners.values(), *self.held.values()]:
                owner.close()
            self.owners.clear()
            self.held.clear()
