"""SPURS job-chain jobs: lift them and register them where the dispatcher looks.

SPURS job binaries (Wwise's "Ak" job chain in LittleBigPlanet Karting) are raw
SPU code the title loads at run time -- not ELFs in the EBOOT, so
extract_spu_images.py never sees them, and the runtime drops every job it has
no lifted image for ("SPURS job dispatch of an SPU program with no lifted
image ... DROPPED"). spu_workload_dispatch_job() looks a job up by the FNV-1a
fingerprint of its RAW binary, and spu_run_spurs_job() loads it at LS 0 and
enters at LS 0.

  1. Run the game with SPU_DUMP_MISS=<dir> to get spujob_<FP>_<size>.bin files.
  2. register_spurs_jobs.py wrap --jobs <dir> --images <spu>/images
     wraps each as an SPU ELF (base 0, entry 0) named job_<FP>.elf.
  3. build_spu_workloads.py --images <spu>/images ... lifts them with the rest.
  4. register_spurs_jobs.py register --workloads <spu>/spu_workloads.c
     adds, after each job image's registration, a second one keyed by the raw
     binary's fingerprint (the FP in its file name).
"""
import argparse
import glob
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
WRAP = os.path.join(HERE, "..", "tools", "ps3recomp", "tools", "wrap_spu_elf.py")
NAME_RE = re.compile(r"spujob_([0-9A-Fa-f]{16})_(\d+)\.bin$")


def wrap(jobs: str, images: str) -> None:
    n = 0
    for f in sorted(glob.glob(os.path.join(jobs, "spujob_*.bin"))):
        m = NAME_RE.search(os.path.basename(f))
        if not m:
            continue
        out = os.path.join(images, "job_%s.elf" % m.group(1).upper())
        subprocess.check_call([sys.executable, "-I", WRAP, f, "--out", out,
                               "--base", "0", "--entry", "0"],
                              stdout=subprocess.DEVNULL)
        print("wrapped", os.path.basename(f), "->", os.path.basename(out))
        n += 1
    print("%d job(s) wrapped" % n)


def register(workloads: str) -> None:
    s = open(workloads, encoding="utf-8").read()
    if "/* LBPK raw job fingerprints */" in s:
        print("already registered")
        return
    reg = re.compile(r'^(\s*)spu_workload_register_img\(0x[0-9A-F]+ULL, (\w+), (\d+), "job_([0-9A-F]{16})"\);$', re.M)
    added = 0
    out, last = [], 0
    for m in reg.finditer(s):
        indent, fn, image_id, fp = m.groups()
        out.append(s[last:m.end()])
        out.append('\n%sspu_workload_register_img(0x%sULL, %s, %s, "job_%s.raw");  /* LBPK raw job fingerprints */'
                   % (indent, fp, fn, image_id, fp))
        last = m.end()
        added += 1
    out.append(s[last:])
    open(workloads, "w", encoding="utf-8").write("".join(out))
    print("%d raw job fingerprint(s) registered" % added)


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    w = sub.add_parser("wrap"); w.add_argument("--jobs", required=True); w.add_argument("--images", required=True)
    r = sub.add_parser("register"); r.add_argument("--workloads", required=True)
    a = ap.parse_args()
    if a.cmd == "wrap":
        wrap(a.jobs, a.images)
    else:
        register(a.workloads)


if __name__ == "__main__":
    main()
