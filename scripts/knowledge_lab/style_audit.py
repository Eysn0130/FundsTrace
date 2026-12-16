"""Read-only inventory of packaged Tolaria designs and desktop styles. No upstream code is executed."""
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import sys
from zipfile import ZipFile

from sources import LOCK

STYLE = re.compile(r"\bclassName\s*=|\bstyle\s*=|\bcss\s*[\x60(]|\b(?:color|borderRadius|fontSize|fontFamily|padding|margin|gap)\s*:|var\(--[\w-]+")
HEX = re.compile(r"(?<!\w)#[a-fA-F0-9]{3,8}\b")
VARIABLE = re.compile(r"(--[\w-]+)\s*:\s*([^;\n]+);")


def trace(nodes, counts, fonts, colors, kinds):
    for node in nodes:
        counts.append(node.get("type"))
        if node.get("fontFamily"):
            fonts[node["fontFamily"]] += 1
        fill = node.get("fill")
        if isinstance(fill, str):
            colors[fill] += 1
        if node.get("fontSize"):
            kinds[str(node["fontSize"])] += 1
        trace(node.get("children", []), counts, fonts, colors, kinds)


def inspect(archive):
    result = {"archive":hashlib.sha256(archive.read_bytes()).hexdigest(), "designs":{}, "css":{},
              "components":{}, "theme":{}, "colors":{}, "font_sizes":{}}
    fonts,colors,sizes,nodes = Counter(),Counter(),Counter(),[]
    palette, uses = Counter(),Counter()
    with ZipFile(archive) as z:
        result["commit"]=z.comment.decode("ascii")
        if not re.fullmatch("[0-9a-f]{40}", result["commit"]):
            raise ValueError("Expected a codeload archive with a commit identifier")
        for info in z.infolist():
            if info.is_dir():
                continue
            name=info.filename.split("/",1)[1]
            pen=name.startswith("design/") and name.endswith(".pen")
            sheet=name.endswith((".css",".scss",".less",".sass"))
            component=name.startswith("src/") and name.endswith((".ts",".tsx",".js",".jsx")) and not re.search(
                r"(\.(?:spec|test)\.|/__tests__/|/mock-tauri/)",name)
            if not (pen or sheet or component or name=="src/theme.json"):
                continue
            if info.file_size > 8*1024**2:
                raise ValueError("Oversized source")
            raw=z.read(info)
            text=raw.decode("utf-8-sig")
            count=len(text.splitlines())
            digest=hashlib.sha256(raw).hexdigest()
            if sheet:
                clean=re.sub(r"/\*.*?\*/", "",text,flags=re.S)
                result["css"][name]={"sha256":digest, "lines":count,
                    "rules":clean.count("{"),"tokens":len(VARIABLE.findall(clean)),
                    "responsive":len(re.findall("@(?:media|container|supports)",clean)),
                    "state_selectors":len(re.findall(":(?:hover|focus|active|disabled|checked)|aria-|data-state",clean))}
                if name.startswith("src/"):
                    palette.update(HEX.findall(clean))
                    uses.update(re.findall(r"var\((--[\w-]+)",clean))
            elif pen:
                data=json.loads(text)
                frames=data.get("children",[])
                before=len(nodes)
                trace(frames,nodes,fonts,colors,sizes)
                result["designs"][name]={"sha256":digest,"nodes":len(nodes)-before,
                    "frames":[{"name":n.get("name"),"size":[n.get("width"),n.get("height")]} for n in frames]}
            elif component:
                matches=STYLE.findall(text)
                if matches:
                    result["components"][name]={"sha256":digest,"sites":len(matches)}
                    uses.update(re.findall(r"var\((--[\w-]+)",text))
            else:
                theme=json.loads(text)
                result["theme"]={"sha256":digest, "body":{k:theme["editor"][k] for k in
                    ("fontFamily","fontSize","lineHeight","maxWidth","paddingHorizontal","paragraphSpacing")},
                    "headingSizes":[v["fontSize"] for v in theme["headings"].values()]}
    result.update(fonts=fonts,colors=colors,font_sizes=sizes,palette=palette,uses=uses)
    sheets=[v for k,v in result["css"].items() if k.startswith("src/")]
    result["counts"]=dict(stylesheets=len(result["css"]),desktop_css=len(sheets),
        desktop_lines=sum(s["lines"] for s in sheets),desktop_rules=sum(s["rules"] for s in sheets),
        styled_modules=len(result["components"]),styles_in_modules=sum(c["sites"] for c in result["components"].values()),
        design_files=len(result["designs"]),nonempty=sum(bool(p["nodes"]) for p in result["designs"].values()),
        frames=sum(len(p["frames"]) for p in result["designs"].values()),design_nodes=len(nodes))
    return result


if __name__ == "__main__":
    baseline=inspect(Path(sys.argv[1]))
    if baseline["commit"]!=LOCK["tolaria"]["commit"] or baseline["archive"]!=LOCK["tolaria"]["archiveSha256"]:
        raise ValueError("The first argument must be the frozen Tolaria codeload snapshot")
    report={"stable":baseline,"comparisons":[]}
    for item in sys.argv[2:]:
        compare=inspect(Path(item))
        compare["changed"]={}
        for group in ("css","components","designs"):
            keys=baseline[group].keys() | compare[group].keys()
            compare["changed"][group]=sorted(k for k in keys if baseline[group].get(k)!=compare[group].get(k))
        report["comparisons"].append(compare)
    print(json.dumps(report,ensure_ascii=False,sort_keys=True,indent=2))
