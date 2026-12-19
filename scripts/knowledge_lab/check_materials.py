"""Run on the original Windows test device. No model calls or production folders."""
from pathlib import Path
import hashlib
import json
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
import library
from runtime import ROOT, check_target, write
from materials import prepare, preview_pdf, save_original, read_original
from fixtures import FIRST, SECOND

check_target()
root = ROOT / "test2"
owner = library.own(root)
report = {}
for name, marker, where in [("review.pdf", "QF-6208", "第 2 页"),
                            ("register.docx", "WS-3019", "正文 · 第 2 段"),
                            ("sheet.xlsx", "000872", "补件 · 第 2 行")]:
    file = ROOT / "samples" / name
    data = file.read_bytes()
    _, blob, blocks = prepare(name, data)
    locations = [block["where"] for block in blocks if marker in block["text"]]
    if locations != [where] or marker not in blob.decode():
        raise ValueError("Wrong source anchor " + name)
    if name.endswith(".pdf") and not preview_pdf(data, 2).startswith("iVBOR"):
        raise ValueError("Unable to display original PDF page")
    if name.endswith(".docx") and not any(x["where"].startswith("表 1") and "009" in x["text"] for x in blocks):
        raise ValueError("Word table not extracted")
    if name.endswith(".xlsx") and "A2　000872" not in blob.decode():
        raise ValueError("Excel string lost")
    report[name] = {"locations": locations, "sections": len(blocks), "original": hashlib.sha256(data).hexdigest(),
                    "normalized": hashlib.sha256(blob).hexdigest()}
    print("Physical source verified", name, len(blocks), flush=True)
# Earlier text-only development builds stored the approved originals only
# inside the engine. Recover exact copies over its unmodified public API.
for head in library.state(root)["lineage"]:
    view = library.snapshot(root, head)
    with library.serve(root, head) as store:
        for doc in view["documents"]:
            carrier = library.original_copy(store, doc)
            if not (store.root / "originals" / doc["sha256"]).exists():
                if (doc["name"],carrier) not in (FIRST, SECOND):
                    raise ValueError("Cannot backfill a non-fixture")
                save_original(store.root, doc["sha256"], carrier)
            original = read_original(store.root, doc)
            if prepare(doc["name"], original)[1] != carrier:
                raise ValueError("Source projection mismatch")
        if library.integrity(library.collect(store, view["documents"])) != library.integrity(view):
            raise ValueError("Cold mismatch")
    report[head] = {"bytes_checked": sum(d["bytes"] for d in view["documents"])}
    print("Verified source bytes", len(view["documents"]), flush=True)
write(ROOT / "logs/materials.json", report)
