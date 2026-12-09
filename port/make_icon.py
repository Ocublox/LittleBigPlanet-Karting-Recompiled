"""Build port/app.ico (32-bit, 256/48/32/16 px) from port/app_icon.png.

    py make_icon.py [app_icon.png] [app.ico]

Standard library only (no Pillow): decodes 8-bit palette or RGB/RGBA PNGs,
box-filters each size, and writes BMP-format icon entries.
"""
import os
import struct
import sys
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
src = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "app_icon.png")
dst = sys.argv[2] if len(sys.argv) > 2 else os.path.join(HERE, "app.ico")


def read_png(path):
    d = open(path, "rb").read()
    assert d[:8] == b"\x89PNG\r\n\x1a\n"
    i, idat, pal, trns = 8, b"", None, b""
    while i < len(d):
        n, t = struct.unpack(">I4s", d[i:i + 8])
        body = d[i + 8:i + 8 + n]
        if t == b"IHDR":
            w, h, depth, ctype, _c, _f, interlace = struct.unpack(">IIBBBBB", body)
        elif t == b"PLTE":
            pal = [tuple(body[k:k + 3]) for k in range(0, len(body), 3)]
        elif t == b"tRNS":
            trns = body
        elif t == b"IDAT":
            idat += body
        i += 12 + n
    assert depth == 8 and interlace == 0, "8-bit non-interlaced PNG expected"
    ch = {3: 1, 2: 3, 6: 4}[ctype]
    raw = zlib.decompress(idat)
    stride = w * ch
    rows, prev = [], bytearray(stride)
    p = 0
    for _ in range(h):
        f = raw[p]; line = bytearray(raw[p + 1:p + 1 + stride]); p += 1 + stride
        for x in range(stride):
            a = line[x - ch] if x >= ch else 0
            b = prev[x]
            c = prev[x - ch] if x >= ch else 0
            if f == 1: line[x] = (line[x] + a) & 255
            elif f == 2: line[x] = (line[x] + b) & 255
            elif f == 3: line[x] = (line[x] + ((a + b) >> 1)) & 255
            elif f == 4:
                pp = a + b - c; pa, pb, pc = abs(pp - a), abs(pp - b), abs(pp - c)
                line[x] = (line[x] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        rows.append(line); prev = line
    px = []
    for line in rows:
        r = []
        for x in range(w):
            if ctype == 3:
                k = line[x]; rgb = pal[k]; al = trns[k] if k < len(trns) else 255
                r.append((rgb[0], rgb[1], rgb[2], al))
            elif ctype == 2:
                r.append((line[3 * x], line[3 * x + 1], line[3 * x + 2], 255))
            else:
                r.append(tuple(line[4 * x:4 * x + 4]))
        px.append(r)
    return w, h, px


def resize(px, w, h, n):
    out = []
    for y in range(n):
        y0, y1 = y * h // n, max(y * h // n + 1, (y + 1) * h // n)
        row = []
        for x in range(n):
            x0, x1 = x * w // n, max(x * w // n + 1, (x + 1) * w // n)
            acc = [0, 0, 0, 0]; cnt = 0
            for yy in range(y0, y1):
                for xx in range(x0, x1):
                    q = px[yy][xx]; a = q[3]
                    acc[0] += q[0] * a; acc[1] += q[1] * a; acc[2] += q[2] * a; acc[3] += a; cnt += 1
            al = acc[3]
            row.append((acc[0] // al, acc[1] // al, acc[2] // al, al // cnt) if al else (0, 0, 0, 0))
        out.append(row)
    return out


def bmp_entry(px, n):
    hdr = struct.pack("<IiiHHIIiiII", 40, n, n * 2, 1, 32, 0, n * n * 4, 0, 0, 0, 0)
    body = bytearray()
    for y in range(n - 1, -1, -1):                      # bottom-up BGRA
        for r, g, b, a in px[y]:
            body += bytes((b, g, r, a))
    mask_row = ((n + 31) // 32) * 4                     # AND mask, all opaque (alpha rules)
    return hdr + bytes(body) + bytes(mask_row * n)


w, h, px = read_png(src)
sizes = [256, 48, 32, 16]
blobs = [bmp_entry(resize(px, w, h, n), n) for n in sizes]
out = bytearray(struct.pack("<HHH", 0, 1, len(sizes)))
off = 6 + 16 * len(sizes)
for n, b in zip(sizes, blobs):
    out += struct.pack("<BBBBHHII", n & 255, n & 255, 0, 0, 1, 32, len(b), off)
    off += len(b)
for b in blobs:
    out += b
open(dst, "wb").write(out)
print("wrote", dst, "sizes", sizes)
