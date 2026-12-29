"""Stage the three repository-pinned models, one at a time. No provider requests."""
from hashlib import file_digest
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[3]
PRIVATE = Path(__file__).resolve().parents[1] / ".local" / "phase2"
MANIFEST = ROOT / "desktop" / "model-manifest.json"
PIN = "1b7f618708210a99dfe05e1b5369bb1119e71201f8d38149c7ac873d739195d9"
MODELS = ("d1-2b", "d3-nano", "qwen35-9b")
CHUNK = 32 * 1024 * 1024


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def entries():
    if digest(MANIFEST) != PIN:
        raise ValueError("model manifest changed")
    raw = json.loads(MANIFEST.read_bytes())
    selected = {f["id"]: f for f in raw["files"] if f["id"] in MODELS}
    if list(selected) != list(MODELS) or raw["runtime"] != "llama.cpp b12548":
        raise ValueError("unexpected model set or runtime")
    return selected


def checked(path, item):
    if path.is_symlink() or path.stat().st_size != item["bytes"] or digest(path) != item["sha256"]:
        raise ValueError("model size or digest failed for " + item["id"])
    return path


def fetch(item, start, end):
    expected = f"206 bytes {start}-{end}/{item['bytes']}"
    for source in reversed(item["sources"]):
        response = subprocess.run(
            ["curl", "-q", "-fsSL", "--proto", "=https", "--proto-redir", "=https", "--connect-timeout", "15",
             "--max-time", "180", "--range", f"{start}-{end}", "--max-filesize", str(end-start+1),
             "-w", "%{stderr}%{http_code} %header{content-range}", source["url"]], capture_output=True)
        if (response.returncode == 0 and response.stderr.strip() == expected.encode()
                and len(response.stdout) == end-start+1 and (start or response.stdout.startswith(b"GGUF"))):
            return response.stdout, source["id"]
        print(item["id"], source["id"], start, end, "failed", response.returncode,
              "body bytes", len(response.stdout), flush=True)
    raise OSError("no matching range from any manifest source")


def stage(item):
    final = PRIVATE / "models" / item["name"]
    final.parent.mkdir(exist_ok=True, parents=True)
    if final.exists():
        return checked(final, item)
    part = final.with_suffix(".part")
    if part.is_symlink() or final.is_symlink():
        raise ValueError("unsafe model path")
    with part.open("ab") as f:
        while (pos := f.tell()) < item["bytes"]:
            end = min(item["bytes"], pos+CHUNK)-1
            chunk, provider = fetch(item, pos, end)
            f.write(chunk)
            f.flush()
            print(item["id"], provider, end+1, "of", item["bytes"], flush=True)
    checked(part, item)
    part.rename(final)
    return final


if __name__ == "__main__":
    failed = []
    for entry in entries().values():
        try:
            path = stage(entry)
            print("verified", entry["id"], entry["bytes"], entry["sha256"], flush=True)
        except (ValueError, OSError) as exc:
            print(entry["id"], str(exc), file=sys.stderr, flush=True)
            failed.append(entry["id"])
    if failed:
        raise SystemExit("unverified " + ", ".join(failed))
