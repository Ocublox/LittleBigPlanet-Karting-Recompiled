"""Per-draw transform constants c264..c267 in an RPCS3 RSX capture (.rrc, gunzipped).

    python rrc_consts.py <file.rrc> [surface offset hex ...]

Unlike rrc_blend.py this follows multi-word methods: the capture stores
the 2nd.. arguments as records with header 0 after the first one.
"""
import struct
import sys
from collections import Counter, defaultdict

b = open(sys.argv[1], 'rb').read()
want = {int(x, 16) for x in sys.argv[2:]}
import math

REGS = {
    0x0310: 'BLEND_ENABLE', 0x0314: 'SFACTOR', 0x0318: 'DFACTOR',
    0x031C: 'BLEND_COLOR', 0x0320: 'EQUATION', 0x036C: 'BLEND_ENABLE_MRT',
    0x0324: 'COLOR_MASK', 0x0370: 'COLOR_MASK_MRT', 0x0220: 'COLOR_TARGET',
    0x1D60: 'SHADER_CONTROL',
}


def vle(o):
    v = 0; s = 0
    while True:
        c = b[o]; o += 1
        v |= (c & 0x7F) << s; s += 7
        if not c & 0x80:
            return v, o


def rec(o):
    hdr, val = struct.unpack_from('<II', b, o)
    n, o2 = vle(o + 8)
    return hdr, val, n, o2 + 8 * n + 16


first = b.find(bytes.fromhex('0818040005000000'))
start = first
for back in range(25, 200000):
    o = first - back
    try:
        ok = False; p = o
        for _ in range(64):
            if p == first: ok = True; break
            if p > first: break
            hdr, val, n, p = rec(p)
            if n > 64 or (hdr & 3) or ((hdr >> 18) & 0x7FF) == 0: break
        if ok: start = o
    except Exception:
        pass


o = start
st = {}
vc = {}
rows = []
pend = None
while o + 25 <= len(b):
    try:
        hdr, val, n, no = rec(o)
    except Exception:
        break
    if n > 4096 or (hdr & 3):
        break
    if hdr == 0 and pend:
        m = pend[0]; pend[0] = m + (0 if pend[1] else 4)
    else:
        m = hdr & 0x1FFC
        pend = [m + (0 if hdr & 0x40000000 else 4), bool(hdr & 0x40000000)] if (hdr >> 18) & 0x7FF > 1 else None
    st[m] = val
    if 0x1F00 <= m <= 0x1F7C:
        idx = st.get(0x1EFC, 0) + (m - 0x1F00) // 16
        comp = ((m - 0x1F00) // 4) % 4
        vc.setdefault(idx, [0.0]*4)[comp] = struct.unpack('<f', struct.pack('<I', val))[0]
    if m == 0x1808 and val:
        surf = st.get(0x0210, 0)
        if not want or surf in want:
            mat = [list(vc.get(264 + i, [0]*4)) for i in range(4)]
            rows.append((surf, mat))
    o = no
import collections
print(len(rows), 'draws')
def det3(a, b, c):
    return a[0]*(b[1]*c[2]-b[2]*c[1]) - a[1]*(b[0]*c[2]-b[2]*c[0]) + a[2]*(b[0]*c[1]-b[1]*c[0])
for surf, mat in rows[::max(1, len(rows)//60)]:
    nx, ny, nz = (math.sqrt(sum(x*x for x in mat[i])) for i in range(3))
    xyw = [[mat[i][0], mat[i][1], mat[i][3]] for i in range(3)]
    print('0x%08X |x|=%.3g |y|=%.3g |z|=%.3g det(xyw)=%.3g  t=(%.3g %.3g %.3g %.3g)' % (surf, nx, ny, nz, det3(*xyw), *mat[3]))
print('---- distinct matrices per surface')
d = collections.defaultdict(collections.Counter)
for surf, mat in rows:
    d[surf][tuple(round(x, 3) for r in mat for x in r)] += 1
for s in d: print(hex(s), len(d[s]), sum(d[s].values()))
