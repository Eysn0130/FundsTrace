"""HTTP routes of the knowledge page under /api/knowledge. The service holds all state and checks."""
from fastapi import File, Form, HTTPException, Request, Response, UploadFile

from app.services import knowledge

PREFIX = "/api/knowledge"


def mount_entry(app):
    """GET /api/knowledge/rail.js, which every workbench page loads: the entry script with a new window token when the
    desktop mounted the knowledge base (app.state.knowledge) with its engine and built page and the entry is open
    (knowledge.ENTRY_OPEN), else an empty script.
    Always mounted, so a page never asks for a missing resource (web mode, an installation without the engine)."""
    @app.get(PREFIX + "/rail.js", include_in_schema=False)
    async def rail():
        # Every page waits for this script, so it does not queue behind requests that keep the worker threads busy.
        service = getattr(app.state, "knowledge", None)
        page = ""
        if knowledge.ENTRY_OPEN and service is not None and service.engine_installed():
            try:
                page = service.open_page()
            except FileNotFoundError:
                page = ""  # a source checkout without the built page (see frontend/knowledge/README.md)
        return Response(page or "/* FundsTrace: no knowledge base in this run */\n", media_type="text/javascript",
                        headers={"Cache-Control": "no-store"})


def attach(app, service):
    for name, handler in (("bind", service.bind), ("leave", service.leave), ("status", service.status), ("cancel", service.cancel),
                          ("source", service.source), ("reading", service.reading),
                          ("organize", service.organize), ("draft", service.save_draft), ("note", service.note),
                          ("versions", service.versions), ("export", service.export),
                          ("show-export", service.show_export), ("review", service.review),
                          ("discard-plan", service.discard_plan), ("upload", service.upload),
                          ("compile", service.compile), ("usage", service.usage), ("branch", service.branch),
                          ("rollback", service.rollback), ("restore", service.restore)):
        app.add_api_route(PREFIX + "/" + name, _json(handler), methods=["POST"], name="knowledge_" + name)

    @app.post(PREFIX + "/plan")
    def plan(case: str = Form(), session: str = Form(), seq: int = Form(), documents: list[UploadFile] = File()):
        return service.plan(case, session, seq, documents)

    @app.post(PREFIX + "/supply")
    def supply(case: str = Form(), session: str = Form(), seq: int = Form(), id: str = Form(), document: UploadFile = File()):
        return service.supply(case, session, seq, id, document)

    @app.post(PREFIX + "/home", include_in_schema=False)
    def home(request: Request, body: dict):
        # Electron Main calls the data service directly. The renderer gateway never relays this header.
        if (request.headers.get("x-ftkb-owner") != "desktop-main" or "origin" in request.headers
                or any(k.startswith("sec-fetch-") for k in request.headers)):
            raise HTTPException(403, "仅限本机工作台。")
        return service.home(body)


def _json(handler):
    def route(body: dict):
        return handler(body)
    return route
