"""Relay the synthetic window's settings to its disposable, privately paired Node process."""
from http.client import HTTPConnection
import json
import socket

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool


def register_settings(app, socket_path):
    class PrivateConnection(HTTPConnection):
        def connect(self):
            self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.sock.settimeout(15)
            self.sock.connect(socket_path)

    def request_service(path, method, body):
        conn = PrivateConnection("localhost")
        try:
            conn.request(method, path, body, {"Content-Type": "application/json"})
            response = conn.getresponse()
            data = response.read() if path == "/history" else response.read(2 * 1024 * 1024 + 1)
            if path != "/history" and len(data) > 2 * 1024 * 1024:
                raise ValueError("settings response too large")
            value = json.loads(data)
            return JSONResponse(value, status_code=response.status, headers={"Cache-Control": "no-store"})
        except (OSError, ValueError):
            raise HTTPException(503, "暂时无法读取设置。") from None
        finally:
            conn.close()

    @app.api_route("/synthetic/history", methods=["POST"], include_in_schema=False)
    @app.api_route("/synthetic/settings", methods=["GET", "POST"], include_in_schema=False)
    async def settings(request: Request):
        # Only this loopback synthetic surface, without CORS or cross-site mutations.
        if request.url.hostname != "127.0.0.1" or request.headers.get("sec-fetch-site") == "cross-site":
            raise HTTPException(403)
        body = None
        if request.method == "POST":
            if (request.headers.get("origin") != f"{request.url.scheme}://{request.url.netloc}"
                    or request.headers.get("content-type", "").split(";")[0] != "application/json"):
                raise HTTPException(403)
            chunks = bytearray()
            async for chunk in request.stream():
                if len(chunks) + len(chunk) > 65536:
                    raise HTTPException(413)
                chunks.extend(chunk)
            body = bytes(chunks)
        path = "/history" if request.url.path.endswith("/history") else "/settings"
        if path == "/history":
            from app.main import list_cases
            from fastapi.encoders import jsonable_encoder

            try:
                action = json.loads(body)
            except (ValueError, TypeError):
                raise HTTPException(400, "无效的历史会话请求。") from None
            def case_access():
                rows = jsonable_encoder(list_cases())
                scopes = [{"id": str(c["id"]), "created": c["created_at"]} for c in rows
                          if c.get("scoped_canvas_id") is None and c.get("created_at")]
                return {"scopes": scopes, "allowLink": all(c.get("scoped_canvas_id") is None for c in rows)}

            access = await run_in_threadpool(case_access)
            envelope = json.dumps({"action": action, **access}).encode()
            result = await run_in_threadpool(request_service, path, request.method, envelope)
            if access != await run_in_threadpool(case_access):
                raise HTTPException(409, "案件已变化。")
            return result
        return await run_in_threadpool(request_service, path, request.method, body)
