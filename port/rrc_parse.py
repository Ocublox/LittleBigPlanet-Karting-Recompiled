"""Draw list of an RPCS3 RSX capture (.rrc, format 6), for diffing against rsxcap.
   gunzip the .rrc.gz first, then:  python rrc_parse.py <file.rrc> [v] [h]
   v = one line per draw, h = method histogram. Layout worked out from the files:
   magic "RRC\0", u32 version, u32 LE flag, maps..., then replay_commands, each
   u32 FIFO header word (count<<18 | method), u32 value, LEB128 n, n*u64 memory ids,
   u64 tile state, u64 display state. Draws are BEGIN_END(prim) .. BEGIN_END(0)."""

import struct, sys
from collections import Counter

b = open(sys.argv[1], 'rb').read()
verbose = len(sys.argv) > 2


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


# start: first BEGIN_END record; step back to find the earliest consistent record chain
first = b.find(bytes.fromhex('0818040005000000'))
start = first
# walk backwards: try candidate starts that chain into `first`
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
draws = []
nrec = 0
methods = Counter()
pending = None
while o + 25 <= len(b):
    try:
        hdr, val, n, no = rec(o)
    except Exception:
        break
    if n > 4096 or (hdr & 3):
        break
    m = hdr & 0x1FFC
    methods[m] += 1
    st[m] = val
    if m == 0x1808:
        if val:
            pending = {'prim': val, 'count': 0, 'surf': st.get(0x210, 0), 'zeta': st.get(0x214, 0), 'fp': st.get(0x8E4, 0),
                       'vpstart': st.get(0x1EA0, 0), 'a0fmt': st.get(0x1740, 0), 'a0off': st.get(0x1680, 0),
                       'a8fmt': st.get(0x1760, 0), 'tex0': st.get(0x1A00, 0), 'ctarget': st.get(0x220, 0),
                       'clip': st.get(0x200, 0), 'idx': 0}
        elif pending:
            draws.append(pending); pending = None
    elif m in (0x1814, 0x1818) and pending:   # DRAW_ARRAYS (first | (count-1)<<24)
        pending['count'] += (val >> 24) + 1
    elif m == 0x1824 and pending:             # DRAW_INDEX_ARRAY
        pending['count'] += (val >> 24) + 1; pending['idx'] = 1
    nrec += 1
    o = no
print('records', nrec, 'end', o, 'of', len(b), 'draws', len(draws))
c = Counter((hex(d['surf']), d['clip'] & 0xFFFF, hex(d['fp'])) for d in draws)
by_surf = Counter(hex(d['surf']) for d in draws)
print('draws per colour surface:', by_surf.most_common(12))
print('distinct fragment programs:', len(set(d['fp'] for d in draws)))
print('distinct VP starts:', Counter(d['vpstart'] for d in draws).most_common(10))
if verbose:
    for i, d in enumerate(draws):
        print(i, hex(d['surf']), 'fp', hex(d['fp']), 'vp', d['vpstart'], 'prim', d['prim'], 'n', d['count'],
              'idx' if d['idx'] else '', 'a0', hex(d['a0fmt']), hex(d['a0off']), 'tex0', hex(d['tex0']))
if len(sys.argv) > 3:
    print('--- method histogram')
    for m, c in methods.most_common(60):
        print('0x%04X %d' % (m, c))
