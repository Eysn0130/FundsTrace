"""File sizes from the isolated installation only, without paths, raw content or credentials."""
from pathlib import Path
import os
import secrets
import shutil
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
import library
import runtime as rt


def size(folder):
    from staging import plain
    if not folder.exists():
        return 0
    def fail(error):
        raise error
    total = 0
    for path, sub, files in os.walk(folder, onerror=fail, followlinks=False):
        root = Path(path)
        sub[:] = [name for name in sub if plain(root / name)]
        total += sum((root / f).stat().st_size for f in files if plain(root / f))
    return total


def usage(root, current):
    """Count a version once even if multiple branches refer to it. No paths leave the service."""
    from staging import plain
    versions = {head for chain in [current, *current.get("branches", [])]
                for head in [*chain["lineage"], *chain.get("undone", [])]}
    sizes = {}
    for head in versions:
        folder = root / head
        if not plain(folder):
            raise ValueError("Changed snapshot")
        sizes[head] = size(folder)
    active = sizes.get(current["head"], 0)
    return {"active": active, "history": sum(sizes.values()) - active, "versions": len(versions),
            "free": shutil.disk_usage(root).free, "needed": library.staging_bytes(root, current["head"])}


def main():
    rt.check_target()
    root = rt.ROOT / "test2"
    guard = library.own(root)
    current = library.state(root)
    tag = "storage-" + secrets.token_hex(3)
    result = {"id": tag, "sequence": current["sequence"], "editions": [],
              "service": rt.WK.stat().st_size, "local_gguf": {}, "runtime_bytes": {}}
    four = next(f for f in rt.read(rt.ROOT / "pins/model-manifest.json")["files"] if f["id"] == rt.ALIAS)
    for model in (four, rt.EMBED, rt.NINE):
        path = rt.ROOT / model["name"]
        if path.is_file():
            result["local_gguf"][model["id"]] = path.stat().st_size
    for label, path in (("llama", "llama"), ("dsh", "dsh"), ("host_dependencies", "pylib"),
                        ("jieba", "gopath/pkg/mod/github.com/yanyiwu/gojieba@v1.4.7/deps/cppjieba/dict"),
                        ("engine_config", "weknora/config"), ("migrations", "weknora/migrations/sqlite")):
        result["runtime_bytes"][label] = size(rt.ROOT / path)
    for head in current["lineage"]:
        folder = root / head
        view = library.snapshot(root, head)
        result["editions"].append({"doc_count": len(view["documents"]), "wiki": len(view["pages"]),
            "original_bytes": size(folder / "originals"), "projection": (folder / "view.json").stat().st_size,
            "database_bytes": (folder / "data/weknora.db").stat().st_size, "total": size(folder)})
    result["extension_cache"] = sum(size(root / h / "profile/.duckdb") for h in current["lineage"])
    result["all_editions"] = sum(row["total"] for row in result["editions"])
    result["inactive_candidates"] = sum(f.is_dir() and f.name not in current["lineage"] for f in root.glob("edition-*"))
    result["complete"] = library.state(root) == current
    rt.write(rt.ROOT / "logs" / (tag + ".json"), result)
    print(tag, result["all_editions"], "bytes", flush=True)
    guard.close()


if __name__ == "__main__":
    main()
