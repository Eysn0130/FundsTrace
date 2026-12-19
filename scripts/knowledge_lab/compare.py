"""Read-only postmortem on synthetic pages. Print field names/counts, never content or keys."""
from contextlib import closing
from pathlib import Path
import collections
import json
import re
import sqlite3
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))

from runtime import ROOT, read, check_target, write
from library import state, snapshot

check_target()
if not re.fullmatch(r"test\w+", sys.argv[1]):
    raise ValueError("Bad label")
root = ROOT / sys.argv[1]
head = state(root)["head"]
view = snapshot(root, head)
dbfile = root / head / "data/weknora.db"
old = {row["slug"]: row for row in view["pages"]}
with closing(sqlite3.connect(dbfile.as_uri() + "?mode=ro", uri=True)) as conn:
    conn.row_factory = sqlite3.Row
    counts = [(a, b) for a, b in conn.execute("select task_type, count(*) from task_pending_ops group by task_type")]
    current = {row["slug"]: dict(row) for row in conn.execute(
        "select slug,title,content,version,page_type,source_refs,chunk_refs,in_links,out_links from wiki_pages where deleted_at is null")}
changes = []
for slug, row in current.items():
    for field in ("source_refs", "chunk_refs", "in_links", "out_links"):
        row[field] = json.loads(row[field]) if row[field] else []
    if slug not in old:
        changes.append([row["page_type"], "added"])
        continue
    fields = [k for k in row if (old[slug].get(k) or []) != (row[k] or [])]
    if fields:
        changes.append([row["page_type"], fields, old[slug]["version"], row["version"]])
report = {"pending": counts, "projected": len(old), "current": len(current), "changed": changes,
          "removed": len(old.keys() - current.keys()), "graph_nodes": len(view["graph"]["nodes"]),
          "types": dict(collections.Counter(p["page_type"] for p in current.values()))}
print(report)
write(root / ("compare-" + head + ".json"), report)
