"""Lift the SPU code blobs LittleBigPlanet Karting copies into local store at run
time (Wwise's SPURS job code and its helpers), and register them as relocatable
streamed regions so they run lifted instead of in the SPU interpreter.

In a race the PPU main thread waits on UFGSpurs1, whose kernel thread spent 94%
of its time interpreting (HOST_PROF; SPU_INTERP_STATS: image 3, LS pages
0x11800/0x11C00 first, then 0x6400-0x9000 and 0xE800). Those pages are raw code
blobs from the EBOOT's data, not the extracted SPU ELFs, DMA'd to an LS address
the job runtime picks; a local-store snapshot (SPU_LS_SNAP=11800,<file>) of a
race matched them to their EBOOT sources:

    EBOOT EA     size   LS seen
    0x01338A00   2176   0x11800   (the hottest page)
    0x0133B600  32768   0x09400
    0x0132F200   7168   0x07400
    0x01356B80   3456   0x05800
    0x01337A00   1024   0x06800

Each is wrapped as an SPU ELF based at the LS address it was seen at, lifted
once with spu_lifter.py --reloc (pc-derived addresses add ctx->reloc_delta), and
registered with spu_overlay_register_region_reloc(EA, span, canon, image id):
a GET of that EA at any LS address makes the lifted copy resident.
SPU_WWISE_REGIONS=0 at run time leaves them to the interpreter (A/B).

    py register_wwise_regions.py --eboot D:/LBPKBuild/EBOOT.elf \\
        --spu D:/LBPKBuild/spu --workloads D:/LBPKBuild/spu/spu_workloads.c

Run after the other SPU steps; idempotent (re-lifts with --relift).
"""
import argparse
import os
import struct
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.join(HERE, "..", "tools", "ps3recomp", "tools")
WRAP = os.path.join(TOOLS, "wrap_spu_elf.py")
LIFTER = os.path.join(TOOLS, "spu_lifter.py")
MARK = "/* LBPK Wwise SPU code regions */"
FIRST_ID = 40

BLOBS = [  # (EBOOT EA, size, LS address seen)
    (0x01338A00, 2176, 0x11800),
    (0x0133B600, 32768, 0x09400),
    (0x0132F200, 7168, 0x07400),
    (0x01356B80, 3456, 0x05800),
    (0x01337A00, 1024, 0x06800),
]


def ea_to_file(d, ea):
    phoff = struct.unpack_from(">Q", d, 0x20)[0]
    phsz, phnum = struct.unpack_from(">HH", d, 0x36)
    for i in range(phnum):
        t, _fl, off, va, _pa, fsz, _msz, _al = struct.unpack_from(">IIQQQQQQ", d, phoff + i * phsz)
        if t == 1 and va <= ea < va + fsz:
            return off + (ea - va)
    raise SystemExit("EA 0x%08X is not in a loaded segment" % ea)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--eboot", required=True)
    ap.add_argument("--spu", required=True, help="the lifted SPU folder (one subfolder per image)")
    ap.add_argument("--workloads", required=True)
    ap.add_argument("--relift", action="store_true")
    a = ap.parse_args()
    d = open(a.eboot, "rb").read()
    imgdir = os.path.join(a.spu, "images_wwise")
    os.makedirs(imgdir, exist_ok=True)
    regs = []
    for i, (ea, size, canon) in enumerate(BLOBS):
        name = "wwise_%08X" % ea
        raw = os.path.join(imgdir, name + ".bin")
        elf = os.path.join(imgdir, name + ".elf")
        fo = ea_to_file(d, ea)
        open(raw, "wb").write(d[fo:fo + size])
        subprocess.check_call([sys.executable, "-I", WRAP, raw, "--out", elf,
                               "--base", hex(canon), "--entry", hex(canon)], stdout=subprocess.DEVNULL)
        out = os.path.join(a.spu, name)
        if a.relift or not os.path.exists(os.path.join(out, "spu_recomp.c")):
            os.makedirs(out, exist_ok=True)
            subprocess.check_call([sys.executable, LIFTER, elf, "--auto-functions", elf,
                                   "--symbol-prefix", name + "_", "--reloc", "-o", out])
        # location-independent includes, as build_spu_workloads.py does
        for fn in ("spu_recomp.c", "spu_recomp.h"):
            p = os.path.join(out, fn)
            s = open(p, encoding="utf-8").read()
            s2 = s.replace('#include "../../runtime/spu/spu_context.h"', '#include "spu_context.h"') \
                  .replace('#include "../../runtime/spu/spu_helpers.h"', '#include "spu_helpers.h"')
            if s2 != s:
                open(p, "w", encoding="utf-8").write(s2)
        regs.append((name, ea, size, canon, FIRST_ID + i))
        print("lifted %s: EA 0x%08X, %d bytes at LS 0x%05X, image %d" % (name, ea, size, canon, FIRST_ID + i))

    s = open(a.workloads, encoding="utf-8").read()
    if MARK in s:
        s = s[:s.index(MARK)] + s[s.index("/* end " + MARK[3:]) + len("/* end " + MARK[3:]):]
        s = s.replace("    lbpk_register_wwise_regions();\n", "")
    block = [MARK,
             "extern void spu_overlay_register_region_reloc(uint32_t content_ea, uint32_t span, uint32_t canon, int image_id);"]
    for name, *_ in regs:
        block.append("extern void %s_spu_recomp_register(void);" % name)
    block += ["static void lbpk_register_wwise_regions(void)", "{",
              "    const char* on = getenv(\"SPU_WWISE_REGIONS\");   /* =0: leave them interpreted */",
              "    if (on && *on == '0') return;"]
    for name, ea, size, canon, iid in regs:
        block.append("    spu_begin_image(%d); %s_spu_recomp_register();" % (iid, name))
        block.append("    spu_overlay_register_region_reloc(0x%08Xu, 0x%Xu, 0x%05Xu, %d);" % (ea, size, canon, iid))
    block += ["}", "/* end " + MARK[3:]]
    anchor = "static void lbpk_register_spu_task_regions(void)"
    assert anchor in s, "run register_spu_tasks.py first"
    s = s.replace(anchor, "\n".join(block) + "\n" + anchor, 1)
    call = "    spu_begin_image(0);\n    lbpk_register_spu_task_regions();\n"
    assert call in s, "unexpected spu_register_all layout"
    s = s.replace(call, "    lbpk_register_wwise_regions();\n" + call, 1)
    open(a.workloads, "w", encoding="utf-8").write(s)
    print("registered %d region(s) in %s" % (len(regs), a.workloads))


if __name__ == "__main__":
    main()
