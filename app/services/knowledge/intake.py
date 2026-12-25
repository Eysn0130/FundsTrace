"""Inspect a batch before inference, with a short-lived, session-bound confirmation."""
import base64
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time

from . import materials, reading
from ... import paths as app_paths


def reason(error, suffix):
    cause = str(error)
    if isinstance(error, UnicodeDecodeError):
        return "请将文本另存为 UTF-8 或 GB18030。"
    if "Oversized" in cause or "trial context" in cause or "Too many" in cause:
        return "超出可安全处理的范围，请按章节拆开或减少表格大小。"
    if "OCR" in cause:
        return "本机未识别出文字，请检查图像清晰度和 Windows 识别语言。"
    if "page count" in cause:
        return f"PDF 超过 {materials.MAX_PAGES} 页或没有可读页面。"
    if suffix == ".xlsx":
        return "无法读取，请检查文件是否损坏、加密或含宏。"
    if suffix in materials.IMAGES:
        return "请使用清晰的单张 JPEG 或 PNG，图片不超过 2500 万像素。"
    return "无法读取，请检查格式、加密或损坏情况。"


def parse_batch(inputs):
    # This process owns PDFium and the optional OCR subprocess. No model, application DB or network.
    results = []
    for item in inputs:
        name = item["name"]
        suffix = Path(name).suffix.lower()
        raw = base64.b64decode(item["data"], validate=True)
        if "from" in item:
            results.append(reading.read(name, raw, item["from"]))
            continue
        scans, unread = {}, []
        try:
            parts, blocks = materials.carriers(name, raw, scans=scans, unread=unread)
        except Exception as error:
            results.append({"error": reason(error, suffix)})
            continue
        results.append({"sections":len(blocks), "characters":sum(len(b["text"]) for b in blocks),
                        "first":blocks[0]["where"], "last":blocks[-1]["where"],
                        "parts":len(parts), "scans":scans, "unread":unread})
    return results


def run_isolated(candidates, patience=480):
    """Parse in a separate interpreter that owns PDFium and OCR, and return one result per candidate."""
    if getattr(sys, "frozen", False):
        # desktop_backend.py runs main() for this argument, before it reads any bootstrap.
        command = [sys.executable, "--knowledge-intake"]
    else:
        # -I drops the working directory from sys.path, so name the source root explicitly.
        entry = ("import runpy, sys; sys.path.insert(0, sys.argv.pop(1)); "
                 "runpy.run_module('app.services.knowledge.intake', run_name='__main__', alter_sys=True)")
        command = [sys.executable, "-I", "-c", entry, str(app_paths.ROOT)]
    process = subprocess.run(
        command,
        input=json.dumps(candidates).encode(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        cwd=app_paths.ROOT, timeout=patience, creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        check=True)
    return json.loads(process.stdout)


def inspect(root, version, docs, uploads, *, run=run_isolated):
    known = {doc["sha256"] for doc in docs}
    if not 1 <= len(uploads) <= materials.COUNT_LIMIT:
        raise ValueError("请一次选择 1 至 12 份文件。")
    gone = {doc["sha256"] for doc in docs if doc.get("unavailable")}
    receipt, candidates = [], []
    total = 0
    for i, upload in enumerate(uploads):
        name = upload.filename or ""
        data = upload.file.read(materials.LIMIT + 1)
        row = {"index":i, "name":name, "bytes":len(data)}
        receipt.append(row)
        total += len(data)
        if total > materials.BATCH_LIMIT:
            raise ValueError("单批总大小不能超过 32 MiB，请分批添加。")
        digest = sha256(data).hexdigest()
        if digest in known:
            row["error"] = ("这份资料已在库中，但原件已损坏或缺失。请在原始文档中打开它补回原件。" if digest in gone
                            else "本库或这批文件已有相同内容。")
            continue
        try:
            materials.validate(name, data)
        except ValueError as error:
            row["error"] = ("文本必须为 UTF-8 或 GB18030，包含 1 至 60,000 个字符。" if Path(name).suffix.lower() in materials.PLAIN
                            else "请核对扩展名、文件名和大小，单份不超过 12 MiB。")
            continue
        candidates.append({"index":i, "name":name, "data":base64.b64encode(data).decode(), "sha256":digest})
    if candidates:
        results = run(candidates)
        for candidate, result in zip(candidates, results, strict=True):
            scans = result.pop("scans", {})
            candidate["scans"] = scans
            row = receipt[candidate["index"]]
            if not result.get("error"):
                if candidate["sha256"] in known:
                    result={"error":"本批已有成功解析的相同内容。"}
                else:
                    known.add(candidate["sha256"])
            row.update(result, recognized=len(scans))
    staged = {c["index"]:c for c in candidates if not receipt[c["index"]].get("error")}
    return {"ticket":secrets.token_hex(20), "items":receipt, "inputs":staged,
            "base":version, "expires":time.monotonic()+900}


def confirm(preview, body, version):
    if (not preview or preview["ticket"] != body.get("ticket") or version != preview["base"]
            or preview["session"] != body.get("session") or time.monotonic() > preview["expires"]):
        raise ValueError("本次预览已失效，请重新选择文件。")
    selected = body.get("selected")
    if (not isinstance(selected, list) or not selected or len(selected) > materials.COUNT_LIMIT
            or any(type(i) is not int or i not in preview["inputs"] for i in selected)
            or selected != sorted(set(selected))):
        raise ValueError("请按预览顺序选择已通过检查的文件。")
    values = [preview["inputs"][i] for i in selected]
    if any(value["scans"] for value in values) and body.get("scan_ack") is not True:
        raise ValueError("请先确认图像识别稿的使用范围。")
    return values


def main():
    print(json.dumps(parse_batch(json.loads(sys.stdin.buffer.read()))))


if __name__=="__main__":
    main()
