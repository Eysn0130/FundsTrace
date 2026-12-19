"""Source-only FastAPI extension. All routes remain inside FundsTrace's DesktopBoundary."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import threading
import time

from fastapi import HTTPException, UploadFile, File, Form, Response, Request
from fastapi.encoders import jsonable_encoder

from app import db
from app.services.model_runtime import _owned_job
import library
import staging as staging_files
import storage
from runtime import ROOT, NINE, check_target
import evidence
import materials
import intake
import vault
import review
import notes
import organize
import offline
import tolaria_desktop

PREFIX = "/__lab/knowledge"
SAMPLE_NAME = "合成演示 · 流水核对"
HERE = Path(__file__).resolve().parent


def attach(app):
    check_target()
    label = os.environ["FTKB_SAMPLE"]
    if not re.fullmatch(r"test[a-z0-9]+", label) or not _owned_job():
        raise RuntimeError("Isolated Windows host required")
    root = ROOT / label
    if not root.is_dir() or root.is_symlink() or root.resolve() != root:
        raise RuntimeError("Invalid trial root")
    app.state.knowledge_owner = library.own(root)
    # Each scope owns its own SQLite file, version pointer, originals, drafts, indexes and keys.
    # This is never inferred from a file name, a tag or an Agent's question.
    workspaces = {"case":root, "general":ROOT / (label+"general")}
    general = workspaces["general"]
    if not general.exists():
        library.seed(general)
    app.state.general_owner = library.own(general)
    recovered = {scope: staging_files.reconcile(folder) for scope, folder in workspaces.items()}
    rows = db.q("select id,created_at from cases where name=?", [SAMPLE_NAME])
    if len(rows) != 1:
        raise RuntimeError("Use exactly the seeded synthetic case")
    sample = rows[0]
    lock = threading.RLock()
    active = {"generation": -1, "session": "", "request": 0, "window": None, "scope":"case"}
    task = {"busy": False, "event": None}
    staging = {}
    last_export = {}
    scan_lock = threading.Lock()
    journal = root / "desktop-events.jsonl"

    journal_failed = False

    def record(event, **data):
        nonlocal journal_failed
        # A diagnostic stream is not a commit receipt. In particular a sharing
        # violation must not strand a task or turn a durable publication into an error.
        try:
            with journal.open("a", encoding="utf8") as out:
                out.write(json.dumps(dict(event=event, at=time.time(), **data)) + "\n")
        except OSError:
            journal_failed = True

    def invalidate(reason="superseded"):
        nonlocal task
        staging.clear()
        last_export.clear()
        old = task
        task = {"busy": False, "event": None}
        if reason != "cancelled":
            active["session"] = ""
        proc = old.get("process")
        if old["busy"]:
            record(reason, action=old["action"], seq=old["seq"])
            if proc and proc.poll() is None:
                # Worker owns a nested Windows Job. Only this request's descendants stop with it.
                proc.terminate()
                proc.wait(timeout=5)

    @app.get(PREFIX + "/rail.js", include_in_schema=False)
    def open_page():
        # Each real document load starts a new epoch. Requests from the old
        # renderer cannot bind after a refresh, even if they arrive out of order.
        with lock:
            invalidate()
            window = secrets.token_hex(16)
            active.update(window=window, generation=-1, request=0)
        source = (ROOT / "compiled/desk.js").read_text("utf8")
        if source.count("__FTKB_WINDOW__") != 1:
            raise RuntimeError("The knowledge entry needs exactly one window binding")
        return Response(source.replace("__FTKB_WINDOW__", window), media_type="text/javascript",
                        headers={"Cache-Control": "no-store"})

    def allowed():
        return bool(db.q("select 1 as ok from cases where id=? and name=? and created_at=?",
                         [sample["id"], SAMPLE_NAME, sample["created_at"]]))

    def current(session, workspace=None):
        if not active["session"] or session != active["session"] or not allowed():
            raise HTTPException(409, "当前案件或会话已经改变。")
        try:
            return library.state(workspace or root)
        except (OSError, ValueError):
            raise HTTPException(409, "无法读取当前资料版本，请检查本机目录后重新打开。") from None

    def manifest(version):
        view = library.snapshot(root, version["head"])
        if version["head"]:
            try:
                view = review.project(view, root / version["head"])
            except (OSError, ValueError):
                raise HTTPException(409, "原件校验未通过，已停止显示该版本。")
        view.pop("_decision_keys", None)
        history = []
        for head in version["lineage"]:
            item = library.snapshot(root, head)
            history.append({"names": [x["name"] for x in item["documents"]], "pages": len(item["pages"]),
                            "change": item.get("change"), "model": item.get("generation", {}).get("model"),
                            "mode":item.get("generation", {}).get("mode"),
                            "target":next((d["name"] for d in item["documents"]
                                           if d["id"] == item.get("generation", {}).get("target")), None),
                            "edges": len(review.link_view(item)["graph"]["edges"])})
        branches=[]
        for branch in reversed(version.get("branches", [])):
            chain = branch["lineage"]
            try:
                older = library.snapshot(root, chain[-1] if chain else None)
                branches.append({"number":branch["number"], "editions":len(chain), "pages":len(older["pages"]),
                                 "notes":len(older.get("note_ids", [])), "restorable":len(branch.get("undone",[])),
                                 "names":[doc["name"] for doc in older["documents"]],
                                 "title":(older.get("change") or {}).get("title")})
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                branches.append({"number":branch["number"], "unavailable":True})
        return {"seq": version["sequence"], "scope": active["scope"], "history": history, "view": view,
                "diagnostics_unavailable":journal_failed,
                "branches":branches,
                "desk": organize.visible(organize.load(root), view["pages"]),
                "reading": organize.reading(workspaces["case"], (ROOT / NINE["name"]).is_file()),
                "draft": organize.draft(root, version), "tolaria": tolaria_desktop.APP.is_file(),
                "restorable": len(version.get("undone", [])), "nine": (ROOT / NINE["name"]).is_file(), "redo": bool(version.get("undone"))}

    @app.post(PREFIX + "/bind")
    def bind(body: dict):
        nonlocal root
        with lock:
            generation = body.get("generation")
            seq = body.get("request")
            if not active["window"] or body.get("window") != active["window"]:
                raise HTTPException(409, "原页面已关闭。")
            if type(generation) is not int or type(seq) is not int or generation < 0:
                raise HTTPException(400, "无效会话")
            if (generation, seq) <= (active["generation"], active["request"]):
                raise HTTPException(409, "旧会话已失效")
            valid = body.get("case") == str(sample["id"]) and allowed()
            requested = body.get("scope", "case") if valid else "case"
            if not isinstance(requested, str) or requested not in workspaces:
                raise HTTPException(400, "请选择可访问的知识库。")
            if not valid or generation != active["generation"]:
                invalidate()
            elif requested != active["scope"]:
                if task["busy"]:
                    raise HTTPException(409, "当前任务尚未结束，请稍后再切换知识库。")
                invalidate()
            staging.clear()
            root = workspaces[requested]
            active.update(generation=generation, request=seq, draft_stamp=-1, scope=requested)
            if not valid:
                record("other_case_denied")
                return {"allowed": False}
            active["session"] = active["session"] or secrets.token_hex(20)
            if body.get("background") is True:
                return {"allowed": True}
            version = current(active["session"])
            record("bound", generation=generation, seq=version["sequence"], scope=requested)
            return {"allowed": True, "session": active["session"],
                    "case_name": SAMPLE_NAME if requested=="case" else "通用资料 · 独立存储", **manifest(version),
                    "interrupted": recovered.pop(requested, None)}

    @app.post(PREFIX + "/status")
    def status(body: dict):
        with lock:
            version = current(body.get("session"))
            result = {k: v for k, v in task.items() if k not in ("answer", "session", "process", "home_id")}
            if task["busy"]:
                result["seconds"] = int(time.monotonic() - task["started"])
            result.pop("started", None)
            if task.get("home_id"):
                # The regular Agent owns this conversation. The knowledge page only needs read/write availability.
                result = {"busy": task["busy"], "action": "consult", "event": "consulting"}
            if version["sequence"] != body.get("seq"):
                result["manifest"] = manifest(version)
            if journal_failed:
                result["diagnostics_unavailable"] = True
            return result

    @app.post(PREFIX + "/cancel")
    def cancel(body: dict):
        with lock:
            version = current(body.get("session"))
            if (body.get("seq") != version["sequence"] or not task["busy"] or task.get("home_id")
                    or task.get("run") != body.get("run")
                    or task.get("session") != body["session"]):
                raise HTTPException(409, "任务已经完成或已更换。")
            invalidate("cancelled")
            return {"cancelled": True}

    def begin(session, seq, action, model, *, scope=None, **args):
        with lock:
            if not scope:
                scope = active["scope"]
            workspace = workspaces[scope]
            version = current(session, workspace)
            if version["sequence"] != seq or task["busy"]:
                raise HTTPException(409, "资料正在更新或版本已变，请重新查看。")
            if action not in ("note","review") and (model not in ("4b", "9b") or model == "9b" and not (ROOT / NINE["name"]).exists()):
                raise HTTPException(400, "该模型未就绪。")
            if action in ("upload","review","compile") and organize.draft(root, version):
                raise HTTPException(409, "请先保存或放弃未完成的笔记。")
            if action == "ask" and not library.snapshot(workspace, version["head"])["documents"]:
                raise HTTPException(409, "还没有可查询的资料。")
            payload = {"base": version, "label": workspace.name, "action": action, "model": model, "scope":scope, **args}
            if action != "ask":
                payload["operation"] = secrets.token_hex(16)
            task.clear()
            task.update(session=session, scope=scope, run=secrets.token_hex(8), started=time.monotonic(), index_only=args.get("index_only",False),
                        total=len(args.get("inputs", [])), finished=0,
                        busy=True, event="writing" if action=="note" else "loading", action=action, model=model, seq=seq)
            if "home_id" in args:
                task["home_id"] = args["home_id"]
                record("home_ask", seq=seq, model=model, scope=scope, chars=len(args["question"]), context_rows=args["skipped"],
                       input_sha256=hashlib.sha256(args["question"].encode()).hexdigest())
            record("started", action=action, seq=seq, model=model,scope=scope)
            try:
                thread = threading.Thread(target=execute, args=(session, payload, task), daemon=True)
                thread.start()
            except (RuntimeError, OSError):
                task.update(busy=False, event="failed")
                raise HTTPException(503, "本机未能启动处理任务，当前版本未变。") from None
            return {"started": True}

    def execute(session, payload, work):
        started = time.monotonic()
        result = None
        try:
            info = subprocess.STARTUPINFO()
            info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            info.wShowWindow = subprocess.SW_HIDE
            with subprocess.Popen([sys.executable, "-u", str(HERE / "worker.py")], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, cwd=ROOT,
                                  creationflags=subprocess.CREATE_NEW_CONSOLE, startupinfo=info) as proc:
                with lock:
                    if work is not task:
                        proc.terminate()
                        return
                    work["process"] = proc
                proc.stdin.write(json.dumps(payload).encode())
                proc.stdin.close()
                for raw in proc.stdout:
                    message = json.loads(raw)
                    event = message["event"]
                    if event in ("answer", "candidate_done"):
                        result = message
                    else:
                        with lock:
                            work["event"] = "finalizing" if "wiki:finalize" in (message.get("wiki_tasks") or {}) else event
                            if event == "uploaded":
                                work.update(part=message.get("part"), parts=message.get("parts"))
                            if event == "chunks":
                                work["finished"] += 1
                                work.update(part=None, parts=None)
                            if "calls" in message:
                                work["calls"] = message["calls"].get("wiki")
                            if event == "failed":
                                work["reason"] = message.get("code")
                                record("worker_error", kind=message.get("reason"), stage=message.get("stage"),
                                       reason_code=message.get("code"), requests=message.get("requests"))
                if proc.wait() or not result:
                    raise RuntimeError("Child failed")
            with lock:
                workspace = workspaces[payload["scope"]]
                if work is not task or current(session, workspace) != payload["base"]:
                    raise RuntimeError("Stale publication")
                if result["event"] == "candidate_done":
                    if root != workspace or result["head"] != staging_files.paths(workspace, payload["operation"])[1].name:
                        raise RuntimeError("Changed workspace or unregistered candidate")
                    library.activate(workspace, payload["base"], result["head"])
                    task["event"] = "published"
                    task["mode"] = result.get("mode")
                    if "change" in result:
                        task["change"] = result["change"]
                    record("published", action=payload["action"], scope=payload["scope"], counts=result["counts"], model=payload["model"],
                           seq=payload["base"]["sequence"] + 1,
                           elapsed=round(time.monotonic() - started, 1))
                else:
                    task["answer"] = {"text": result["text"], "ids": result["ids"], "positions":result["positions"],
                                      "blocked": result["trace"]["source_guard"], "model": payload["model"]}
                    task["event"] = "answered"
                    record("answered", sources=len(result["ids"]), trace=result["trace"])
        except Exception as error:
            with lock:
                if work is task:
                    work["event"] = "failed"
                    record("failed", error=type(error).__name__)
        finally:
            with lock:
                if payload.get("operation"):
                    # Popen's context has waited for the child, including after cancellation.
                    cleanup = staging_files.reconcile(workspaces[payload["scope"]], payload["operation"])
                    if any(cleanup.values()):
                        work["cleanup"] = cleanup
                work.pop("process", None)
                work["busy"] = False
                work["elapsed"] = round(time.monotonic() - started, 1)

    @app.post(PREFIX + "/source")
    def source(body: dict):
        with lock:
            version = current(body.get("session"))
            if body.get("seq") != version["sequence"] or not version["head"]:
                raise HTTPException(409, "来源已变化。")
            docs = library.snapshot(root, version["head"])["documents"]
            item = next((doc for doc in docs if doc["id"] == body.get("id")), None)
            if not item:
                raise HTTPException(404, "本版本没有这份原文。")
            try:
                folder = root / version["head"]
                original = materials.read_original(folder, item)
                page = body.get("page")
                if page is not None:
                    suffix = Path(item["name"]).suffix.lower()
                    if type(page) is not int:
                        raise ValueError("Invalid page")
                    if suffix in materials.IMAGES and page == 1:
                        image = base64.b64encode(materials.bitmap(original)).decode("ascii")
                    elif suffix == ".pdf":
                        image = materials.preview_pdf(original, page)
                    else:
                        raise ValueError("Invalid page")
                    record("source_image" if suffix != ".pdf" else "pdf_open", page=page, source=item["sha256"])
                    return {"image": image}
                where = materials.reread(folder, item, with_cells=True)
                record("readback", bytes=len(original), source=item["sha256"])
                return {"blocks": where}
            except (OSError, ValueError):
                raise HTTPException(409, "未找到可核对的原件，或文件内容已改变。")

    def checked(body):
        version = current(body.get("session"))
        if version["sequence"] != body.get("seq"):
            raise HTTPException(409, "版本已更新，请重新打开本页。")
        return version, library.snapshot(root, version["head"])

    @app.post(PREFIX + "/reading")
    def preferences(body: dict):
        with lock:
            if not active["window"] or body.get("window") != active["window"]:
                raise HTTPException(409, "原窗口已关闭，请重新打开设置。")
            try:
                return organize.reading(workspaces["case"], (ROOT / NINE["name"]).is_file(), body.get("patch"))
            except ValueError as error:
                raise HTTPException(400, str(error))
            except OSError:
                raise HTTPException(409, "知识库设置未能写入，请重试。")

    @app.post(PREFIX + "/organize")
    def organize_page(body: dict):
        with lock:
            _, view = checked(body)
            try:
                desk = organize.update(root, view["pages"], body)
            except ValueError as error:
                raise HTTPException(400, str(error))
            except OSError:
                raise HTTPException(409, "整理信息未能写入，请检查知识库目录和磁盘空间。")
            if body["action"] != "recent":
                record("organized", action=body["action"], seq=body["seq"])
            return desk

    @app.post(PREFIX + "/draft")
    def save_draft(body: dict):
        with lock:
            version, view = checked(body)
            stamp = body.get("stamp")
            if (type(stamp) is not int or stamp <= active["draft_stamp"]
                    or body.get("request") != active["request"] or "draft" not in body
                    or task["busy"] and task["action"] != "ask"):
                raise HTTPException(409, "草稿版本已更新。")
            try:
                organize.save_draft(root, version, view, body["draft"])
            except ValueError as error:
                raise HTTPException(400, str(error))
            except OSError:
                raise HTTPException(409, "草稿写入失败，请检查可用空间和目录。")
            active["draft_stamp"] = stamp
            return {"saved": True}

    @app.post(PREFIX + "/note")
    def submit_note(body: dict):
        with lock:
            version, _ = checked(body)
            try:
                note = notes.prepare(root, version, body)
            except ValueError as error:
                raise HTTPException(400, str(error))
            return begin(body["session"], version["sequence"], "note", None, note=note)

    @app.post(PREFIX + "/versions")
    def note_history(body: dict):
        with lock:
            version, view = checked(body)
            if not any(p["id"] == body.get("id") for p in view["pages"]):
                raise HTTPException(404, "当前版本中没有此页。")
            try:
                records = notes.versions(root, version, body["id"])
            except (KeyError, OSError, ValueError):
                raise HTTPException(409, "往期原文核验失败，未能显示历史。")
            record("viewed_history", revisions=len(records), seq=version["sequence"])
            return {"versions": records}

    @app.post(PREFIX + "/export")
    def export(body: dict):
        with lock:
            version, view = checked(body)
            if not version["head"] or task["busy"]:
                raise HTTPException(409, "请等待当前版本完成。")
            try:
                projected = review.project(view, root / version["head"])
                desk = organize.visible(organize.load(root), projected["pages"])
                if body.get("reader") is True:
                    previews = body.get("previews") is True
                    target = offline.export(root, version, projected, desk["tags"], previews=previews)
                    record("exported_reader",seq=version["sequence"],scope=active["scope"],files=len(view["pages"]))
                    last_export.update(target=target.parent,seq=version["sequence"],scope=active["scope"])
                    return {"reader":True,"previews":previews,"folder":str(target.relative_to(ROOT)),"count":len(view["pages"]),
                            "files":len(projected["documents"])}
                target = vault.export(root, version["sequence"], projected, desk)
                last_export.update(target=target,seq=version["sequence"],scope=active["scope"])
            except offline.SnapshotTooLarge:
                raise HTTPException(409, "快照超过离线阅读容量，请取消图片预览或改用 Markdown 导出。")
            except (ValueError, OSError, KeyError):
                raise HTTPException(409, "导出核验未通过，请检查文件引用。")
            links = json.loads((target / "manifest.json").read_text("utf8"))
            opened = False
            if body.get("tolaria") is True:
                try:
                    opened = tolaria_desktop.open_snapshot(target) == len(view["pages"])
                except (ValueError, OSError, KeyError):
                    pass  # The verified export still exists and can be used independently.
            record("exported", seq=version["sequence"], files=len(view["pages"]), types=len(links["types"]), tolaria=opened,
                   resolved=links["resolved"], unlinked=links["unlinked"])
            return {"folder": str(target.relative_to(ROOT)), "count": len(view["pages"]), "tolaria": opened,
                    "links": links["resolved"], "unlinked": links["unlinked"],
                    "types": len(links["types"]), "open_failed": body.get("tolaria") is True and not opened}

    @app.post(PREFIX + "/show-export")
    def reveal_export(body:dict):
        with lock:
            version,_ = checked(body)
            target = last_export.get("target")
            folder = root / "exports"
            if (not target or last_export.get("scope")!=active["scope"] or last_export.get("seq")!=version["sequence"]
                    or target.resolve()!=target or not target.is_dir() or not target.is_relative_to(folder)):
                raise HTTPException(409, "导出目录不可用，请检查文件是否移动。")
            # No file path or command is accepted from the renderer.
            try:
                os.startfile(target,"explore")
            except OSError:
                raise HTTPException(409, "请在试用目录中手动打开导出文件夹。")
            return {"ok":True}

    @app.post(PREFIX + "/review")
    def review_page(body: dict):
        with lock:
            version, view = checked(body)
            if type(body.get("resolved")) is not bool or not any(p["id"] == body.get("id") for p in view["pages"]):
                raise HTTPException(409, "请重新打开要核对的页面。")
            return begin(body["session"], version["sequence"], "review", None,
                         page_id=body["id"], resolved=body["resolved"])

    @app.post(PREFIX + "/plan")
    def plan(session: str = Form(), seq: int = Form(), documents: list[UploadFile] = File()):
        with lock:
            before, view = checked({"session":session, "seq":seq})
            if task["busy"] or organize.draft(root, before):
                raise HTTPException(409, "请完成当前任务或保存草稿。")
            if not scan_lock.acquire(blocking=False):
                raise HTTPException(409, "上一批文件还在检查，请稍后重试。")
            entry = active["request"]
            staging.clear()
        try:
            result = intake.inspect(root, before, view["documents"], documents)
            with lock:
                if current(session) != before or active["request"] != entry:
                    raise HTTPException(409, "知识库已切换，请重新选择文档。")
                staging.update(result, session=session, request=entry)
                return {"ticket":result["ticket"], "items":result["items"]}
        except ValueError as error:
            raise HTTPException(400, str(error))
        except (OSError, subprocess.SubprocessError):
            raise HTTPException(409, "未能完成文件检查，请尝试分批添加。")
        finally:
            scan_lock.release()

    @app.post(PREFIX + "/discard-plan")
    def discard_plan(body:dict):
        with lock:
            current(body.get("session"))
            if staging and staging["ticket"] == body.get("ticket"):
                staging.clear()
            return {"ok":True}

    @app.post(PREFIX + "/upload")
    def upload(body: dict):
        with lock:
            before, _ = checked(body)
            if staging.get("request") != active["request"]:
                raise HTTPException(409, "本次预览已失效，请重新选择文件。")
            try:
                inputs = intake.confirm(staging, body, before)
                library.require_capacity(root, before["head"], sum(len(x["data"]) for x in inputs))
            except ValueError as error:
                if str(error).startswith("Insufficient space"):
                    raise HTTPException(409, "磁盘不足以保留原版本和本次导入，请先腾出空间。")
                raise HTTPException(409, str(error))
            if type(body.get("index_only")) is not bool:
                raise HTTPException(400, "请选择是否自动提炼。")
            result = begin(body["session"], before["sequence"], "upload", body.get("model"), inputs=inputs,
                           index_only=body["index_only"])
            staging.clear()
            return result

    @app.post(PREFIX + "/compile")
    def compile_wiki(body: dict):
        with lock:
            version, view = checked(body)
            doc = next((doc for doc in view["documents"] if doc["id"] == body.get("id")), None)
            if not doc or not doc.get("index_only"):
                raise HTTPException(409, "这份文档已提炼或不属于当前版本。")
            return begin(body["session"], version["sequence"], "compile", body.get("model"), document=doc["id"])

    @app.post(PREFIX + "/home", include_in_schema=False)
    def home_query(request: Request, body: dict):
        # Main calls the data service directly. The renderer gateway never relays this header.
        if (request.headers.get("x-ftkb-owner") != "desktop-main" or "origin" in request.headers
                or any(k.startswith("sec-fetch-") for k in request.headers)):
            raise HTTPException(403, "仅限本机工作台。")
        with lock:
            op = body.get("op")
            if body.get("case") != str(sample["id"]) or not allowed():
                return {"enabled": False, "text": "当前案件没有挂载试验知识库。"}
            if op == "catalog":
                return {"enabled": True, "case_key": str(sample["id"]) + "-" + str(jsonable_encoder(sample["created_at"])),
                        "nine": (ROOT / NINE["name"]).is_file()}
            key = body.get("id")
            if not isinstance(key, str) or not re.fullmatch("[a-f0-9-]{36}", key):
                raise HTTPException(400, "请求无效。")
            session = active.get("session")
            scope = body.get("scope")
            if not isinstance(scope, str) or scope not in workspaces:
                raise HTTPException(400, "知识库范围无效。")
            workspace = workspaces[scope]
            version = current(session, workspace)
            if op == "start":
                q = body.get("question")
                if not isinstance(q, str) or not 1 <= len(q.strip()) <= 600:
                    raise HTTPException(400, "请输入要查证的问题。")
                if task["busy"]:
                    return {"text": "本案资料正在处理，请在当前任务完成后再查询。"}
                if not library.snapshot(workspace, version["head"])["documents"]:
                    name = "通用知识库" if scope == "general" else "本案知识库"
                    return {"text": name + "还没有原文。请先在左侧知识库中添加文档。"}
                skipped = body.get("skipped")
                if type(skipped) is not int or not 0 <= skipped <= 10000:
                    raise HTTPException(400, "无效会话。")
                begin(session, version["sequence"], "ask", body.get("model"), scope=scope,
                      question=q.strip(), home_id=key, skipped=skipped)
                return {"busy": True}
            if (task.get("home_id") != key or task.get("session") != session or task.get("scope") != scope
                    or task.get("seq") != version["sequence"]):
                raise HTTPException(409, "查证请求已经失效。")
            if op == "cancel":
                if task["busy"]:
                    invalidate("cancelled")
                return {"busy": False}
            if op != "status":
                raise HTTPException(400, "无效操作。")
            if task["busy"]:
                return {"busy": True}
            answer = task.get("answer")
            if not answer:
                return {"text": "本次查询未能完成，没有可核对的答复。"}
            documents = library.snapshot(workspace, version["head"])["documents"]
            for doc in documents:
                if doc["id"] in answer["ids"]:
                    doc["locations"] = materials.reread(workspace / version["head"], doc)
            references, cited = evidence.reference_links(documents, answer)
            record("home_return", seq=version["sequence"], model=answer["model"], sources=len(references),scope=scope,
                   cited=[d["ordinal"] for d in cited], guarded=answer["blocked"], positioned=len(answer["positions"]))
            return {"text":answer["text"], "caption":"引用原文" if cited else "已查阅的原文",
                    "scope":scope, "revision":version["sequence"], "references":cited or references}

    @app.post(PREFIX + "/usage")
    def usage(body: dict):
        with lock:
            version, _ = checked(body)
            try:
                return storage.usage(root, version)
            except (ValueError, OSError):
                raise HTTPException(409, "暂时无法统计磁盘占用，请稍后重试。") from None

    @app.post(PREFIX + "/branch")
    def open_history(body: dict):
        with lock:
            before, _ = checked(body)
            if task["busy"] or organize.draft(root, before):
                raise HTTPException(409, "请先完成当前任务并处理笔记草稿。")
            try:
                library.select_branch(root,before,body.get("number"))
            except (OSError, ValueError, RuntimeError):
                raise HTTPException(409, "无法核验所选历史，已保留当前版本。")
            task.clear()
            task.update(event="restored",busy=False)
            record("selected_history",seq=before["sequence"]+1)
            return manifest(library.state(root))

    @app.post(PREFIX + "/rollback")
    def rollback(body: dict):
        with lock:
            before = current(body.get("session"))
            if not before["head"] or before["sequence"] != body.get("seq") or task["busy"]:
                raise HTTPException(409, "任务尚未结束或版本已更新。")
            try:
                if organize.draft(root, before):
                    raise HTTPException(409, "请先保存或放弃笔记草稿。")
                library.rollback(root, before, body.get("steps", 1))
            except (OSError, ValueError, RuntimeError):
                raise HTTPException(409, "未能核验旧版本，已保留当前版本。")
            task.clear()
            task.update(event="rolled_back", busy=False)
            record("rolled_back", seq=before["sequence"] + 1)
            return manifest(library.state(root))


    @app.post(PREFIX + "/restore")
    def restore(body: dict):
        with lock:
            before = current(body.get("session"))
            if not before.get("undone") or before["sequence"] != body.get("seq") or task["busy"]:
                raise HTTPException(409, "没有可用的已撤回版本。")
            try:
                if organize.draft(root, before):
                    raise HTTPException(409, "请先保存或放弃笔记草稿。")
                library.restore(root, before)
            except (OSError, ValueError, RuntimeError):
                raise HTTPException(409, "恢复前核验失败。")
            task.clear()
            task.update(event="restored", busy=False)
            record("restored", seq=before["sequence"] + 1)
            return manifest(library.state(root))
