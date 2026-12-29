"""Inside the temporary DSH namespace. A single trusted event bridge owns the profile."""
from http.server import BaseHTTPRequestHandler,HTTPServer
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
import threading

if socket.if_nameindex()!=[(1,'lo')]:
    raise RuntimeError('only private loopback allowed')
home=Path('/tmp/live')
profile=home/'profiles/fundstrace-archive'
shutil.copytree('/profile',profile)
config=profile/'cordis.patch.yml'
base,marker,removed=config.read_text().partition('    # The official one-shot entry.')
if not marker or 'headless-runner' not in removed or base.count('contextWindow: 16384')!=1:
    raise ValueError('profile mismatch')
config.write_text(base.replace('contextWindow: 16384','contextWindow: 32768')+
                  "    - id: archive-driver\n      name: 'file:///archive.mjs'\n")
os.chdir(home)
secret=secrets.token_hex(32)


class Bridge(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def do_POST(self):
        if (self.headers.get_all('Authorization')!=['Bearer '+secret] or
            self.path not in ('/driver','/mcp','/v1/chat/completions') or
            self.headers.get('Transfer-Encoding') or len(self.headers.get_all('Content-Length',[]))!=1):
            self.send_error(403)
            return
        size=int(self.headers['Content-Length'])
        if size<1 or size>131072:
            self.send_error(413)
            return
        body=self.rfile.read(size)
        if len(body)!=size:
            self.send_error(400)
            return
        print(json.dumps(dict(path=self.path,body=body.decode(),
                    versions=self.headers.get_all('MCP-Protocol-Version',[]))),flush=True)
        started=False
        while True:
            data=sys.stdin.readline(40<<20)
            if not data or not data.endswith('\n'):
                self.close_connection=True
                return
            reply=json.loads(data)
            chunk=reply['body'].encode()
            partial=reply.get('partial',False)
            if started or partial:
                if self.path!='/v1/chat/completions' or reply['status']!=200 or reply['mime']!='text/event-stream':
                    self.close_connection=True
                    return
            if not started:
                self.send_response(reply['status'])
                self.send_header('Content-Type',reply['mime'])
                if partial:
                    self.close_connection=True
                    self.send_header('Connection','close')
                else:
                    self.send_header('Content-Length',str(len(chunk)))
                self.end_headers()
                started=True
            self.wfile.write(chunk)
            self.wfile.flush()
            if not partial:
                return



server=HTTPServer(('127.0.0.1',0),Bridge)
threading.Thread(target=server.serve_forever,daemon=True).start()
env=dict(PATH='/bin',HOME=str(home),DSH_HOME=str(home),DSH_TELEMETRY_DISABLED='1',
         FUNDS_TRACE_REVIEW_GATE=str(server.server_port),FUNDS_TRACE_REVIEW_KEY=secret,
         FUNDS_TRACE_REVIEW_MS='240000',LANG='C.UTF-8',TMPDIR='/tmp')
p=subprocess.run(['/bin/node','/stage/node_modules/@deepseek-ai/dsh/lib/bin.js','--profile','fundstrace-archive'],
                 capture_output=True,env=env,stdin=subprocess.DEVNULL,timeout=3600)
# Only synthetic runner counts or a bounded startup diagnostic on failure.
try:
    result=json.loads(p.stdout)
    if set(result)!={'turns','sessions'}:
        result=None
except (ValueError,TypeError):
    result=None
print(json.dumps(dict(exit=p.returncode,result=result,
      diagnostic=p.stderr.decode(errors='replace').replace(secret,'[redacted]')[-1200:])),flush=True)
