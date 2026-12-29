"""Run with Python 3.11+ from checkout root. Partial files survive interruptions."""
import concurrent.futures
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

PIN = '1b7f618708210a99dfe05e1b5369bb1119e71201f8d38149c7ac873d739195d9'
ARCHIVE = 'e98e27262d2406be5f0cd7681c7918ba143d1851feefc314dbbd9369aaf2dce4'
BLOCK = 64 << 20


RELEASES={
    'b12548':('llama.tar.gz',23009747,ARCHIVE,'f8caa5ea30b5775512906ae3b7ee53b21a7a6e1d'),
    'b13368':('b13368.tar.gz',24501903,'20bc773e5520fd593df1cd7f51d9845f4b7e565296fbda940db739727358ba83',
              '7b923e60af99239b876f33c192b736623ab573cf')
}


def verify(path, size, digest):
    if path.is_symlink() or path.stat().st_size != size:
        raise ValueError(f'bad file or length: {path.name}')
    with path.open('rb') as src:
        if hashlib.file_digest(src, 'sha256').hexdigest() != digest:
            raise ValueError(f'digest mismatch: {path.name}')


def fetch(root, name, size, digest, url):
    target = root / name
    if not target.exists():
        if shutil.disk_usage(root).free < 2 * size + (2 << 30):
            raise OSError('insufficient space')
        chunks = root / (name + '.blocks')
        chunks.mkdir(mode=0o700, exist_ok=True)
        if chunks.is_symlink():
            raise ValueError('unsafe directory')

        def block(start):
            end = min(size, start + BLOCK)
            file = chunks / str(start)
            if file.is_symlink():
                raise ValueError('unsafe file')
            if not file.exists() or file.stat().st_size != end - start:
                with file.open('wb') as dst:
                    subprocess.run(['curl', '-q', '-fsSL', '--proto', '=https',
                                    '--retry', '4', '--max-time', '300',
                                    '--range', f'{start}-{end-1}',
                                    '--max-filesize', str(end-start), url],
                                   stdout=dst, check=True)
                if file.stat().st_size != end - start:
                    raise ValueError(f'incomplete block {start}')
            return file

        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            pieces = list(pool.map(block, range(0, size, BLOCK)))
        tmp = chunks / 'assembled'
        if tmp.is_symlink():
            raise ValueError('unsafe path')
        with tmp.open('wb') as dst:
            for piece in pieces:
                with piece.open('rb') as src:
                    shutil.copyfileobj(src, dst)
        verify(tmp, size, digest)
        tmp.rename(target)
        for piece in pieces:
            piece.unlink()
    verify(target, size, digest)
    print(name, size, digest, flush=True)


def manifest():
    data = Path('desktop/model-manifest.json').read_bytes()
    if hashlib.sha256(data).hexdigest() != PIN:
        raise ValueError('unrecognized manifest')
    return json.loads(data)['files']


if __name__ == '__main__':
    root = Path(sys.argv[1]).resolve()
    if root.is_relative_to(Path.cwd()):
        raise ValueError('external directory required')
    root.mkdir(mode=0o700, exist_ok=True)
    fetch(root, 'llama.tar.gz', 23009747, ARCHIVE,
          'https://github.com/ggml-org/llama.cpp/releases/download/b12548/llama-b12548-bin-ubuntu-x64.tar.gz')
    for item in manifest():
        fetch(root, item['id']+'.gguf', item['bytes'], item['sha256'],
              next(s['url'] for s in item['sources'] if s['id']=='huggingface'))
