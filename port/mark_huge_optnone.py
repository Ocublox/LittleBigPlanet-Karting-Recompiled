"""Post-lift step: build the very largest lifted functions without optimisation.

clang-cl 19.1.5 crashes (access violation in the machine scheduler / greedy
register allocator) on a handful of LittleBigPlanet Karting's lifted functions
that run to 9k-16k lines each, at -O1 as well as /O2. Marking those functions
`optnone` keeps clang out of the passes that crash; every other function keeps
the normal optimisation level.

Run after every relift (it is idempotent):

    python mark_huge_optnone.py D:/LBPKBuild/recompiled [--threshold 8000]
"""
import argparse
import pathlib
import re

ATTR = "__attribute__((optnone, noinline)) "
DEF = re.compile(r"^(void func_[0-9A-F]+\(ppu_context\* ctx\) \{)$")


def patch(path: pathlib.Path, threshold: int) -> list[tuple[str, int]]:
    lines = path.read_text(encoding="utf-8", errors="surrogateescape").split("\n")
    hits = []
    i = 0
    while i < len(lines):
        m = DEF.match(lines[i])
        if not m:
            i += 1
            continue
        j = i + 1
        while j < len(lines) and lines[j] != "}":
            j += 1
        if j - i >= threshold:
            lines[i] = ATTR + lines[i]
            hits.append((lines[i].split()[3].split("(")[0], j - i))
        i = j + 1
    if hits:
        path.write_text("\n".join(lines), encoding="utf-8", errors="surrogateescape")
    return hits


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("recomp_dir")
    ap.add_argument("--threshold", type=int, default=8000)
    a = ap.parse_args()
    total = 0
    for f in sorted(pathlib.Path(a.recomp_dir).glob("ppu_recomp_[0-9]*.cpp")):
        for name, n in patch(f, a.threshold):
            print(f"{f.name}: {name} ({n} lines) -> optnone")
            total += 1
    print(f"{total} function(s) marked optnone (threshold {a.threshold} lines)")


if __name__ == "__main__":
    main()
