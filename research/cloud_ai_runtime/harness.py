"""Authenticated synthetic DSH gate. CLI has a private loopback and temporary home."""
import functools
from pathlib import Path
import select
import subprocess
import time
from worker import check,decode,encode,sha,stage,QWEN,CLOCK

PROFILE=Path('desktop/review-runtime/profile')
TOOL='read_source_witness'
NAME='mcp__fundstrace__'+TOOL
SCHEMA=dict(type='object',properties=dict(page=dict(type='string',enum=['R1'])),
            required=['page'],additionalProperties=False)
DESC='Read original synthetic source page R1. Return its exact source facts.'
DEF=dict(name=TOOL,description=DESC,inputSchema=SCHEMA)
WIRE_TOOL=dict(type='function',function=dict(name=NAME,description=DESC,parameters=SCHEMA))
VERSIONS=('2025-11-25','2025-06-18','2025-03-26','2024-11-05')


@functools.lru_cache
def inventory(root):
    node=root/'node-v24.22.3-linux-x64/bin/node'
    dsh=Path((root/'dsh.path').read_text()).resolve()
    check(dsh.parent==root and dsh.name.startswith('fundstrace-harness-stage-'),'stage location')
    for file,pin in [(node,'a7ec1b37e6ff9d187e4198c5b6df9a4eb1c74dd31804fb3bac55cc4ceca1ac01'),
                     (dsh/'manifest.json','ec7a6f6499262e10e5b0358bb5e3d44a60c9ba446a55ef6e723e06967271bd17'),
                     (PROFILE/'package.json','547727d08919678c2b42adec0e3d7a591d0243797a90b6085a636e9ca252c10a'),
                     (PROFILE/'cordis.patch.yml','5b8c35bcf982b24f80ce01749eb996fe2865ee8f5fb7d4cf5fd9eb23a2662426')]:
        stage.verify(file,file.stat().st_size,pin)
    files=decode((dsh/'manifest.json').read_bytes())['files']
    seen=set()
    for p in dsh.rglob('*'):
        check(not p.is_symlink(),'stage link')
        if p.is_dir() or p==dsh/'manifest.json':
            continue
        k=p.relative_to(dsh).as_posix()
        check(p.is_file() and k in files and sha(p.read_bytes())==files[k],'stage mismatch')
        seen.add(k)
    check(seen==set(files),'missing stage files')
    return node,dsh


def box(root):
    node,dsh=inventory(root)
    return ['/usr/bin/bwrap','--unshare-all','--die-with-parent','--clearenv',
            '--ro-bind','/usr','/usr','--symlink','usr/lib','/lib','--symlink','usr/lib64','/lib64',
            '--proc','/proc','--dev','/dev','--tmpfs','/tmp','--ro-bind',node,'/bin/node',
            '--ro-bind',dsh,'/stage','--ro-bind',PROFILE.resolve(),'/profile',
            '--ro-bind',Path(__file__).resolve().with_name('cli_box.py'),'/bridge.py',
            '--chdir','/tmp','/usr/bin/python3','-IB','/bridge.py']


def terminal(raw):
    done=False
    finish=None
    ident=cid=None
    text=name=args=''
    tokens=None
    named=False
    for line in raw.splitlines():
        if not line or line==':':
            continue
        check(not done and line.startswith('data:'),'sse')
        data=line[5:].strip()
        if data=='[DONE]':
            done=True
            continue
        x=decode(data)
        if 'model' in x:
            check(x['model']==QWEN,'foreign model')
            named=True
        if 'id' in x:
            check(isinstance(x['id'],str) and ident in (None,x['id']),'stream ID')
            ident=x['id']
        if x.get('usage'):
            tokens=x['usage']
        if not x['choices'] and finish and tokens:
            continue
        check(len(x['choices'])==1 and finish is None,'choice count')
        c=x['choices'][0]
        d=c['delta']
        check(c['index']==0 and d.get('role','assistant')=='assistant' and not d.get('reasoning_content')
              and d.keys()<={'role','content','tool_calls','reasoning_content'},'unexpected delta')
        text+=d.get('content') or ''
        if 'tool_calls' in d:
            calls=d['tool_calls']
            check(len(calls)==1 and type(calls[0]['index']) is int and calls[0]['index']==0,'parallel calls')
            part=calls[0]
            if 'id' in part:
                check(cid in (None,part['id']),'conflicting call IDs')
                cid=part['id']
            check(part.get('type','function')=='function' and part.keys()<={'index','id','type','function'}
                  and part['function'].keys()<={'name','arguments'},'tool fragment')
            name+=part['function'].get('name','')
            args+=part['function'].get('arguments','')
        finish=c.get('finish_reason')
    check(done and named and tokens and finish in ('stop','tool_calls'),'incomplete')
    if finish=='stop':
        check(not (name or args or cid) and text.strip(),'mixed or empty answer')
        return text,None,tokens
    check(not text.strip() and cid and name==NAME and decode(args)=={'page':'R1'},'unapproved call')
    return '',dict(id=cid,type='function',function=dict(name=name,arguments=encode(decode(args)))),tokens


class Gate:
    def __init__(self,prompt,source=None,options=None,front=False,active=lambda:True,final_schema=None):
        self.final_schema=final_schema
        self.prompt=prompt
        self.source=source
        self.options=options
        self.front=front
        self.active=active
        self.version=None
        self.pending=None
        self.delivered=False
        self.answer=None
        self.events=[]
        self.methods=[]
        self.tools=[]
        self.exchange=[]
        self.first_ns=None
        self.history=[]

    def mcp(self,x,headers):
        start=CLOCK()
        check(self.active() and x.get('jsonrpc')=='2.0' and self.answer is None,'inactive MCP')
        m=x['method']
        p=x.get('params',{})
        self.methods.append(m)
        reply=dict(jsonrpc='2.0',id=x.get('id'))
        if m=='server/discover' and not self.version:
            return 200,encode(dict(**reply,error=dict(code=-32601,message='Method not found')))
        if m=='initialize' and not self.version:
            check(p['protocolVersion'] in VERSIONS,'MCP version')
            self.version=p['protocolVersion']
            res=dict(protocolVersion=self.version,capabilities=dict(tools=dict(listChanged=False)),
                     serverInfo=dict(name='fundstrace',version='1'))
        else:
            check(self.version and headers==[self.version],'MCP headers')
            if m=='notifications/initialized' and 'id' not in x:
                return 202,''
            if m=='tools/list':
                res=dict(tools=[DEF] if self.source else [])
            elif m=='ping':
                res={}
            else:
                check(m=='tools/call' and self.pending and self.source and not self.delivered
                      and p.keys()<={'name','arguments','_meta'} and p['name']==TOOL
                      and p['arguments']=={'page':'R1'},'unauthorized tool')
                self.delivered=True
                self.history.extend([dict(role='assistant',content=None,tool_calls=[self.pending]),
                                     dict(role='tool',content=self.source,tool_call_id=self.pending['id'])])
                res=dict(content=[dict(type='text',text=self.source)],isError=False)
                self.tools.append(dict(name=TOOL,call_sha256=sha(encode(self.pending).encode()),
                    facts_sha256=sha(self.source.encode()),tool_ms=(CLOCK()-start)/1e6))
        return 200,encode(dict(**reply,result=res))

    def chat(self,body,ask):
        check(self.active() and self.answer is None and (not self.pending or self.delivered),'inactive turn')
        x=decode(body)
        opening=x['messages'][0]
        check(opening in [dict(role='user',content=self.prompt),
                          dict(role='user',content=[dict(type='text',text=self.prompt)])],'prompt mismatch')
        expected=dict(model=QWEN,stream=True,store=False,max_tokens=256,
                      messages=[opening,*self.history],stream_options={'include_usage':True})
        if self.source:
            expected['tools']=[WIRE_TOOL]
        check(x==expected,'unapproved DSH wire')
        x['messages'][0]=dict(role='user',content=self.prompt)
        x.update(temperature=0,seed=20261122,cache_prompt=False,chat_template_kwargs={'enable_thinking':False})
        withdrawn=bool(self.delivered and self.final_schema is not None)
        if withdrawn:
            # Verify the original CLI request first, then remove the exhausted
            # catalog for the one tool-free final turn. No history is removed.
            check(self.source and self.pending and len(self.history)==2 and not self.front,'bad withdrawal')
            del x['tools']
            x['json_schema']=self.final_schema
        elif self.source:
            x['parallel_tool_calls']=False
        if self.options:
            x['json_schema']=dict(type='object',properties=dict(choice=dict(type='string',enum=self.options)),
                                  required=['choice'],additionalProperties=False)
        # Preserve exact transmitted bytes. In a separate comparison digest
        # replace just the server-assigned correlation id, after MCP validation.
        compared=decode(encode(x))
        if self.delivered:
            compared['messages'][1]['tool_calls'][0]['id']='turn-1'
            compared['messages'][2]['tool_call_id']='turn-1'
        resp=ask(encode(x))
        if self.first_ns is None and resp.get('first_ms'):
            self.first_ns=resp['start_ns']+int(min(resp['first_ms'].values())*1e6)
        check(self.active(),'revoked on return')
        text,call,usage=terminal(resp['raw'])
        self.events.append(dict(native=sha(body.encode()),withdrawn=withdrawn,comparison=sha(encode(compared).encode()),usage=usage,**{k:v for k,v in resp.items() if k not in ('raw','answer','usage')}))
        check(usage['prompt_tokens']+x['max_tokens'] <= (32768 if self.front else 16384),'context')
        if call:
            check(self.source and not self.pending,'unexpected tool')
            self.pending=call
        else:
            check(not self.source or self.delivered,'missing source')
            self.answer=text.strip()
        return resp['raw']

    def run(self,root,ask,seconds=360):
        check(self.active(),'withdrawn before CLI launch')
        cmd=box(root)
        start=CLOCK()
        proc=subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=subprocess.PIPE,env={})
        try:
            def send(obj):
                proc.stdin.write(encode(obj).encode()+b'\n')
                proc.stdin.flush()
            send(dict(prompt=self.prompt,front=self.front,ms=seconds*1000))
            while True:
                left=seconds-(CLOCK()-start)/1e9
                check(left>0 and self.active() and select.select([proc.stdout],[],[],left)[0],'CLI timeout')
                line=proc.stdout.readline(20<<20)
                check(line,'CLI EOF')
                msg=decode(line)
                if 'exit' in msg:
                    check(msg['exit']==0 and proc.wait(timeout=5)==0,'CLI failed')
                    check(self.active() and self.answer and self.answer==msg['answer'],'terminal mismatch')
                    check((0 if not self.delivered else 1)==len(self.tools),'tool count')
                    return dict(answer=self.answer,ms=(CLOCK()-start)/1e6,events=self.events,
                                tools=self.tools,exchange=self.exchange,first_upstream_ms=(self.first_ns-start)/1e6 if self.first_ns else None,
                                methods=self.methods,delivered=self.delivered)
                start_request=CLOCK()
                if msg['path']=='/mcp':
                    status,body=self.mcp(decode(msg['body']),msg['versions'])
                    mime='application/json'
                else:
                    check(msg['path']=='/v1/chat/completions','unknown route')
                    status,body,mime=200,self.chat(msg['body'],ask),'text/event-stream'
                check(self.active(),'revoked before delivery')
                check((CLOCK()-start)/1e9 < seconds,'CLI deadline')
                send(dict(status=status,mime=mime,body=body))
                self.exchange.append(dict(path=msg['path'],elapsed_ms=(CLOCK()-start_request)/1e6))
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            proc.stdin.close()
            proc.stdout.close()
            if not self.active():
                self.answer=None
                self.history.clear()
                self.pending=None
