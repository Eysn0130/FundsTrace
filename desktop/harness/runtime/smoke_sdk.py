"""macOS local acceptance. Exercise the public SDK handshake without an agent turn."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import selectors
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
SANDBOX = """(version 1)
(allow default)
(deny network*)
(deny file-write*)
(allow file-write* (subpath (param "SCRATCH")))
(deny file-read* (subpath (param "USER_HOME")))
(allow file-read* (subpath (param "SCRATCH")) (subpath (param "STAGE")) (literal (param "NODE")))
"""


def exchange(process, request, timeout=24):
    process.stdin.write(json.dumps(request).encode() + b"\n")
    process.stdin.flush()
    deadline = time.monotonic() + timeout
    with selectors.DefaultSelector() as poll:
        poll.register(process.stdout, selectors.EVENT_READ)
        while time.monotonic() < deadline:
            if not poll.select(deadline - time.monotonic()):
                break
            line = process.stdout.readline()
            if not line:
                raise RuntimeError("official SDK closed before its reply")
            response = json.loads(line)
            if response.get("id") == request["id"]:
                if "error" in response:
                    raise RuntimeError("official SDK rejected the synthetic handshake")
                return response["result"]
    raise TimeoutError("official SDK handshake timed out")


def smoke(node, stage):
    if sys.platform != "darwin":
        raise RuntimeError("this SDK probe needs the macOS network and filesystem sandbox")
    node = node.resolve(strict=True)
    stage = stage.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="fundstrace-sdk-probe-") as tmp:
        root = Path(tmp).resolve()
        home = root / "home"
        work = root / "work"
        home.mkdir()
        work.mkdir()
        env = {"HOME": str(home), "DSH_HOME": str(home), "TMPDIR": str(root), "XDG_CACHE_HOME": str(home),
               "PATH": f"{node.parent}:/usr/bin:/bin", "OTEL_SDK_DISABLED": "true"}
        with node.open("rb") as executable:
            approved = json.loads((HERE / "reviewed.json").read_text())["darwin-arm64"]["nodeSha256"]
            if hashlib.file_digest(executable, "sha256").hexdigest() != approved:
                raise RuntimeError("unreviewed Node executable")
        if subprocess.check_output([node, "--version"], cwd=work, env=env, text=True).strip() != "v24.22.3":
            raise RuntimeError("expected Node 24.22.3")
        verify = "require(process.argv[1]).verifyStage(process.argv[2]).then(r=>console.log(r.cliPath))"
        cli = subprocess.check_output([node, "-e", verify, HERE / "verify.cjs", stage],
                                      cwd=work, env=env, text=True).strip()
        # The handshake only asks the adapter for static identity. A generation request fails.
        adapter = root / "identity-only.mjs"
        module = stage / "node_modules/@deepseek-ai/dsh-llm/lib/index.js"
        adapter.write_text(f'import {{ LlmAdapter }} from {json.dumps(module.as_uri())}\n'
                           'export const inject = ["llm"]\n'
                           'export function apply(ctx) {\n'
                           '  class IdentityOnly extends LlmAdapter {\n'
                           '    stream() { throw new Error("No generation in SDK acceptance") }\n'
                           '  }\n'
                           '  ctx.llm.registerAdapter(["acceptance-identity"], new IdentityOnly())\n'
                           '}\n', encoding="utf-8")
        (home / "cordis.patch.yml").write_text(
            '- insert:\n    - id: acceptance-identity\n      name: ' + json.dumps(str(adapter)) + '\n',
            encoding="utf-8")
        sandbox = root / "offline.sb"
        sandbox.write_text(SANDBOX, encoding="utf-8")
        cmd = ["/usr/bin/sandbox-exec", "-f", str(sandbox), "-D", f"SCRATCH={root}",
               "-D", f"STAGE={stage}", "-D", f"NODE={node}", "-D", f"USER_HOME={Path.home().resolve()}",
               str(node), cli, "--profile", "sdk"]
        with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              cwd=work, env=env, bufsize=0) as process:
            try:
                result = exchange(process, {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                  "params": {"cwd": str(work), "provider": "acceptance-identity", "model": "fixture",
                                             "approvalRequests": False, "capabilities": {"userQuestions": False}}})
                if result.get("serverInfo", {}).get("name") != "deepseek-harness-sdk-runtime":
                    raise RuntimeError("unexpected SDK identity")
                if exchange(process, {"jsonrpc": "2.0", "id": 2, "method": "shutdown"}) != {}:
                    raise RuntimeError("unexpected SDK shutdown")
                if process.wait(timeout=8):
                    raise RuntimeError("SDK exited unsuccessfully")
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()
    print("Official SDK initialize and shutdown passed with a synthetic identity and no agent turn.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--node", type=Path, required=True)
    parser.add_argument("--stage", type=Path, required=True)
    args = parser.parse_args()
    smoke(args.node, args.stage)
