"""Stage the existing FundsTrace home Agent, from the same revision as the desktop."""
from pathlib import Path
import os
import subprocess
import sys

from sources import check, selected
from runtime import ROOT, check_target

HOST=ROOT/"host"
UI=HOST/"scripts/agent_preview/native-ui"


def stage():
    if HOST.resolve()!=HOST or (HOST/".git").exists() or Path(__file__).resolve().parent != ROOT/"lab":
        raise ValueError("Use an isolated trial tree")
    files=dict(selected(ROOT/"panel"))
    check(files,"home")
    for name,data in files.items():
        target=HOST/name
        target.parent.mkdir(parents=True,exist_ok=True)
        target.write_bytes(data)


def build(*, deps=True, scripts=True):
    check_target()
    stage()
    node=ROOT/"node-v22.22.1-win-x64"
    env=dict(os.environ,PATH=str(node)+os.pathsep+os.environ["PATH"],npm_config_cache=str(ROOT/"tmp-npm"),
             npm_config_userconfig=str(ROOT/"no-user.npmrc"),npm_config_globalconfig=str(ROOT/"no-global.npmrc"))
    def run(*args):
        with (ROOT/"logs/home-build.log").open("ab") as f:
            subprocess.run([str(node/"node.exe"),*args],cwd=UI,env=env,check=True,stdout=f,stderr=f)
    if deps:
        run(str(node/"node_modules/npm/bin/npm-cli.js"),"ci","--ignore-scripts","--no-fund","--no-audit")
        print("Home panel dependencies prepared",flush=True)
    if scripts:
        inputs=ROOT/"dsh-menu"
        check(dict(selected(inputs)),"menu")
        # Only adapt the source acquisition step. No git invocation, checkout or upstream JS patch on Windows.
        source=(UI/"build.cjs").read_text("utf8")
        a=source.index("  let repo = process.argv[2];")
        b=source.index("  const packages =",a)
        local=source[:a]+"  fs.cpSync(process.argv[2],temp,{recursive:true});\n"+source[b:]
        # The pinned commit now exports the four primitives via /client. Keep the host builder's
        # selective import optimization, pointing it at the checked paths from that same commit.
        local=local.replace("dsh-client-ui-primitives$/", r"dsh-client-ui-primitives\/client$/")
        local=local.replace("packages, 'client/ui-primitives/src'", "packages, 'client/ui-primitives/src/client'")
        (UI/"build-lab.cjs").write_text(local,encoding="utf8")
        run("build-lab.cjs",str(inputs))
        for ext in ("js","css"):
            file=HOST/"docs/prototypes/agent-workbench/dsh"/("command-menu."+ext)
            if not file.is_file() or file.stat().st_size==0:
                raise RuntimeError("Missing native command assets")
        print("Pinned home Agent assets ready",flush=True)


if __name__=="__main__":
    build(deps="--build" not in sys.argv,scripts="--deps" not in sys.argv)
