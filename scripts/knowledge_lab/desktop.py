"""Launch only the private Windows source copy, using the normal Electron sidecar boundary."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
sys.path.insert(0, str(Path(__file__).resolve().parent))
from runtime import ROOT, check_target, verify, NODE
from sources import LOCK

HOST = ROOT / "host"
HERE = Path(__file__).resolve().parent


def patched(name, anchor, update, *, after=True, changes=()):
    path = HOST / name
    saved = ROOT / "pristine" / name
    if not saved.exists():
        saved.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, saved)
    source = saved.read_text("utf8")
    if source.count(anchor) != 1:
        raise RuntimeError(f"Review compatible host hook: {name}")
    data = source.replace(anchor, anchor + update if after else update + anchor)
    for key, replacement in changes:
        if data.count(key) != 1:
            raise RuntimeError("Unexpected workbench hook in " + name)
        data = data.replace(key, replacement)
    path.write_text(data, encoding="utf8")


def configure():
    if HOST.resolve() != HOST or HERE != ROOT / "lab" or (HOST / ".git").exists():
        raise ValueError("Refusing to modify anything except the isolated test copy")
    patched("desktop_backend.py", "    from app.main import app\n",
            "    if not bootstrap['synthetic'] or getattr(sys, 'frozen', False):\n"
            "        raise RuntimeError('This copy is only for synthetic validation')\n"
            "    import knowledge_surface\n    knowledge_surface.attach(app)\n")
    patched("static/index.html", '</body>',
            '<style>#appShell:has(#knowledgeLabPage:not([hidden])) :is(#agentPreviewDock,#agentPreviewSplitter),'
            'body:has(#knowledgeLabPage:not([hidden])) #agentPreviewReopen{display:none!important}</style>\n'
            '<script src="/static/knowledge/marked.umd.js"></script>\n'
            '<script src="/__lab/knowledge/rail.js"></script>\n', after=False)
    # Add one category through the same tab, search and teardown path as
    # the rest of the application. Do not attach a second settings dialog.
    patched("static/appearance.js", "const tabs=[['appearance','外观']];",
            "\n    if(root.FundsKnowledgeSettings)tabs.push(['knowledge','知识库']);",
            changes=[("const tabIcons={appearance:", "const tabIcons={knowledge:'layers',appearance:"),
                     ("['shortcuts','archives'].includes(id)", "['knowledge','shortcuts','archives'].includes(id)"),
                     ("    if(name==='archives'&&!mountedContributions.has(name)){",
                      """    if(name==='knowledge'&&!mountedContributions.has(name)){
      const seat=dialog.querySelector('[data-settings-panel=knowledge]');
      mountedContributions.set(name,root.FundsKnowledgeSettings.mount(seat));
    }
    if(name==='archives'&&!mountedContributions.has(name)){"""),
                     ("    fixed.push(['archives',", """    if(root.FundsKnowledgeSettings)fixed.push(
      ['knowledge','正文字号','[data-kb-font]','字体 阅读 排版'],
      ['knowledge','紧凑列表','[data-kb-compact]','摘要 条目'],
      ['knowledge','阅读宽度','[data-kb-wide]','页面 分栏'],
      ['knowledge','文档提炼模型','[data-kb-model]','Wiki 知识库 本机 网络']);
    fixed.push(['archives',""")])
    patched("desktop/main.cjs", "const synthetic = process.argv.includes('--synthetic');",
            """
if(!synthetic || app.isPackaged || !process.argv.includes('--agent-workbench'))
  throw Error("Isolated development workbench required");
""", changes=[
        ("const transientPreferences = new Map();",
         """const transientPreferences = new Map([['fund_appearance',
          JSON.stringify({...appearance.DEFAULT,theme:'light'})]]);"""),
        ("sourceCopyService = sourceCopies.sourceCopies({ origin, token, shell, app });",
         """sourceCopyService = sourceCopies.sourceCopies({ origin, token, shell, app });
      const openingCases = await fetch(origin+'/api/cases',{headers:{[HEADER]:token},redirect:'error',
        signal:AbortSignal.timeout(30000)});
      if (!openingCases.ok) throw Error('Synthetic case is unavailable');
      const fixtures = (await openingCases.json()).filter(c=>c.name==='合成演示 · 流水核对');
      if (fixtures.length!==1) throw Error('Expected a single synthetic workspace');
      preferences.setItem('fund_case',String(fixtures[0].id));"""),
        # The stock preview frame exists only while an Agent file is open.
        # The case workbench also owns Markdown drafts without a file preview.
        ("frame.name === 'fundstrace-case-preview');",
         """frame.name === 'fundstrace-case-preview') ||
    (!contents.isCrashed() && pageAllowed(contents.getURL(),agentGateway.origin) ? contents.mainFrame : undefined);"""),
        ("      .finally(() => checkingFiles.delete(win));", """
      .then(ok => {
        if (!ok || win.isDestroyed()) return ok;
        const view=shells.get(win)?.contents;
        if (!view || view.isDestroyed() || !agentGateway || !pageAllowed(view.getURL(),agentGateway.origin)) return ok;
        return view.executeJavaScript('window.FundsKnowledgeSaveDraft?.() ?? true').then(async result=>{
          if(result!=='held')return result===true;
          const choice=await dialog.showMessageBox(win,{type:'warning',title:'知识库',
            message:'有一份知识库草稿尚未保存',detail:'取消后可回到原案处理。放弃修改后，未写入的内容将无法恢复。',
            buttons:['取消','放弃修改'],defaultId:0,cancelId:0,noLink:true});
          return choice.response===1;
        }).catch(()=>false);
      })
      .finally(() => checkingFiles.delete(win));"""),
        ("if (!win.isDestroyed() && !quitting) windowContents(win)?.reload();",
         """if (!win.isDestroyed() && !quitting) {
          const view = windowContents(win);
          if (!frame && view && pageAllowed(view.getURL(),origin) &&
              await view.executeJavaScript('window.FundsKnowledgeSaveDraft?.() ?? true').catch(()=>false)!==true) return;
          if (view && !view.isDestroyed() && !quitting) view.reload();
        }"""),
        ("const startHost = async options => (await hostsReady)(options);",
         """const {homeRoute} = await import(pathToFileURL(path.resolve(__dirname,'../../lab/home-bridge.mjs')).href);
          const startHost = async options => (await hostsReady)({...options,
            kb:await homeRoute(options, dataPort, HEADER, token, agentGateway?.origin)});""")])
    patched("desktop/harness/workbench/host.mjs", "const child=spawn(command,[...args,'--host'", "",
            changes=[("role='case',onPhase})=>", "role='case',onPhase,kb})=>"),
                     ("const overlay=fixture?.overlay || local?.overlay || '';",
                      """if(kb)entries.push(kb.entry,kb.preset);
    const overlay=kb?.overlay || fixture?.overlay || local?.overlay || '';"""),
                     ("child.stdin.end(peer);", "child.stdin.end(peer); kb?.attach(child);"),
                     ("mark('hostReady',phase);", """if(kb && !first[0].readback.modelProviders.includes('fundstrace-knowledge'))
        throw Error('Knowledge provider was not mounted');
      mark('hostReady',phase);""")])
    patched("desktop/harness/workbench/settings.mjs", "const SEEDS = [", "",
            changes=[("value: 'danger-full-access', confirmed: true", "value: 'read-only', confirmed: true")])
    patched("docs/prototypes/agent-workbench/live.js", "  const caseId = window.frameElement.dataset.caseId;",
            r"""
  frame.addEventListener('load',()=>{
    const doc=frame.contentDocument;
    if(!doc)return;
    doc.addEventListener('click',e=>{
      if(!visible || window.frameElement.hidden || frame.hidden || frame.style.visibility==='hidden')return;
      window.parent.FundsKnowledgeLocate?.(caseId,e);
    },true);
  });
""")
    target = HOST / "static/knowledge"
    target.mkdir(exist_ok=True)
    for name in ("desk.js", "desk.css"):
        if not (ROOT / "compiled" / name).is_file():
            raise ValueError("Build the isolated knowledge workbench with lab/web-assets.cmd first")
    shutil.copyfile(ROOT / "compiled/desk.css", target / "knowledge.css")
    shutil.copyfile(ROOT / "compiled/inter.woff2", target / "inter.woff2")
    pin = LOCK["marked"]
    package = ROOT / pin["name"]
    verify(package, pin["sha256"])
    with tarfile.open(package, "r:gz") as archive:
        for item, checksum in pin["files"].items():
            dest = target / ("MARKED-LICENSE" if item.endswith("/LICENSE") else Path(item).name)
            dest.write_bytes(archive.extractfile(item).read())
            verify(dest, checksum)


if __name__ == "__main__":
    check_target()
    label = sys.argv[1]
    if not re.fullmatch(r"test[a-z0-9]+", label):
        raise ValueError("Specify a synthetic workspace")
    configure()
    env = dict(os.environ, FUNDS_TRACE_PYTHON=str(ROOT / "py/python.exe"), FTKB_ROOT=str(ROOT),
               FTKB_SAMPLE=label, FT_HARNESS_STAGE=str(ROOT / "dsh"), FT_HARNESS_NODE=str(NODE))
    for name in list(env):
        if (name=="ELECTRON_RUN_AS_NODE" or name.endswith(("_API_KEY", "_ACCESS_TOKEN"))
                or name.startswith(("DSH_", "DEEPSEEK_", "FT_AGENT_", "FT_HARNESS_TEST_"))):
            env.pop(name)
    with (ROOT / "logs/electron-lab.log").open("ab") as output:
        result = subprocess.run([str(ROOT / "electron/electron.exe"), str(HOST / "desktop"), "--synthetic", "--agent-workbench"],
                                cwd=HOST, env=env, stdout=output, stderr=output)
    raise SystemExit(result.returncode)
