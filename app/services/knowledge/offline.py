"""Self-contained, read-only HTML. Only verified projections may cross this export boundary."""
from base64 import b64encode
import hashlib
import html
import json
import os
import secrets

from . import paths
from .materials import read_original, page_number, preview_pdf, bitmap
from .engine import verify

# marked 18.4.2, package/lib/marked.umd.js, as pinned by the reviewed upstream lock.
MARKED_SHA256 = "ea991c98719f156fce04f95081916679f274f1e5c54ae37f33df69daf162b70e"

MAX_PREVIEWS = 30 * 1024 * 1024
MAX_DATA = 48 * 1024 * 1024


class SnapshotTooLarge(ValueError):
    """The selected projection will not fit the offline reader."""


def projection(edition, view, sources, *, previews=False, tags=None):
    if not view.get("source_projection"):
        raise ValueError("Cannot export the engine snapshot")
    pages = [{k:p[k] for k in ("id","page_type","title","version","content","slug","out_links","in_links",
                               "source_refs","created_at","updated_at","masked","pending","navigation","manual",
                               "part","excerpt","risk","reviewed","anchors","slices","edited") if k in p}
             for p in view["pages"]]
    for row in pages:
        if row.get("manual"):
            original = next(p for p in view["pages"] if p["id"] == row["id"])
            row["aliases"] = original.get("aliases") or []
    docs=[]
    size=sum(len(p) for s in sources.values() for p in s["previews"])
    for d in view["documents"]:
        # A document without a sound original is listed as such, without text (review.project).
        original=None if d.get("unavailable") else read_original(edition,d)
        doc={k:d[k] for k in ("name","id","sha256","bytes","index_only","unread","unavailable") if k in d}
        doc["scans"]={key:True for key in d.get("scans",{})}
        docs.append(doc)
        if d["id"] in sources:
            if sources[d["id"]]["digest"]!=d["sha256"]:
                raise ValueError("Different document under the same identity")
            continue
        images=[]
        if previews and original is not None:
            ext=d["name"].lower().rsplit(".",1)[-1]
            if ext in ("jpg","jpeg","png"):
                images=[b64encode(bitmap(original)).decode("ascii")]
            elif ext=="pdf":
                for number in dict.fromkeys(page_number(row["where"]) for row in d["locations"]):
                    image=preview_pdf(original,number)
                    if len(image)+size>MAX_PREVIEWS:
                        raise SnapshotTooLarge("Large preview")
                    images.append(image)
                    size+=len(image)
            if ext!="pdf":
                size+=sum(map(len,images))
            if size>MAX_PREVIEWS:
                raise SnapshotTooLarge("Large preview")
        sources[d["id"]]={"blocks":d["locations"],"previews":images,"digest":d["sha256"]}
    graph={"nodes":[{"slug":n["slug"]} for n in view["graph"]["nodes"]],
           "edges":[{"source":e["source"],"target":e["target"]} for e in view["graph"]["edges"]]}
    return {"pages":pages,"documents":docs,"tags":tags or {},"graph":graph}


def render(views, sources, labels):
    data=json.dumps(dict(views=views,sources=sources,labels=labels),ensure_ascii=False,separators=(",",":"))
    if len(data.encode())>MAX_DATA:
        raise SnapshotTooLarge("Large snapshot")
    raw=data.replace("<",r"\u003c")
    assets=vendor=paths.web_assets()
    verify(vendor/"marked.umd.js",MARKED_SHA256)
    font=b64encode((assets/"inter.woff2").read_bytes()).decode()
    notices=html.escape((vendor/"MARKED-LICENSE").read_text("utf-8")+"\n"+(assets/"THIRD_PARTY_NOTICES.txt").read_text("utf-8"))
    styles=(assets/"reader.css").read_text("utf-8")
    def script(file):
        return file.read_text("utf8").replace("</script",r"<\/script")
    code=[script(vendor/"marked.umd.js"),script(assets/"reader.js")]
    hashes=" ".join("'sha256-"+b64encode(hashlib.sha256(source.encode()).digest()).decode()+"'" for source in code)
    policy="default-src 'none'; style-src 'unsafe-inline'; script-src "+hashes+"; img-src data:; font-src data:; connect-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'"
    out=(f'<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>循迹知识库 · 离线只读</title>'
         f'<meta http-equiv="Content-Security-Policy" content="{policy}">'
         '<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="color-scheme" content="light dark">'
         '<style>@font-face{font-family:"FTKB Inter";font-weight:100 900;font-display:swap;src:url(data:font/woff2;base64,'
         +font+')}html,body,#reader{width:100%;height:100%;margin:0;color-scheme:light dark}</style></head>'
         '<body><main id="reader"><noscript>需要启用浏览器 JavaScript 才能查看本地快照。</noscript></main>'
         '<template id="theme"><style>'+styles+'</style></template>'
         '<script id="snapshot" type="application/json">'+raw+'</script>'+
         ''.join('<script>'+s+'</script>' for s in code)+
         '<template id="notices">'+notices+'</template></body></html>')
    return out.encode("utf-8")


def export(root,version,view,tags,*,previews=False):
    sources={}
    snapshot=projection(root/version["head"],view,sources,tags=tags,previews=previews)
    data=render([snapshot],sources,["v"+str(version["sequence"])])
    target=root/"exports"
    target.mkdir(exist_ok=True)
    if target.resolve()!=target:
        raise ValueError("Invalid export folder")
    name=target/("knowledge-v"+str(version["sequence"])+"-"+secrets.token_hex(4)+".html")
    temp=name.with_suffix(".writing")
    with temp.open("xb") as file:
        file.write(data)
        file.flush()
        os.fsync(file.fileno())
    verify(temp,hashlib.sha256(data).hexdigest())
    os.replace(temp,name)
    return name
