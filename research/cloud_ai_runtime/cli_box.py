"""Inside a network namespace. Only the scoped JSON bridge reaches the parent."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import threading
from pathlib import Path

if socket.if_nameindex() != [(1, 'lo')]:
    raise RuntimeError('expected isolated loopback')
params=json.loads(sys.stdin.readline())
secret=secrets.token_hex(32)
home=Path('/tmp/run')
profile=home/'profiles/fundstrace-review'
shutil.copytree('/profile',profile)
if params['front']:
    cfg=profile/'cordis.patch.yml'
    cfg.write_text(cfg.read_text().replace('contextWindow: 16384','contextWindow: 32768'))
os.chdir(home)


class Bridge(BaseHTTPRequestHandler):
    protocol_version='HTTP/1.0'
    def log_message(self,*a):
        pass

    def do_POST(self):
        if self.headers.get_all('Authorization')!=['Bearer '+secret] or self.path not in (
            '/mcp','/v1/chat/completions') or self.headers.get('Transfer-Encoding'):
            self.send_error(403)
            return
        length=int(self.headers.get('Content-Length','0'))
        if not 0<length<=131072:
            self.send_error(413)
            return
        body=self.rfile.read(length).decode()
        print(json.dumps(dict(path=self.path,body=body,
              versions=self.headers.get_all('MCP-Protocol-Version',[]))),flush=True)
        reply=json.loads(sys.stdin.readline())
        data=reply['body'].encode()
        self.send_response(reply['status'])
        self.send_header('Content-Type',reply['mime'])
        self.send_header('Content-Length',str(len(data)))
        self.end_headers()
        self.wfile.write(data)


server=HTTPServer(('127.0.0.1',0),Bridge)
threading.Thread(target=server.serve_forever,daemon=True).start()
env=dict(PATH='/bin',HOME=str(home),DSH_HOME=str(home),DSH_TELEMETRY_DISABLED='1',
         FUNDS_TRACE_REVIEW_GATE=str(server.server_port),FUNDS_TRACE_REVIEW_KEY=secret,
         FUNDS_TRACE_REVIEW_MS=str(params['ms']),LANG='C.UTF-8',TMPDIR='/tmp')
p=subprocess.run(['/bin/node','/stage/node_modules/@deepseek-ai/dsh/lib/bin.js','--profile','fundstrace-review'],
                 input=params['prompt'].encode(),capture_output=True,env=env,timeout=params['ms']/1000)
print(json.dumps(dict(exit=p.returncode,answer=p.stdout.decode().strip(),
      diagnostic=p.stderr.decode(errors='replace').replace(secret,'[redacted]')[-1000:])),flush=True)
