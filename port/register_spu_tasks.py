"""Tell the SPU runtime where the EBOOT's embedded SPU programs get streamed from.

With Sony's libsre (SPURS, firmware LLE) in charge, the SPURS kernel loads a
task by DMAing the text segment of its SPU ELF straight out of the EBOOT into
local store (LS 0x3000 for LittleBigPlanet Karting's tasks). Those ELFs are
extracted and lifted in step 4, but nothing told the runtime that a GET from
the segment's address means "this image is now resident", so the code ran in
the SPU interpreter under the kernel's image id. In a Track Studio race that
was six SPU threads at 100% and the game at ~2.5 FPS, waiting on its tasks.

This registers each embedded image's executable segment(s) as a streamed code
region (spu_overlay_register_region: source EA, span, image id), the way
ps3recomp's Yakuza port does by hand. A GET from that EA into LS makes the
image resident, and dispatch then runs its lifted functions.

    py register_spu_tasks.py --eboot D:/LBPKBuild/EBOOT.elf \\
        --images D:/LBPKBuild/spu/images --workloads D:/LBPKBuild/spu/spu_workloads.c

Run after build_spu_workloads.py (and register_spurs_jobs.py register). It
edits spu_workloads.c in place and is idempotent.
"""
import argparse
import glob
import os
import re
import struct

MARK = "/* LBPK embedded SPU task regions */"
NAME_RE = re.compile(r"^(spu_\d{4})_at_([0-9A-Fa-f]{8})\.elf$")


def eboot_segments(path):
    d = open(path, "rb").read()
    assert d[:4] == b"\x7fELF" and d[4] == 2, "64-bit big-endian ELF expected"
    phoff = struct.unpack_from(">Q", d, 0x20)[0]
    phsz, phnum = struct.unpack_from(">HH", d, 0x36)
    segs = []
    for i in range(phnum):
        t, _fl, off, va, _pa, fsz, _msz, _al = struct.unpack_from(">IIQQQQQQ", d, phoff + i * phsz)
        if t == 1 and fsz:
            segs.append((off, va, fsz))
    return segs


def file_to_ea(segs, foff):
    for off, va, fsz in segs:
        if off <= foff < off + fsz:
            return va + (foff - off)
    return None


def exec_segments(elf_path):
    d = open(elf_path, "rb").read()
    phoff = struct.unpack_from(">I", d, 0x1C)[0]
    phsz, phnum = struct.unpack_from(">HH", d, 0x2A)
    out = []
    for i in range(phnum):
        t, off, va, _pa, fsz, _msz, fl, _al = struct.unpack_from(">IIIIIIII", d, phoff + i * phsz)
        if t == 1 and (fl & 1) and fsz:          # PT_LOAD, PF_X
            out.append((off, va, fsz))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--eboot", required=True)
    ap.add_argument("--images", required=True)
    ap.add_argument("--workloads", required=True)
    a = ap.parse_args()

    src = open(a.workloads, encoding="utf-8").read()
    if MARK in src:
        print("already registered")
        return
    ids = {}
    for m in re.finditer(r"spu_begin_image\((\d+)\); (spu_\d{4}_at_[0-9A-Fa-f]{8})_spu_recomp_register", src):
        ids[m.group(2)] = int(m.group(1))
    segs = eboot_segments(a.eboot)

    calls = []
    for f in sorted(glob.glob(os.path.join(a.images, "spu_*_at_*.elf"))):
        base = os.path.basename(f)
        m = NAME_RE.match(base)
        if not m:
            continue
        stem = base[:-4]
        if stem not in ids:
            print("skip (not in workloads):", stem)
            continue
        elf_foff = int(m.group(2), 16)          # where the ELF sits in the EBOOT file
        for off, va, fsz in exec_segments(f):
            ea = file_to_ea(segs, elf_foff + off)
            if ea is None:
                print("skip (segment not in a PT_LOAD):", stem)
                continue
            calls.append("    if (lbpk_task_region_on(%d)) spu_overlay_register_region(0x%08Xu, 0x%Xu, %d);"
                         "   /* %s text -> LS 0x%05X */" % (ids[stem], ea, fsz, ids[stem], stem, va))
    # libsre's SPURS policy modules (taskset / job chain / ...): raw SPU code the
    # kernel DMAs from libsre (loaded at 0x30000000) to LS 0xA00. Wrapped as
    # spu_pm_libsre_<offset>.elf (wrap_spu_elf.py, base 0xA00) and lifted with
    # the rest; without a region they ran interpreted under the kernel's image
    # and were most of the SPU time once the game's own tasks were lifted.
    for m in re.finditer(r"spu_begin_image\((\d+)\); (spu_pm_libsre_([0-9A-Fa-f]+))_spu_recomp_register", src):
        iid, stem, off = int(m.group(1)), m.group(2), int(m.group(3), 16)
        f = os.path.join(a.images, stem + ".elf")
        if not os.path.exists(f):
            print("skip (no ELF):", stem)
            continue
        for _off, va, fsz in exec_segments(f):
            ea = 0x30000000 + off
            calls.append("    if (lbpk_task_region_on(%d)) spu_overlay_register_region(0x%08Xu, 0x%Xu, %d);"
                         "   /* %s (libsre policy module) -> LS 0x%05X */" % (iid, ea, fsz, iid, stem, va))
    if not calls:
        raise SystemExit("nothing to register")

    helpers = r'''#include <stdlib.h>
/* SPU_TASK_REGION_ONLY=<id,id,...> / SPU_TASK_REGION_SKIP=<id,...>: choose
 * which embedded programs run lifted when streamed (bisecting a bad lift). */
static int lbpk_id_in(const char* list, int id)
{
    for (const char* p = list; p && *p; ) {
        char* e; long v = strtol(p, &e, 0);
        if (e == p) break;
        if (v == id) return 1;
        p = (*e == ',') ? e + 1 : e;
    }
    return 0;
}
static int lbpk_task_region_on(int id)
{
    /* On by default (SPU_TASK_REGIONS=0 turns them off). They used to stall the
     * boot: ps3recomp's HLE intercept of the taskset syscall entry (LS 0xA70)
     * fired for a task running as its own lifted image, read r3 as the syscall
     * number (0 = exit) and stopped the SPUs. Fixed in spu_channels.c (the
     * intercept now requires that nothing is loaded at 0xA70). Interpreted,
     * spu_0011 (the SPU render-list builder) was so slow that the PPU edited
     * the scene lists under it and it asserted (SPURS abort in the race). */
    const char* on = getenv("SPU_TASK_REGIONS");
    if (on && *on == '0') return 0;
    const char* only = getenv("SPU_TASK_REGION_ONLY");
    if (only && *only) return lbpk_id_in(only, id);
    /* The lifted libsre policy modules (30-32) are on since 2026-11-15. They used
     * to misbehave: an SPU fell out of dispatch at LS 0x1C50 (a stale drain return
     * pc after a dispatch restart, fixed in spu_run_with_halt) and at 0x18400 (the
     * unlifted-high-LS guard ended the thread instead of interpreting the job
     * code the module DMA'd there, now opt-in), and module 30's idle GETLLAR
     * loop spun natively against the lock-line lock (GETLLAR back-off).
     * Back to interpreted by default (2026-11-15, later): lifted, they make
     * the boot-time lost wakeup on event flag 6 (README "Loading stall") hit
     * 10 of 32 boots, against 5 of 30 interpreted, for no measurable FPS.
     * SPU_TASK_REGION_SKIP= (empty) lifts them again. */
    const char* skip = getenv("SPU_TASK_REGION_SKIP");
    return !lbpk_id_in(skip ? skip : "30,31,32", id);
}
'''
    block = ("\n%s\nextern void spu_overlay_register_region(uint32_t content_ea, uint32_t span, int image_id);\n%s"
             "static void lbpk_register_spu_task_regions(void)\n{\n%s\n}\n" % (MARK, helpers, "\n".join(calls)))
    # call it at the end of spu_register_all()
    m = re.search(r"\nvoid spu_register_all\(void\)\n\{", src)
    if not m:
        raise SystemExit("spu_register_all() not found")
    depth, i = 0, m.end() - 1
    while True:
        c = src[i]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                break
        i += 1
    src = src[:i] + "    lbpk_register_spu_task_regions();\n" + src[i:]
    src = src[:m.start()] + block + src[m.start():]
    open(a.workloads, "w", encoding="utf-8").write(src)
    print("%d region(s) registered" % len(calls))


if __name__ == "__main__":
    main()
