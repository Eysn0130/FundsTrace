"""HTTP routes of the knowledge page under /api/knowledge. The service holds all state and checks."""
from fastapi import File, Form, HTTPException, Request, Response, UploadFile

PREFIX = "/api/knowledge"


def attach(app, service):
    @app.get(PREFIX + "/rail.js", include_in_schema=False)
    def open_page():
        # An installation without the engine shows no knowledge entry at all (the page loads this script to add it).
        if not service.engine_installed():
            raise HTTPException(404, "知识库引擎未安装。")
        # Each real document load starts a new epoch.
        try:
            page = service.open_page()
        except FileNotFoundError:
            # A source checkout without the built desk (see frontend/knowledge/README.md).
            raise HTTPException(404, "知识库页面未构建。") from None
        return Response(page, media_type="text/javascript", headers={"Cache-Control": "no-store"})

    for name, handler in (("bind", service.bind), ("status", service.status), ("cancel", service.cancel),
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
