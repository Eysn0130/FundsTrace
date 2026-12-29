"""Compare full G6 models, hit owners, text bounds, paths and raw pixels."""
import io
import json
import base64
import math
from pathlib import Path
import sys

from PIL import Image, ImageChops


def read(prefix, i, kind="visual"):
    data=json.loads(Path(f'{prefix}{i}.{kind}').read_text())
    raw=base64.b64decode(data.pop('png').split(',',1)[1])
    return data,Image.open(io.BytesIO(raw)).convert('RGBA')


def compare(a,b,i):
    left,right=[json.loads(Path(f'{prefix}{i}.json').read_text()) for prefix in (a,b)]
    x,p=read(a,i)
    y,q=read(b,i)
    assert p.size==q.size
    diff=ImageChops.difference(p,q)
    changed=sum(c for c,v in diff.getcolors(1<<24) if any(v))
    regions={}
    for row in x['labels']+x['bodies']:
        r=[v*x['ratio'] for v in row['box']]
        box=[math.floor(r[0]),math.floor(r[1]),math.ceil(r[2]),math.ceil(r[3])]
        extrema=diff.crop(box).getextrema()
        peak=max(hi for _,hi in extrema)
        if peak:
            regions[row['kind']+' '+row['id']]=peak
    diagnostic={}
    if all(Path(f'{prefix}{i}.repaint').is_file() for prefix in (a,b)):
        clean_a,u=read(a,i,'repaint')
        clean_b,v=read(b,i,'repaint')
        def changes(im1,im2):
            delta=ImageChops.difference(im1,im2)
            return sum(c for c,r in delta.getcolors(1<<24) if any(r))
        diagnostic=dict(cleanChanges=changes(u,v),baseRepaint=changes(p,u),
                        candidateRepaint=changes(q,v),cleanFields=clean_a==clean_b)
    print(json.dumps(dict(add=i==0,**diagnostic,bounds=diff.getbbox(alpha_only=False),sameModels=left==right,fields={key:x[key]==y[key] for key in x},
                          changes=changed,extrema=diff.getextrema(),regions=regions,
                          hitIssues=[r['id'] for r in x['labels']+x['bodies'] if r['id']!=r.get('hit')
                                     and 0<sum(r['box'][::2])*.5*x['ratio']<p.width
                                     and 0<sum(r['box'][1::2])*.5*x['ratio']<p.height])))
    return left==right and x==y and not changed


if __name__=='__main__':
    outcomes=[compare(sys.argv[1],sys.argv[2],i) for i in range(2)]
    sys.exit(0 if all(outcomes) else 1)
