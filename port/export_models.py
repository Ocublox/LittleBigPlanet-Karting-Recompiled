"""Export every LBP Karting model pack to glb (meshes + embedded PNG textures).

    py export_models.py [--data <USRDIR/DATA>] [--out <dir>] [--ufg <exporter jar>] [--only <substr>]

Uses ennuo's UFG exporter (https://github.com/ennuo/ufg, MIT; build it with
Maven: `mvn -DskipTests package`, jar at exporter/target/ufg-exporter-0.1.jar).
For each *MODELPACKSTREAMING.BIN / MODELS.BIN it passes the texture packs that
sit in the same folder plus a few shared ones (global/common/race themes), since
materials often reference textures from those. Output: one folder per pack,
named after its path under DATA (e.g. THEMES_THEGARDENS), with one .glb per
model, plus export_log.txt.

Game data is only read. The output is the user's own game content: keep it out
of the repo.
"""
import argparse
import os
import re
import subprocess
import sys
import lbpk_paths   # LBPK_BUILD_DIR / RPCS3_DIR (see lbpk_paths.py)

ap = argparse.ArgumentParser()
ap.add_argument("--data", default=lbpk_paths.build("vfs", "game", "NPUA80848", "USRDIR", "DATA"))
ap.add_argument("--out", default=lbpk_paths.build("export", "models"))
ap.add_argument("--ufg", default=lbpk_paths.build("ufg", "exporter", "target", "ufg-exporter-0.1.jar"))
ap.add_argument("--only", default="", help="only packs whose path contains this (case-insensitive)")
a = ap.parse_args()

SHARED = [  # texture packs shared across packs (relative to DATA)
    r"WORLD\TRACKSTUDIO2\THEMES\GLOBAL\GLOBALTHEMETEXTUREPACK",
    r"WORLD\TRACKSTUDIO2\THEMES\COMMON\COMMONTEXTUREPACK",
    r"WORLD\TRACKSTUDIO2\THEMES\RACE\RACETEXTUREPACK",
]


def texture_args(stem):
    """-tps/-tp arguments for the texture pack at <stem>.PERM.* / .TEMP.*, or []."""
    perm, idx, temp = stem + ".PERM.BIN", stem + ".PERM.IDX", stem + ".TEMP.BIN"
    if os.path.exists(perm) and os.path.exists(idx):
        return ["-tps", perm, idx]
    if os.path.exists(perm) and os.path.exists(temp):
        return ["-tp", perm, temp]
    return []


def packs_in(folder):
    stems = set()
    for f in os.listdir(folder):
        u = f.upper()
        if "TEXTUREPACK" in u and (u.endswith(".PERM.BIN") or u.endswith(".PERM.IDX") or u.endswith(".TEMP.BIN")):
            stems.add(os.path.join(folder, f[: u.rfind(".", 0, u.rfind("."))]))
    return sorted(stems)


ITEXTURE = "C8377453"   # material parameter type of a texture reference


def missing_textures(stderr):
    """Texture IDs that untextured materials reference but no loaded pack has."""
    out = set()
    for line in stderr.splitlines():
        if line.startswith("MATDEBUG"):
            for m in re.finditer(r"\[\w{8} t(\w{8}) v(\w{8}) vt\w{8} tex=-\]", line):
                if m.group(1) == ITEXTURE and m.group(2) != "FFFFFFFF":
                    out.add(int(m.group(2), 16))
    return out


_pack_words = {}


def packs_holding(uids):
    """Texture pack stems whose files contain any of these IDs (big-endian)."""
    if not _pack_words:
        for root, _d, files in os.walk(a.data):
            for f in files:
                u = f.upper()
                if "TEXTUREPACK" in u and u.endswith((".PERM.BIN", ".PERM.IDX", ".TEMP.BIN")):
                    _pack_words.setdefault(os.path.join(root, f[: u.rfind(".", 0, u.rfind("."))]), []).append(
                        os.path.join(root, f))
    new = sorted(u for u in uids if u not in _uid_packs)
    if new:
        for u in new:
            _uid_packs[u] = set()
        keys = {u.to_bytes(4, "big"): u for u in new}
        pat = re.compile(b"|".join(re.escape(k) for k in keys))
        for stem, files in sorted(_pack_words.items()):
            for f in files:
                with open(f, "rb") as fh:
                    for m in pat.finditer(fh.read()):
                        _uid_packs[keys[m.group()]].add(stem)
    return sorted({s for u in uids for s in _uid_packs[u]})


_uid_packs = {}   # texture ID -> pack stems that contain it


model_packs = []
for root, _dirs, files in os.walk(a.data):
    for f in files:
        u = f.upper()
        if (u.endswith("MODELPACKSTREAMING.BIN") or u.endswith("MODELPACKSTREAMING_PATCH1.BIN") or u == "MODELS.BIN"):
            model_packs.append(os.path.join(root, f))
model_packs.sort()
if a.only:
    model_packs = [p for p in model_packs if a.only.lower() in p.lower()]

os.makedirs(a.out, exist_ok=True)
log = open(os.path.join(a.out, "export_log.txt"), "w", encoding="utf-8")
total = 0
for mp in model_packs:
    rel = os.path.relpath(mp, a.data)
    parts = rel.replace("\\", "/").split("/")
    # WORLD/TRACKSTUDIO2/THEMES/THEGARDENS/X.BIN -> THEMES_THEGARDENS; CREATE/KART/X.BIN -> CREATE_KART
    tail = [p for p in parts[:-1] if p not in ("WORLD", "TRACKSTUDIO2")]
    name = "_".join(tail) or "ROOT"
    if "PATCH1" in parts[-1].upper():
        name += "_PATCH1"
    elif parts[-1].upper() == "MODELS.BIN" and any(
            "MODELPACKSTREAMING" in f.upper() for f in os.listdir(os.path.dirname(mp))):
        name += "_MODELS"   # e.g. CREATE/ROBOTOY has both a streaming pack and MODELS.BIN
    out = os.path.join(a.out, name)
    os.makedirs(out, exist_ok=True)
    targs = []
    # Texture packs in the pack's folder, its subfolders (karts/characters keep
    # theirs in TEXTURES/RESLO) and its parent (environment PANOn folders share
    # the ENV_* folder's), then the shared ones.
    here = os.path.dirname(mp)
    stems = packs_in(here) + packs_in(os.path.dirname(here))
    for sub, _d, _f in os.walk(here):
        if sub != here:
            stems += packs_in(sub)
    for stem in stems + [os.path.join(a.data, s) for s in SHARED]:
        t = texture_args(stem)
        if t and t[1] not in targs:
            targs += t
    cmd = ["java", "-jar", a.ufg, "-g", "lbpk", mp, "-o", out] + targs
    r = subprocess.run(cmd, capture_output=True, text=True, env=dict(os.environ, UFG_MATDEBUG="1"))
    # Materials also use textures kept in other themes' packs (Victoria's Lab's
    # cookie trees and pipes take theirs from CREATE/DECORATIONS, its clocks from
    # DAVINCI). The exporter reports each untextured material's texture IDs
    # (MATDEBUG, our patch to ufg's MeshExporter); find the packs holding the
    # missing ones and export again with those packs added first, so the pack's
    # own textures still win.
    miss = missing_textures(r.stderr)
    extra = []
    if miss:
        for stem in packs_holding(miss):
            t = texture_args(stem)
            if t and t[1] not in targs and t[1] not in extra:
                extra += t
    if extra:
        r = subprocess.run(cmd[:8] + extra + targs, capture_output=True, text=True,
                           env=dict(os.environ, UFG_MATDEBUG="1"))
        left = missing_textures(r.stderr)
        print("  %d textures found in %d other packs, %d still missing" % (len(miss - left), len(extra) // 3, len(left)))
    n = len([f for f in os.listdir(out) if f.upper().endswith(".GLB")])
    total += n
    status = "ok" if r.returncode == 0 else "FAILED rc=%d" % r.returncode
    print("%-48s %5d glb  %s" % (name, n, status))
    log.write("== %s (%s) %d glb %s\n%s\n%s\n" % (name, rel, n, status, r.stdout[-4000:], r.stderr[-4000:]))
log.close()
print("total %d glb in %s" % (total, a.out))
