"""Run from repository root with an external directory."""
import hashlib, json, pathlib, subprocess, sys
root = pathlib.Path(sys.argv[1]).resolve()
assert not root.is_relative_to(pathlib.Path.cwd())
root.mkdir(mode=0o700, exist_ok=True)
manifest = pathlib.Path('desktop/model-manifest.json').read_bytes()
assert hashlib.sha256(manifest).hexdigest() == '1b7f618708210a99dfe05e1b5369bb1119e71201f8d38149c7ac873d739195d9'

def fetch(name, size, digest, url):
    target = root / name
    part = root / (name + '.partial')
    if not target.exists():
        subprocess.run(['curl','-fsSL','--proto','=https','--retry','3','--max-filesize',str(size),'-o',part,url],check=True)
    file = target if target.exists() else part
    print(name,file.stat().st_size,flush=True)
    if file.stat().st_size != size or hashlib.file_digest(file.open('rb'),'sha256').hexdigest()!=digest:
        raise ValueError(name)
    if file == part:
        part.rename(target)
    print(name,digest,flush=True)

if __name__ == '__main__':
    fetch('llama.tar.gz',23009747,'e98e27262d2406be5f0cd7681c7918ba143d1851feefc314dbbd9369aaf2dce4',
          'https://github.com/ggml-org/llama.cpp/releases/download/b12548/llama-b12548-bin-ubuntu-x64.tar.gz')
    for item in json.loads(manifest)['files']:
        fetch(item['id']+'.gguf',item['bytes'],item['sha256'],next(s['url'] for s in item['sources'] if s['id']=='huggingface'))
