"""Real only-local 9B ingest over the manual-page validation copy, followed by a DSH source read."""
from pathlib import Path
import re
import secrets
import sys
import time

import agent
from gateway import Provider
import library
import runtime as rt

SOURCE = ("百川查阅指引.md", """# 百川资料查阅服务

## 阅览席位

百川资料室为核对人员保留纸质材料阅览席位。查阅工作安排在蓝厅，席位编号为 BC-3017。
查阅人员离场前应归还文件。查阅登记不代表领取文件，也不能证明已办理任何款项。
""".encode())


def main():
    rt.check_target()
    if not re.fullmatch("testnotes[a-f0-9]{6}", sys.argv[1]):
        raise ValueError("Use a note check copy")
    root = rt.ROOT / sys.argv[1]
    tag = "facts-" + secrets.token_hex(3)
    path = rt.ROOT / "logs" / (tag + ".json")
    started = time.monotonic()
    report = {"id":tag, "model":rt.NINE["id"], "complete":False}
    print(tag, flush=True)
    def log(event, **fields):
        report.update(stage=event, seconds=round(time.monotonic()-started, 1))
        if fields.get("calls"):
            report.update(requests=fields["calls"])
        rt.write(path, report)
        print(event, fields.get("phase",""), fields.get("calls",{}).get("count",""),flush=True)

    with library.own(root):
        before = library.state(root)
        base = library.snapshot(root, before["head"])
        if len(base.get("note_ids", [])) != 1:
            raise ValueError("Expected a manual note")
        log("loading")
        agent.check_runtime()
        keys = rt.read(root/"private.json")
        with rt.inference(root, rt.NINE) as chat, rt.inference(root, rt.EMBED) as embed, \
                Provider(chat, embed, keys["key"], keys["port"], rt.NINE["id"]) as provider:
            after = library.add(root, [SOURCE], provider, log, base=before)
            library.preserve_notes(base, after)
            report.update(note_unchanged=True, before=len(base["pages"]), after=len(after["pages"]))
            with library.serve(root, library.state(root)["head"]) as store:
                log("retrieving")
                answer, trace = agent.ask(store, provider, "百川资料室的阅览席位编号是什么？标出原文出处。")
                report.update(trace=trace, requests=provider.summarize(),
                              found="BC-3017" in answer and after["documents"][-1]["id"] in provider.verified_ids
                                    and not trace["source_guard"])
        earlier = library.rollback(root, library.state(root))
        later = library.restore(root, library.state(root))
        report.update(rollback=library.integrity(earlier)==library.integrity(base),
                      restored=library.integrity(later)==library.integrity(after))
        report["complete"] = all(report[k] for k in ("note_unchanged", "found", "rollback", "restored"))
        log("done")
        print(report["complete"])
        if not report["complete"]:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
