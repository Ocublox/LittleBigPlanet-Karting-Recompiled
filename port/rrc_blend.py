"""Blend state per colour surface in an RPCS3 RSX capture (.rrc, gunzipped).

    python rrc_blend.py <file.rrc> [surface offset hex ...]

For each draw (BEGIN_END prim .. 0) records the current value of the blend
registers and prints the distinct combinations per colour surface (offset A,
0x0210), with draw counts. Compare with this port's manifest `bk=` keys.
Same record walker as rrc_parse.py.
"""
import struct
import sys
from collections import Counter, defaultdict

b = open(sys.argv[1], 'rb').read()
want = {int(x, 16) for x in sys.argv[2:]}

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
per = defaultdict(Counter)
while o + 25 <= len(b):
    try:
        hdr, val, n, no = rec(o)
    except Exception:
        break
    if n > 4096 or (hdr & 3):
        break
    m = hdr & 0x1FFC
    st[m] = val
    if m == 0x1808 and val:
        surf = st.get(0x0210, 0)
        if not want or surf in want:
            key = tuple((REGS[r], st.get(r, 0)) for r in sorted(REGS))
            per[surf][key] += 1
    o = no

for surf in sorted(per):
    print('surface 0x%08X:' % surf)
    for key, n in per[surf].most_common(8):
        print('  %5d draws  ' % n + '  '.join('%s=0x%X' % kv for kv in key))
