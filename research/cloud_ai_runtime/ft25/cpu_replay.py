"""Verify the published CPU research snapshot. No model, compiler, network or write."""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys

P=Path(__file__).resolve().parents[1]
ROOT=P.parents[1]
STAMP='9bd1def8bef8ec55fcbe11ec1bb3828e84585b45'
CATALOG='0800669a23e3b2a3fa3293228ae02266e55ceef35f2e0e04ecd002e53aa5cd98'
ALIAS='5c68895fa797bc659a4736a881c5fe27b2963646e99015ba681c9fbadf926b83'
CHECKS='33f37cdea3caf074de89a98d023f42eb4cbb678f338508fe85d376208ab0840b'
ENV=dict(PATH=os.environ['PATH'],LC_ALL='C.UTF-8',GIT_NO_LAZY_FETCH='1',
         GIT_OPTIONAL_LOCKS='0',GIT_TERMINAL_PROMPT='0')


def check(value,reason):
    if not value:
        raise ValueError(reason)


def digest(data):
    return sha256(data).hexdigest()


def encode(data):
    return json.dumps(data,separators=(',',':'),sort_keys=True,allow_nan=False).encode()+b'\n'


def invoke(args,problem):
    result=subprocess.run(args,cwd=ROOT,stdin=subprocess.DEVNULL,capture_output=True,
                          env=ENV,timeout=120)
    check(result.returncode==0,problem)
    return result.stdout


def current(path,content):
    check(path.resolve()==path and path.is_relative_to(P) and path.is_file()
          and path.read_bytes()==content,'different_checkout')
    return digest(content)


def snapshot():
    """Compare every archived JSON and every reader and crate source to the pin."""
    check(re.fullmatch(r'[a-f0-9]{40}',STAMP),'revision')
    invoke(['git','merge-base','--is-ancestor',STAMP,'HEAD'],'history')
    tree=invoke(['git','ls-tree','-r','-z',STAMP,'--',P.relative_to(ROOT)],'catalog')
    names=[]
    for line in tree.split(b'\0'):
        if not line:
            continue
        descriptor,relative=line.split(b'\t',1)
        path=ROOT/relative.decode()
        if path.suffix not in ('.py','.rs','.toml','.lock','.mjs','.json'):
            continue
        mode,kind,ref=descriptor.split()
        check(kind==b'blob' and mode in (b'100644',b'100755'),'file_type')
        names.append((path,ref))
    result=subprocess.run(['git','cat-file','--batch'],cwd=ROOT,env=ENV,capture_output=True,
                          input=b''.join(v+b'\n' for _,v in names),timeout=120)
    check(result.returncode==0,'missing_history')
    data=result.stdout
    index=0
    files={}
    receipts={}
    for path,ref in names:
        start=data.index(b'\n',index)
        expected,kind,n=data[index:start].split()
        check(expected==ref and kind==b'blob','object')
        end=start+1+int(n)
        check(end<len(data) and data[end]==10,'incomplete_file')
        sha=current(path,data[start+1:end])
        files[path.relative_to(P).as_posix()]=sha
        if path.parent==P/'evidence':
            check(path.suffix=='.json','archive')
            receipts[path.stem]=sha
        index=end+1
    check(index==len(data) and len(files)==len(names) and receipts.get('ft25_interop_alias')==ALIAS,
          'inventory')
    catalog=digest(encode(files))
    check(catalog==CATALOG and len(files)==447 and len(receipts)==90,'catalog_digest')
    return dict(files=len(files),receipts=len(receipts),catalog=catalog),receipts


def artifact(name):
    check(re.fullmatch('[a-z0-9_]+',name),'name')
    return P/'evidence'/('ft25_'+name+'.json')


def get(name,receipts):
    file=artifact(name)
    raw=file.read_bytes()
    check(receipts[file.stem]==digest(raw),'receipt')
    return json.loads(raw),file,digest(raw)


def run(name,reader,*args):
    check(re.fullmatch('[a-z0-9_]+',reader),'reader')
    script=P/'ft25'/(reader+'.py')
    command=[sys.executable,'-BEs',script,*args]
    if reader=='relay_public':
        # The original V5 verifier imports these two application interfaces.
        # Check their prior pins before loading only the offline reader.
        for file,sha in (('relay','9f582e67a83b5c57cb4a4673670c8d0470715644e78f090c636f07b8f9421aee'),
                         ('models','f610590aae01c1b71bfe9add2d6ca3ae9d5f727241a6ff304ee96f8d1ab3173a')):
            path=ROOT/'app/services/knowledge'/(file+'.py')
            check(path.resolve()==path and digest(path.read_bytes())==sha,'relay_source')
        launcher=('import runpy,sys;from pathlib import Path;sys.argv=sys.argv[1:];'
                  'sys.path[:0]=[str(Path(sys.argv[0]).parent),str(Path.cwd())];'
                  'runpy.run_path(sys.argv[0],run_name="__main__")')
        command=[sys.executable,'-IB','-c',launcher,script,*args]
    return invoke(command,'reader_'+name)


def stored_attempts(record):
    rows=record['observations']
    prefix=record['unmatched']
    return dict(joined=len(rows),tool_results=sum(x['tools'] for x in rows),
                runtime_verified=[x['runtime']['verified'] for x in rows],
                business_verified=[x['business']['verified'] for x in rows],
                recorded_adoptions=[x['recorded_adoptions'] for x in rows],
                measured_financial_write=[x['measured_financial_write'] for x in rows],
                unmatched={k:prefix[k] for k in ('limit_bytes','observed_bytes','terminator_observed',
                    'eligible_for_speedup','verified','measured_financial_write')})


def observation(name,d):
    """Select already verified fields for the operator. Never merge studies."""
    def fields(row,names):
        return {key:row[key] for key in names.split()}

    if name in ('qcpu','qcpu_ms','ground'):
        check(d['adoption_authority'] is False and d['business_verified'] is None
              and d['qualified_for_deployment'] is False,'disposition')
        if name=='ground':
            names=('offered correct citations correct_per_min wall_ms cpu_s_per_correct '
                   'first_upstream_ms first_answer_ms verified_ms peak_tree_kib peak_anon_kib '
                   'max_events financial_writes')
        else:
            names=('offered complete failures unresolved source_consistent consistent_per_min '
                   'wall_ms cpu_s_per_consistent observed_adoptions measured_financial_write '
                   'seconds_per_settlement')
        return dict(**fields(d,'business_verified adoption_authority qualified_for_deployment'),
                    summary={k:fields(v,names) for k,v in d['summary'].items()})

    check(name in ('lanes_development','lanes_fresh','pin_development','pin_fresh'),'series')
    s=d['summary']
    source=fields(d['original'],'scale originals counts minor abstention_packets')
    check(set(source['counts'])==set(source['minor']) and
          all(type(v) is str and re.fullmatch('[0-9]{1,24}',v) for v in source['minor'].values()),
          'exact_amounts')
    keys=('offered completed timeouts both_correct both_correct_per_min cpu_s_per_both_correct '
          'host_verified_ms peak_tree_kib peak_anon_kib')
    names='both_visits_exact_vs_first_serial'
    if name.startswith('pin_'):
        names+=' confirmation_families confirmed_families'
    return dict(original=source,summary=dict(**fields(s,names),
                modes={k:fields(v,keys) for k,v in s['modes'].items()}))


def audit(receipts,peer=None):
    results={}
    observations={}
    binaries={}
    absent=[]

    def verify(name,reader,*args):
        check(name not in results,'duplicate')
        output=run(name,reader,*args)
        check(output.endswith(b'\n'),'unfinished_readback')
        results[name]=digest(output)

    for kind in ('batch','device','intake','deadline','lanes','qcpu','ground','pin'):
        key=kind+'_build'
        check('ft25_'+key in receipts,'missing_build')
        meta,path,sha=get(key,receipts)
        revision=meta['candidate']
        if kind in ('batch','device'):
            verify(key,'release_readback',kind,revision,path,sha)
        else:
            verify(key,key,'verify',revision,path,sha)
        a,b=meta['clean_runs']
        check(a['sha256']==b['sha256'],'pair')
        binaries[kind]=a['sha256']
    for name in ('vectors','relay'):
        verify(name,'vector_public' if name=='vectors' else 'relay_public','verify',artifact(name))
    for name,reader,kind in [('cohorts','lookup_readback','batch'),('intake','intake_compare','intake'),
                            ('deadline','deadline_compare','deadline')]:
        data,path,sha=get(name,receipts)
        extra=[receipts['ft25_deadline_build']] if name=='deadline' else []
        verify(name,reader,'verify',path,data['revision'],binaries[kind],*extra,sha)
    controls,path,sha=get('lanes_controls',receipts)
    verify('lanes_controls','lane_controls','verify',path,controls['config']['launch'],sha)
    for kind,reader in [('lanes','lane_verify'),('pin','pin_verify')]:
        for family in ('development','fresh'):
            key=kind+'_'+family
            if 'ft25_'+key not in receipts:
                check(kind=='pin','missing_control')
                absent.append(key)
                continue
            result,path,sha=get(key,receipts)
            _,commitment,freeze=get(key+'_frozen',receipts)
            verify(key,reader,path,sha,commitment,freeze,result['checkout'])
            observations[key]=observation(key,result)
    check(absent==['pin_fresh']
          and observations['pin_development']['summary']['confirmation_families']==[]
          and observations['pin_development']['summary']['confirmed_families'] is None,
          'confirmation')
    verify('first_failure','qcpu_first_failure')
    verify('launch_control','qcpu_clock')
    for kind in ('qcpu','qcpu_ms','ground'):
        check('ft25_'+kind in receipts,'missing_comparison')
        result,path,sha=get(kind,receipts)
        verify(kind,kind+'_verify',path,result['spec']['revision'],sha)
        observations[kind]=observation(kind,result)
    aliases,_,_=get('interop_alias',receipts)
    if peer is not None:
        verify('attempts','alias_readback',*peer)
        verify('mutations','alias_checks',*peer)
        check(results['attempts']==ALIAS and results['mutations']==CHECKS,'counterpart')
    return dict(clean_pair_identities=binaries,absent_from_snapshot=absent,readbacks=results,
                observations=observations,stored_attempts=stored_attempts(aliases),
                peer_readback='byte_equal' if peer else 'not_supplied')


def replay(args):
    check(not args or len(args)==3 and args[0]=='--peer','arguments')
    peer=tuple(Path(i).resolve() for i in args[1:]) if args else None
    info,receipts=snapshot()
    report=audit(receipts,peer)
    check(snapshot()==(info,receipts),'changed_during_readback')
    return dict(schema='ft25-cpu-public-replay/1',snapshot=STAMP,**info,**report,
                model_calls=0,adoption_authority=False)


if __name__=='__main__':
    try:
        sys.stdout.buffer.write(encode(replay(sys.argv[1:])))
    except (ValueError,KeyError,TypeError,OSError,IndexError,subprocess.SubprocessError) as exc:
        label=str(exc) if type(exc) is ValueError else ''
        if not re.fullmatch('[a-z][a-z0-9_]{1,62}',label):
            label='unverified'
        raise SystemExit('refused '+label) from None
