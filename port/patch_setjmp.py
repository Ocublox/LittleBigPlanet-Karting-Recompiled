"""Post-lift step: make the title's guest setjmp/longjmp resume host frames.

See lbpk_setjmp.h for why. Run after every relift (idempotent), after
mark_huge_optnone.py:

    python patch_setjmp.py <build>/recompiled [--setjmp E65940] [--longjmp E65A64]

Rewrites:
  ... func_<setjmp>(ctx); DRAIN_TRAMPOLINE(ctx);
      -> { uint32_t _lbpk_sjk = LBPK_SJ_KEY(ctx->gpr[3]); func_<setjmp>(ctx);
           DRAIN_TRAMPOLINE(ctx); LBPK_SETJMP(_lbpk_sjk); }
  and, inside func_<longjmp>, captures the key at entry and calls
  lbpk_longjmp(key, ctx) just before the function's first `return;` (the
  lifter may append unrelated code after it).
"""
import argparse
import glob
import os
import re

MARK = "/* LBPK_SETJMP_PATCHED */"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("recomp_dir")
    ap.add_argument("--setjmp", default="E65940")
    ap.add_argument("--longjmp", default="E65A64")
    a = ap.parse_args()
    sj = "func_%08X" % int(a.setjmp, 16)
    lj = "func_%08X" % int(a.longjmp, 16)
    # A bare name: port/ is on the build's include path (port/CMakeLists.txt),
    # so the generated files do not depend on where the repo lives.
    header = "lbpk_setjmp.h"
    old_inc = re.compile(r'^#include "[^"\r\n]*[\\/]lbpk_setjmp\.h"(?=\r?$)', re.M)

    call_re = re.compile(r"\b" + sj + r"\(ctx\); DRAIN_TRAMPOLINE\(ctx\);")
    lj_def = "void %s(ppu_context* ctx) {" % lj
    total_calls = 0
    for f in sorted(glob.glob(os.path.join(a.recomp_dir, "ppu_recomp_[0-9]*.cpp"))):
        raw = open(f, "rb").read().decode("utf-8", "surrogateescape")
        if MARK in raw:
            # patched earlier with an absolute include path: make it a bare name
            fixed = old_inc.sub('#include "' + header + '"', raw, count=1)
            if fixed != raw:
                open(f, "wb").write(fixed.encode("utf-8", "surrogateescape"))
                print("include made path-free:", os.path.basename(f))
            continue
        crlf = "\r\n" in raw[:4000]
        s = raw.replace("\r\n", "\n") if crlf else raw
        n_calls = len(call_re.findall(s))
        has_lj = lj_def in s
        if not n_calls and not has_lj:
            continue
        s = call_re.sub(
            "{ uint32_t _lbpk_sjk = LBPK_SJ_KEY(ctx->gpr[3]); " + sj +
            "(ctx); DRAIN_TRAMPOLINE(ctx); LBPK_SETJMP(_lbpk_sjk); }", s)
        if has_lj:
            i = s.index(lj_def)
            body = s.index("\n", i) + 1
            snap = "    PPU_MM_SNAP\n"
            if s.startswith(snap, body):
                body += len(snap)
            s = s[:body] + "    const uint32_t _lbpk_ljk = LBPK_SJ_KEY(ctx->gpr[3]);\n" + s[body:]
            r = s.index("        return;\n", body)
            s = s[:r] + "        lbpk_longjmp(_lbpk_ljk, ctx);\n" + s[r:]
        s = MARK + '\n#include "' + header + '"\n' + s
        if crlf:
            s = s.replace("\n", "\r\n")
        open(f, "wb").write(s.encode("utf-8", "surrogateescape"))
        total_calls += n_calls
        print("%s: %d setjmp call site(s)%s" % (os.path.basename(f), n_calls,
                                                ", longjmp patched" if has_lj else ""))
    print("%d setjmp call site(s) patched" % total_calls)


if __name__ == "__main__":
    main()
