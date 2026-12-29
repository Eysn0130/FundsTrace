"""Stage the reviewed Linux DSH installation outside Git, using Cloud's npm proxy."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import stage

root = Path(sys.argv[1]).resolve()
if root.is_relative_to(Path.cwd()):
    raise ValueError('external stage only')
node = root / 'node-v24.22.3-linux-x64/bin/node'
stage.verify(node, node.stat().st_size, 'a7ec1b37e6ff9d187e4198c5b6df9a4eb1c74dd31804fb3bac55cc4ceca1ac01')
source = Path('desktop/harness/runtime').resolve()
# The reviewed installer removes the VM's mandatory npm proxy from the
# subprocess environment. Restore only network setup during lockfile install.
with tempfile.TemporaryDirectory(dir=root) as tmp:
    for name in ('package.json','package-lock.json','reviewed.json'):
        (Path(tmp)/name).write_bytes((source/name).read_bytes())
    script = (source/'stage.py').read_text()
    original = '("SystemRoot", "WINDIR", "ComSpec")'
    if script.count(original) != 1:
        raise ValueError('installer changed')
    script = script.replace(original, '("HTTPS_PROXY","HTTP_PROXY","NODE_EXTRA_CA_CERTS","SSL_CERT_FILE")')
    (Path(tmp)/'stage.py').write_text(script)
    path = subprocess.check_output([sys.executable,'-B','stage.py','--node',node,
                                    '--target','linux-x64-glibc'], cwd=tmp,
                                   env={**os.environ,'TMPDIR':str(root)}, text=True).strip()
    print(path)
    (root/'dsh.path').write_text(path)
