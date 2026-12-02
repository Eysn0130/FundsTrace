"""Extract only an unchanged, full-page PDF image's approved rectangle over stdio."""
from io import BytesIO
import sys

READER_PYPDF_VERSION = "6.21.4"

def read_cell(payload, page_number, size, box):
    from PIL import Image
    from pypdf import PdfReader, __version__
    if __version__ != READER_PYPDF_VERSION:
        raise ValueError("PDF reader version mismatch")
    rd=PdfReader(BytesIO(payload),strict=True)
    if rd.is_encrypted or not 1<=page_number<=min(100,len(rd.pages)): raise ValueError()
    page=rd.pages[page_number-1]
    if page.rotation or page.get('/Annots') or page.get('/UserUnit',1)!=1 or page.cropbox!=page.mediabox:raise ValueError()
    x0,y0,x1,y1=map(float,page.mediabox)
    if (x0,y0)!=(0,0):raise ValueError()
    # A single opaque image covers the entire page in its native orientation.
    ops=[(tuple(args),op) for args,op in page.get_contents().operations]
    if (len(ops)!=4 or [op for _,op in ops]!=[b'q',b'cm',b'Do',b'Q']
            or tuple(map(float,ops[1][0]))!=(x1,0,0,y1,0,0) or len(ops[2][0])!=1):raise ValueError()
    resources=page['/Resources']['/XObject']
    obj=resources[ops[2][0][0]]
    if (obj.get('/Subtype')!='/Image' or obj.get('/SMask') or obj.get('/Mask') or obj.get('/Decode')
        or obj.get('/ImageMask') or obj.get('/Alternates') or obj.get('/OC') or obj.get('/Interpolate')
        or obj.get('/BitsPerComponent')!=8 or obj.get('/ColorSpace')!='/DeviceRGB'
        or (obj.get('/Width'),obj.get('/Height'))!=size or size[0]*size[1]>16000000
        or x1*size[1]!=y1*size[0] or obj.get('/Filter') not in ('/FlateDecode','/DCTDecode',None)):
        raise ValueError()
    a,b,c,d=box
    if not(0<=a<c<=size[0] and 0<=b<d<=size[1] and (c-a)*(d-b)<=1000000):raise ValueError()
    if obj.get('/Filter')=='/DCTDecode':
        image=Image.open(BytesIO(obj.get_data()))
        if image.mode!='RGB' or image.size!=size:raise ValueError()
    else:
        decoded=obj.get_data()
        if len(decoded)!=3*size[0]*size[1]:raise ValueError()
        image=Image.frombytes('RGB',size,decoded)
    cell=image.crop(box)
    output=BytesIO();cell.save(output,format='PNG')
    if output.tell()>45000:raise ValueError()
    return output.getvalue()

if __name__=='__main__':
    try:
        page=int(sys.argv[1]);size=tuple(map(int,sys.argv[2:4]));box=tuple(map(int,sys.argv[4:8]))
        raw=sys.stdin.buffer.read(32*1024*1024+1)
        if len(raw)>32*1024*1024:raise ValueError()
        sys.stdout.buffer.write(read_cell(raw,page,size,box))
    except Exception: sys.exit(2)
