"""A minimal writer of synthetic text PDFs: placed strings, rules and images, nothing embedded.

Text uses the predefined GB1 encoding, so a reader maps every character without a font
file. Coordinates run from the top left corner in points.
"""
import zlib


def width(text, size):
    """The advance of a string: CJK glyphs are one em, the rest half an em."""
    return sum(size if ord(char) > 0x7F else size / 2 for char in text)


class Page:
    def __init__(self, size=(842, 595), rotate=0):
        self.size, self.rotate, self.ops, self.field = size, rotate, [], None

    def text(self, x, y, value, size=9, *, align="left", mode=0, matrix=(1, 0, 0, 1), font="F1"):
        """Write one string whose baseline is ``y`` points under the top edge."""
        if align == "right":
            x -= width(value, size)
        elif align == "center":
            x -= width(value, size) / 2
        if len(value) == 1 and ord(value) > 0x7F:
            value += " "  # Without a Chinese font PDFium drops a string of one character; the blank keeps it.
        a, b, c, d = matrix
        self.ops.append(f"BT /{font} {size} Tf {mode} Tr {a} {b} {c} {d} {x:.3f} {self.size[1] - y:.3f} Tm "
                        f"<{value.encode('utf-16-be').hex()}> Tj ET")
        return self

    def line(self, x0, y0, x1, y1, weight=0.5):
        height = self.size[1]
        self.ops.append(f"{weight} w {x0:.3f} {height - y0:.3f} m {x1:.3f} {height - y1:.3f} l S")
        return self

    def box(self, x0, y0, x1, y1):
        self.ops.append(f"0.5 w {x0:.3f} {self.size[1] - y1:.3f} {x1 - x0:.3f} {y1 - y0:.3f} re S")
        return self

    def image(self, x0=0, y0=0, x1=None, y1=None):
        """Paint a one-pixel picture over the rectangle: a scanned page without text."""
        x1, y1 = x1 or self.size[0], y1 or self.size[1]
        self.ops.append(f"q {x1 - x0:.3f} 0 0 {y1 - y0:.3f} {x0:.3f} {self.size[1] - y1:.3f} cm /Im Do Q")
        return self


def document(pages, *, encrypt=False, to_unicode=True):
    """The bytes of a PDF of ``pages``."""
    encoding = "UniGB-UCS2-H" if to_unicode else "Identity-H"
    objects = [
        "<</Type/Catalog/Pages 2 0 R>>",
        None,
        f"<</Type/Font/Subtype/Type0/BaseFont/STSong-Light/Encoding/{encoding}/DescendantFonts[4 0 R]>>",
        "<</Type/Font/Subtype/CIDFontType0/BaseFont/STSong-Light/CIDSystemInfo<</Registry(Adobe)/Ordering(GB1)"
        "/Supplement 4>>/DW 1000/W[1 95 500 814 939 500]/FontDescriptor 5 0 R>>",
        "<</Type/FontDescriptor/FontName/STSong-Light/Flags 6/FontBBox[-25 -254 1000 880]/ItalicAngle 0"
        "/Ascent 880/Descent -120/CapHeight 880/StemV 93>>",
        b"<</Type/XObject/Subtype/Image/Width 1/Height 1/ColorSpace/DeviceGray/BitsPerComponent 8/Length 1>>\n"
        b"stream\n\x80\nendstream",
    ]
    kids = []
    for page in pages:
        stream = zlib.compress("\n".join(page.ops).encode("ascii"))
        objects.append(b"<</Length %d/Filter/FlateDecode>>\nstream\n" % len(stream) + stream + b"\nendstream")
        rotate = f"/Rotate {page.rotate}" if page.rotate else ""
        contents, notes = len(objects), ""
        if page.field is not None:
            # A form field whose value is not part of the page's own text.
            objects.append(f"<</Type/Annot/Subtype/Widget/FT/Tx/T(value)/V({page.field})/Rect[20 20 120 40]>>")
            notes = f"/Annots[{len(objects)} 0 R]"
        objects.append(f"<</Type/Page/Parent 2 0 R/MediaBox[0 0 {page.size[0]} {page.size[1]}]{rotate}{notes}"
                       f"/Resources<</Font<</F1 3 0 R>>/XObject<</Im 6 0 R>>>>/Contents {contents} 0 R>>")
        kids.append(f"{len(objects)} 0 R")
    objects[1] = f"<</Type/Pages/Count {len(kids)}/Kids[{' '.join(kids)}]>>"
    body, offsets = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n"), []
    trailer = ""
    if encrypt:
        # A standard handler whose user password is not the empty string.
        objects.append(f"<</Filter/Standard/V 1/R 2/Length 40/P -4/O<{'11' * 32}>/U<{'22' * 32}>>>")
        trailer = f"/Encrypt {len(objects)} 0 R/ID[<{'33' * 16}><{'33' * 16}>]"
    for number, item in enumerate(objects, 1):
        offsets.append(len(body))
        body += b"%d 0 obj\n" % number + (item if isinstance(item, bytes) else item.encode("ascii")) + b"\nendobj\n"
    start = len(body)
    body += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    body += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    body += f"trailer\n<</Size {len(objects) + 1}/Root 1 0 R{trailer}>>\nstartxref\n{start}\n%%EOF\n".encode("ascii")
    return bytes(body)
