"""Recheck staged weights and native releases against public immutable revisions."""
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
from urllib.parse import urlparse

from harness import inventory
from worker import check,decode,stage,sha,verify_server


def public(root,name,url,download):
    file=root/'upstream/public-pins'/name
    if not file.exists() and download:
        check(urlparse(url).hostname in ('huggingface.co','api.github.com','nodejs.org'),'publisher')
        file.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
        resp=subprocess.check_output(['curl','-q','-fsSL','--proto','=https','--proto-redir','=https',
                                      '--max-filesize','4194304','--max-time','35',url])
        with file.open('xb') as f:
            f.write(resp)
    check(file.stat().st_size<=4194304 and not file.is_symlink(),'invalid metadata')
    return file.read_bytes()


def blob(data,entry):
    check(len(data)==entry['size'] and hashlib.sha1(b'blob '+str(len(data)).encode()+b'\0'+data).hexdigest()
          ==entry['blobId'],'published Git blob')
    return sha(data)


def metadata(path):
    # Parse only the GGUF v3 header of a hash-verified file. No token strings,
    # templates, embedded examples or weights are copied into the receipt.
    fmt={0:'B',1:'b',2:'H',3:'h',4:'I',5:'i',6:'f',7:'?',10:'Q',11:'q',12:'d'}
    out={}
    with path.open('rb') as f:
        def read(shape):
            n=struct.calcsize('<'+shape)
            return struct.unpack('<'+shape,f.read(n))
        def value(t,keep):
            if t==8:
                n,=read('Q')
                check(n<64<<20,'GGUF string size')
                if keep:
                    return f.read(n).decode()
                f.seek(n,1)
            elif t==9:
                subtype,n=read('IQ')
                check(n<32<<20 and subtype!=9,'GGUF array')
                if subtype in fmt:
                    f.seek(struct.calcsize('<'+fmt[subtype])*n,1)
                else:
                    for _ in range(n):
                        value(subtype,False)
            else:
                return read(fmt[t])[0]
        check(f.read(4)==b'GGUF','file type')
        v,tensors,fields=read('IQQ')
        check(v==3 and 0<fields<10000 and tensors>0,'GGUF version')
        out.update(gguf=v,tensors=tensors)
        names=set()
        for _ in range(fields):
            key=value(8,True)
            check(key not in names,'repeated metadata')
            names.add(key)
            useful=key in ('general.architecture','general.file_type','general.quantization_version') or key.endswith(
                ('.context_length','.embedding_length','.decision.type','.block_count',
                 '.full_attention_interval','.attention.head_count','.attention.head_count_kv',
                 '.attention.key_length','.attention.value_length','.ssm.state_size','.ssm.inner_size'))
            type_id,=read('I')
            item=value(type_id,useful)
            if useful and item is not None:
                out[key]=item
        check('general.architecture' in out and f.tell()<path.stat().st_size,'header only')
    return out


def audit(root,download=False):
    check(root.is_absolute() and not root.is_relative_to(Path.cwd()),'external scratch')
    report={'manifest':stage.PIN,'models':{}}
    for item in stage.manifest():
        role=item['id']
        url=next(s['url'] for s in item['sources'] if s['id']=='huggingface')
        parsed=urlparse(url)
        _,user,repo,op,rev,file=parsed.path.split('/')
        check(parsed.hostname=='huggingface.co' and op=='resolve' and len(rev)==40,'pinned URL')
        name=user+'/'+repo
        api=f'https://huggingface.co/api/models/{name}/revision/{rev}?blobs=true'
        data=decode(public(root,role+'.json',api,download))
        check(data['id']==name and rev==data['sha'],'publisher revision')
        listing={s['rfilename']:s for s in data['siblings']}
        expected=listing[file]['lfs']
        check(expected['sha256']==item['sha256'] and expected['size']==item['bytes']
              ==listing[file]['size'],'publisher metadata')
        path=root/(role+'.gguf')
        stage.verify(path,item['bytes'],item['sha256'])
        prefix=f'https://huggingface.co/{name}/raw/{rev}/'
        receipt=dict(revision=rev,publisher=name,file=file,bytes=item['bytes'],sha256=item['sha256'],
                     metadata=metadata(path),source=api,
                     readme_sha256=blob(public(root,role+'.md',prefix+'README.md',download),listing['README.md']))
        card=data['cardData']
        if role=='d1-2b':
            check((card['license'],card['license_name'],card['license_link'])==('other','lfm1.0','LICENSE'),
                  'Liquid terms')
            receipt.update(license=card['license_name'],license_url=prefix+'LICENSE',
                license_sha256=blob(public(root,'d1.LICENSE',prefix+'LICENSE',download),listing['LICENSE']))
        else:
            check(card['license']=='apache-2.0','license declaration')
            receipt['license']=card['license']
        report['models'][role]=receipt
    release='https://api.github.com/repos/ggml-org/llama.cpp/releases/tags/b12548'
    data=decode(public(root,'b12548.json',release,download))
    tag='b12548'
    _,size,digest,commit=stage.RELEASES[tag]
    asset=next(a for a in data['assets'] if a['name']=='llama-b12548-bin-ubuntu-x64.tar.gz')
    check(data['tag_name']==tag and data['target_commitish']==commit and asset['size']==size
          and asset['digest']=='sha256:'+digest,'release')
    exe=verify_server(root)
    report['server']=dict(source=release,revision=commit,asset=asset['name'],bytes=size,sha256=digest,
                          exe_bytes=exe.stat().st_size,exe_sha256=sha(exe.read_bytes()))
    node,folder=inventory(root)
    host=decode((folder/'manifest.json').read_bytes())
    source='https://nodejs.org/dist/v24.22.3/SHASUMS256.txt'
    listed=public(root,'SHA256SUMS',source,download).decode().splitlines()
    nd=next(line.split()[0] for line in listed if line.split()[-1]=='node-v24.22.3-linux-x64.tar.xz')
    stage.verify(root/'node.tar.xz',32064292,nd)
    lock=Path('desktop/harness/runtime/package-lock.json').read_bytes()
    packages=decode(lock)['packages']
    main=packages['node_modules/@deepseek-ai/dsh']
    check(sha(lock)==host['lockSha256'] and main['version']=='0.2.3-alpha.4' and main['license']=='MIT','CLI pin')
    for package,v in host['packages'].items():
        check(v['integrity']==packages[package]['integrity'],'npm integrity')
    report['cli']=dict(target=host['target'],node=host['node'],npm=host['npm'],node_distribution_sha=nd,
        node_source=source,node_sha=sha(node.read_bytes()),package_version=main['version'],
        license=main['license'],lock_sha=sha(lock),files=len(host['files']),packages=len(host['packages']),
        manifest=sha((folder/'manifest.json').read_bytes()))
    return report


if __name__=='__main__':
    print(json.dumps(audit(Path(sys.argv[1]).resolve(),sys.argv[2:]==['--download']),indent=2,allow_nan=False))
