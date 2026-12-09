"""Name HOST_PROF samples (port/main.cpp) with the linker map.

    python prof_report.py <hostprof.txt> [<LBPKRecomp.map>] [--top N] [--min-pct P]

Per thread (busiest first): its share of samples and its hottest functions.
Lifted guest code shows as func_XXXXXXXX (the PPU address). Samples outside
the image (system DLLs, the GPU driver) are grouped as "<outside image>".
"""
import bisect
import re
import sys
from collections import Counter
import lbpk_paths   # LBPK_BUILD_DIR / RPCS3_DIR (see lbpk_paths.py)

opts = sys.argv[1:]
args = [a for i, a in enumerate(opts)
        if not a.startswith('--') and (i == 0 or opts[i - 1] not in ('--top', '--min-pct'))]
top = int(opts[opts.index('--top') + 1]) if '--top' in opts else 25
min_pct = float(opts[opts.index('--min-pct') + 1]) if '--min-pct' in opts else 1.0
prof = args[0]
mapf = args[1] if len(args) > 1 else lbpk_paths.build("build", "LBPKRecomp.map")

base = 0x140000000
syms = []
pat = re.compile(r'^\s*0001:[0-9a-fA-F]+\s+(\S+)\s+([0-9a-fA-F]{16})\s')
with open(mapf, encoding='latin-1') as f:
    for line in f:
        if line.startswith(' Preferred load address is'):
            base = int(line.split()[-1], 16)
        m = pat.match(line)
        if m:
            syms.append((int(m.group(2), 16) - base, m.group(1)))
syms.sort()
addrs = [a for a, _ in syms]


def name(rva):
    i = bisect.bisect_right(addrs, rva) - 1
    if i < 0:
        return '?'
    s = syms[i][1]
    if s.startswith('?'):          # ?name@@... (C++ mangled): keep the name
        s = s[1:].split('@', 1)[0]
    return s


threads = []   # (tid, count, desc, Counter, stack, module Counter)
cur = None
mods = []      # (base, size, name) from M lines (newer profiles)


def modname(addr):
    for b, sz, nm in mods:
        if b <= addr < b + sz:
            return f'{nm}+{(addr - b) & ~0xFFF:x}'   # 4 KB bucket inside the DLL
    return '?'


with open(prof) as f:
    for line in f:
        if line.startswith('M '):
            q = line.rstrip('\n').split(' ', 3)
            mods.append((int(q[1], 16), int(q[2], 16), q[3] if len(q) > 3 else '?'))
        elif line.startswith('T '):
            p = line.rstrip('\n').split(' ', 3)
            cur = [p[1], int(p[2]), p[3] if len(p) > 3 else '', Counter(), [], Counter()]
            threads.append(cur)
        elif line.startswith('S ') and cur:
            cur[3][name(int(line[2:], 16))] += 1
        elif line.startswith('K') and cur:
            cur[4] = [name(int(x, 16)) for x in line.split()[1:]]
        elif line.startswith('X ') and cur:
            cur[3]['<outside image>'] += 1
            if mods:
                cur[5][modname(int(line[2:], 16))] += 1
total = sum(t[1] for t in threads) or 1
# Every thread gets the same number of samples; what matters is how many of
# them were running our code rather than parked in the OS (outside the image).
def busy(t):
    return t[1] - t[3].get('<outside image>', 0)
threads.sort(key=lambda t: -busy(t))
stacks = '--stacks' in opts
for tid, cnt, desc, c, stk, mc in threads:
    pct = 100.0 * busy((tid, cnt, desc, c)) / cnt
    if stacks and stk:
        print(f'== thread {tid} {desc!r} stack scan:')
        dedup = []
        for fn in stk:
            if not dedup or dedup[-1] != fn:
                dedup.append(fn)
        print('   ' + ' <- '.join(dedup[:30]))
        continue
    if pct < min_pct:
        continue
    print(f'== thread {tid} {desc!r}: in our code {pct:.1f}% of its samples')
    for fn, n in c.most_common(top):
        print(f'   {100.0 * n / cnt:5.1f}%  {fn}')
    if mc:   # where the "<outside image>" samples land (DLL + 4 KB page)
        for fn, n in mc.most_common(min(top, 8)):
            print(f'          {100.0 * n / cnt:5.1f}%  [outside] {fn}')
