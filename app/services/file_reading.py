"""The document reader for the case Host: bytes in, words with their places out. Nothing is stored."""
import asyncio
import base64
import json

from .knowledge import intake, materials

KINDS = (".pdf", ".docx", ".pptx")
_few = asyncio.Semaphore(2)


async def serve(receive, reply):
    """Body: one line of JSON {"kind", "from": [part, characters]}, then the file itself."""
    data = bytearray()
    while True:
        part = await receive()
        if part["type"] == "http.disconnect":
            return
        data.extend(part.get("body", b""))
        if len(data) > materials.LIMIT + 1024:
            return await reply(200, {"refused": "文件超过 12 MB，读不了。请用户拆成几份。"})
        if not part.get("more_body"):
            break
    head, mark, raw = bytes(data).partition(b"\n")
    try:
        asked = json.loads(head)
        kind, start = asked["kind"], asked["from"]
        good = (mark and kind in KINDS and type(start) is list and len(start) == 2
                and all(type(n) is int and 0 <= n < 10**7 for n in start) and start[0] >= 1)
    except (ValueError, KeyError, TypeError, RecursionError):
        good = False
    if not good:
        return await reply(400, {})
    item = {"name": "file" + kind, "data": base64.b64encode(raw).decode(), "from": start}
    try:
        async with _few:
            [found] = await asyncio.to_thread(intake.run_isolated, [item], 240)
    except Exception:
        # No diagnostic: it could hold words of the file.
        return await reply(503, {})
    return await reply(200, found)
