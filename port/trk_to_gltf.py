"""Rebuild a track's placed scenery from its .TRK file as one glTF scene.

    py trk_to_gltf.py <TRACK.TRK | decompressed .bin> [--out <build>/export/tracks]
                      [--data <USRDIR/DATA>] [--models <build>/export/models] [--all]

A .TRK is QCMP-compressed (ufg's decompressor unpacks it) and holds UFG chunks,
big-endian, each [u32 type, u32 chunk size, u32 data size, u32 pad] + data, with
the object's ID at data+0x0C. The placed scenery is three chunk types:

  0x9B4B3EA8  placed object: position (3 floats) at +0x48, scale (3) at +0x54,
              rotation at +0x60 (4 floats; this title only yaws about the up
              axis Z: angle = 2 * atan2(q[0], q[3])), and from +0xA0 the IDs
              of its transform nodes
  0x40836EF7  transform node: a 4x4 local matrix (row vectors) at +0x48, the
              ID of its scene model at +0x8C
  0xA0EA6E2E  scene model: the model's ID at +0x44, i.e. a MODEL_DATA chunk
              (type 0x6DF963B3, name at +0x1C) in one of the model packs

Checked against the running game: the world matrices it builds at load (found
in a guest memory dump) equal T(position) * Rz(angle) * S(scale) for every
object sampled. Output: <out>/TRACK_<NAME>/<NAME>.GLB, one node per placed
model (matrix = local * S * Rz * T in row-vector form, which is glTF's
column-major layout as is), each holding a copy of the exported model's node
tree; meshes and materials are shared. Models come from export_models.py's
output. Feed the result to glb_to_unity.py like any pack:

    py glb_to_unity.py <unity project> TRACK_<NAME> --src <build>/export/tracks

Not included: the road surface and the terrain, which the game generates at
load from the track splines (TRACK_DEFINITION) and terrain data, and Track
Studio's logic gadgets (motors, logic gates, sensors, speakers, AI spawn
points, light helpers), which are invisible in a race; --all keeps those.
"""
import argparse
import json
import math
import os
import struct
import subprocess
import sys
import lbpk_paths   # LBPK_BUILD_DIR / RPCS3_DIR (see lbpk_paths.py)

ap = argparse.ArgumentParser()
ap.add_argument("trk")
ap.add_argument("--out", default=lbpk_paths.build("export", "tracks"))
ap.add_argument("--data", default="", help="the game's USRDIR/DATA; default: the DATA folder the track file is in")
ap.add_argument("--models", default=lbpk_paths.build("export", "models"))
ap.add_argument("--decompressor", default=lbpk_paths.build("ufg", "decompressor", "target", "ufg-decompressor-0.1.jar"))
ap.add_argument("--all", action="store_true", help="keep invisible Track Studio gadgets")
ap.add_argument("--road-pack", default="ROADS_ROADS", help="exported pack holding the road pieces")
ap.add_argument("--road-style", default="", help="piece names RD_<style>_MID_01 / RO_<style>_MID_01; default: the style named in the most used THEMES_ pack (THEGARDENS -> GARDEN)")
ap.add_argument("--no-road", action="store_true")
ap.add_argument("--edge-fence-offset", type=float, default=0.0, help="distance of the edge fence beyond the shoulder's outer edge")
ap.add_argument("--edge-fence", default="FNC_RACE01", help="fence model the game strings along the road's outer edges; 'none' for no fence")
ap.add_argument("--terrain-height", default="", help="512x512 A8R8G8B8 terrain map (alpha = height, rgb = normal), "
                "the game's 0x0C41DD00 render target; default <out>/TRACK_<NAME>/terrain_src/height_argb512.bin")
ap.add_argument("--terrain-atlas", default="", help="4096x512 DXT1 terrain material atlas (8 tiles); "
                "default <out>/TRACK_<NAME>/terrain_src/atlas_dxt1_4096x512.bin")
ap.add_argument("--capture", default="", help="a game frame capture folder of this track's race (scripted_run.ps1 with "
                "RSX_CAP_ARGB=1 RSX_CAP_TEX=2): supplies the baked terrain map and the material atlas")
ap.add_argument("--terrain-tile", type=int, default=-1, help="atlas tile 0-7; default from the track's fill material")
ap.add_argument("--terrain-repeat", type=float, default=12.0, help="world units per texture repeat")
ap.add_argument("--water-level", type=float, default=None, help="height of the water sheet (game units, Z up); default: the track's own setting")
ap.add_argument("--water-below-road", action="store_true", help="keep the water under the ground beside the road")
ap.add_argument("--no-water", action="store_true")
ap.add_argument("--verbose", action="store_true")
ap.add_argument("--no-custom", action="store_true", help="leave out custom (player-built) shapes")
ap.add_argument("--seethrough", action="store_true", help="keep custom shapes made of the invisible see-through material")
ap.add_argument("--no-anim", action="store_true", help="no motor animations")
ap.add_argument("--no-smooth", action="store_true", help="motor animations at constant speed (linear keys) instead of eased")
ap.add_argument("--animate-triggered", action="store_true", help="also animate motors that wait for a switch (they loop)")
ap.add_argument("--no-pod-interior", action="store_true", help="leave the creation-station interior out of the pod")
ap.add_argument("--matmap-png", default="", help="write the ground material map (1 px per unit, -512..512) as a PNG and exit")
a = ap.parse_args()
if not a.data:
    _p = os.path.abspath(a.trk).replace("/", os.sep).split(os.sep)
    _i = max((k for k, x in enumerate(_p) if x.upper() == "DATA"), default=-1)
    a.data = os.sep.join(_p[:_i + 1]) if _i > 0 else lbpk_paths.GAME_DATA

OBJECT, NODE, SCENE_MODEL, MODEL_DATA = 0x9B4B3EA8, 0x40836EF7, 0xA0EA6E2E, 0x6DF963B3
GADGETS = ("GDGT_", "SND_", "AI_", "LOGICGATE", "NULLMOTOR", "MOTOR_", "PISTONMOTOR", "HINGEMOTOR",
           "MICROCHIP", "MUS_", "LT_MAGICLIGHT", "CAM_", "TRIGGER", "RACE_PORTAL",
           # editor-only too (THEMES/TRACKSTUDIO and race helpers): motors, occluders,
           # the podium camera and the Track Studio volume shapes
           "ROTATEMOTOR", "PATHFOLLOWERMOTOR", "PROP_OCCLUSION", "PODIUMCAM",
           "PORTBEAM", "PORTBOX", "PORTCONE", "PORTCYLINDER", "PORTSPHERE")


def chunks(d):
    o = 0
    while o + 16 <= len(d):
        t, cs, ds, _ = struct.unpack_from(">IIII", d, o)
        if not t and not cs:
            break
        yield t, d[o + 16:o + 16 + ds]
        o += 16 + cs


def uid(x):
    return struct.unpack_from(">I", x, 12)[0]


# --- track file -----------------------------------------------------------
name = os.path.basename(a.trk).split("_0")[0].split(".")[0].upper()
raw = open(a.trk, "rb").read()
if raw[:4] == b"QCMP":
    tmp = os.path.join(a.out, name + ".trkbin")
    os.makedirs(a.out, exist_ok=True)
    subprocess.run(["java", "-jar", a.decompressor, a.trk, tmp], check=True, capture_output=True)
    raw = open(tmp, "rb").read()
    os.remove(tmp)
cl = list(chunks(raw))
nodes = {uid(x): x for t, x in cl if t == NODE}
scms = {uid(x): x for t, x in cl if t == SCENE_MODEL}

# --- model index: every model pack under DATA ------------------------------
models = {}
for dp, dn, fn in os.walk(a.data):
    for f in fn:
        if f.upper().endswith("MODELPACKSTREAMING.BIN") or f.upper() == "MODELS.BIN":
            parts = os.path.relpath(dp, a.data).replace("\\", "/").upper().split("/")
            pack = "_".join(parts[-2:])
            for t, x in chunks(open(os.path.join(dp, f), "rb").read()):
                if t == MODEL_DATA and len(x) > 0x40:
                    models.setdefault(uid(x), (pack, x[0x1C:0x40].split(b"\0")[0].decode("ascii", "replace")))


# --- custom (player-built) shapes ---------------------------------------------
# Track Studio's own shapes -- fences, signs, creatures, walls -- are not in any
# model pack: the game builds their meshes at load from outline records (chunk
# 0xBFF687E0 whose word at +0x48 is a material part, not 0x7372F1A1 = ground
# paint). The generated model is named "PolygonOp.<shape id, lowercase hex, no
# leading zeros>_Model"
# and its ID is qStringHashUpper32 of that name, which is what the scene models
# reference. Record (from +0x40): w1 own ID, w2 material part = hash of its name
# (LBP_CARD_Basic01 ...), w5 depth, w6 / w7 bevel depth / width, w8 texture
# size (u16 pair, 0x200 = 2.0), w18 loop count, then per loop: u32 point count,
# 12 header bytes, count x (x, y) floats. Extruded along local Z from 0 to depth.
_CRC = []
for _i in range(256):
    _c = _i << 24
    for _ in range(8):
        _c = ((_c << 1) ^ 0x04C11DB7) if _c & 0x80000000 else _c << 1
    _CRC.append(_c & 0xFFFFFFFF)


def hash_upper32(st):
    """UFG qStringHashUpper32: MSB-first CRC-32, init ~0, no final xor, on the upper-cased string."""
    c = 0xFFFFFFFF
    for ch in st.upper().encode("ascii"):
        c = ((c << 8) & 0xFFFFFFFF) ^ _CRC[((c >> 24) ^ ch) & 0xFF]
    return c


shape_by_model = {}   # generated model ID -> shape record
for t, x in cl:
    if t != 0xBFF687E0 or len(x) < 0x40 + 80 or struct.unpack_from(">I", x, 0x48)[0] == 0x7372F1A1:
        continue
    b = x[0x40:]
    sid = struct.unpack_from(">I", b, 4)[0]
    rec = {"id": sid, "part": struct.unpack_from(">I", b, 8)[0], "depth": struct.unpack_from(">f", b, 20)[0],
           "bevel": struct.unpack_from(">2f", b, 24), "tex": struct.unpack_from(">H", b, 32)[0] / 256.0, "loops": []}
    o, nl = 76, struct.unpack_from(">I", b, 72)[0]
    for _ in range(min(nl, 256)):
        if o + 16 > len(b):
            break
        n_ = struct.unpack_from(">I", b, o)[0]; o += 16
        if o + 8 * n_ > len(b):
            break
        rec["loops"].append([struct.unpack_from(">2f", b, o + 8 * k) for k in range(n_)]); o += 8 * n_
    shape_by_model[hash_upper32("PolygonOp.%x_Model" % sid)] = rec

# Material parts (THEMES/PARTS.BIN): "LBP_<KIND>_<Name>" then tagged strings,
# [u32 key][u32 7][name]: D9E3C3D4 = the face material's sample model,
# F80E660D = the edge trim's (models in the THEMES_* packs, e.g. CARD_BASIC01 /
# TRIM_CARDBOARDEDGE01). The shape record names the part by hash_upper32(name).
mat_parts = {}
_pp = os.path.join(a.data, "WORLD", "TRACKSTUDIO2", "THEMES", "PARTS.BIN")
if shape_by_model and os.path.isfile(_pp):
    import re
    _pd = open(_pp, "rb").read()
    _cur = None
    for _m in re.finditer(rb"[A-Za-z][A-Za-z0-9_ .]{2,}(?=\0)", _pd):
        _s = _m.group().decode()
        if re.fullmatch(r"LBP_[A-Z]+_\w+", _s):
            _cur = mat_parts.setdefault(hash_upper32(_s), {"name": _s})
        elif _cur is not None and _m.start() >= 8:
            _k = struct.unpack_from(">I", _pd, _m.start() - 8)[0]
            if _k == 0xD9E3C3D4: _cur.setdefault("face", _s.upper())
            elif _k == 0xF80E660D: _cur.setdefault("trim", _s.upper())
SEETHROUGH = hash_upper32("LBP_BASIC_SeeThrough01")


def mat_mul(m, n):  # row-major 4x4, row vectors
    return [sum(m[r * 4 + k] * n[k * 4 + c] for k in range(4)) for r in range(4) for c in range(4)]


def quat_rot(q):
    """The rotation is a quaternion stored (z, x, y, w): checked against the world
    matrices the running game builds for 300+ tilted objects (signs, fallen cones,
    rocks); a third of all objects are not just yawed. Row-vector 3x3."""
    qx, qy, qz, qw = q[1], q[2], q[0], q[3]
    return [[1 - 2 * (qy * qy + qz * qz), 2 * (qx * qy + qz * qw), 2 * (qx * qz - qy * qw)],
            [2 * (qx * qy - qz * qw), 1 - 2 * (qx * qx + qz * qz), 2 * (qy * qz + qx * qw)],
            [2 * (qx * qz + qy * qw), 2 * (qy * qz - qx * qw), 1 - 2 * (qx * qx + qy * qy)]]


# Objects joined by joints (bolts, null motors, hinges: fences, the start arch,
# anything built from several pieces) store their rotation relative to the
# object they are attached to; their positions are world space. Chunk 0x85F3F461
# is one link: [child ID] at +0x40, [parent ID] at +0x48. World rotation = own
# rotation x parent's world rotation (row vectors), up the chain -- this matches
# the game's matrices for every visible object of Tutorial Loop (480 of 496; the
# rest are joints stacked on other joints, where the check is ambiguous).
objects = {uid(x): x for t, x in cl if t == OBJECT}
joint_parent = {}
for t, x in cl:
    if t == 0x85F3F461 and len(x) >= 0x4C:
        joint_parent.setdefault(struct.unpack_from(">I", x, 0x40)[0], struct.unpack_from(">I", x, 0x48)[0])
_wrot = {}


# A hinge, piston or rotate motor is a joint axis, not a parent frame, and so is
# its MOTOR_CONNECTOR01: parts hung on one keep their own rotation chain (through
# null-motor bolts) and stop there. Checked on Tutorial Loop's race dump: all 42
# piston-driven parts that are not swinging on a string match, and the pond's
# ducks stand upright. Hinge-driven parts turn about a vertical hinge axis there,
# so their rest yaw cannot be checked that way.
def _models_of(x):
    r = set()
    for i in range(0xA0, len(x) - 3, 4):
        nid = struct.unpack_from(">I", x, i)[0]
        if nid in nodes:
            sid = struct.unpack_from(">I", nodes[nid], 0x8C)[0]
            if sid in scms:
                mid = struct.unpack_from(">I", scms[sid], 0x44)[0]
                if mid in models:
                    r.add(models[mid][1].upper())
    return r


driving_motors = {oid for oid, x in objects.items()
                  if _models_of(x) & {"HINGEMOTOR", "PISTONMOTOR", "ROTATEMOTOR", "MOTOR_CONNECTOR01"}}


def world_rot(oid, depth=0):
    if oid not in _wrot:
        r = quat_rot(struct.unpack_from(">4f", objects[oid], 0x60))
        p = joint_parent.get(oid)
        if p in objects and p != oid and depth < 64 and p not in driving_motors:
            pr = world_rot(p, depth + 1)
            r = [[sum(r[i][k] * pr[k][j] for k in range(3)) for j in range(3)] for i in range(3)]
        _wrot[oid] = r
    return _wrot[oid]


placed, unresolved, skipped = [], 0, 0
CUSTOM = "*custom"   # pack name of generated shapes
obj_models = {}   # object ID -> model names its own nodes place
for t, x in cl:
    if t != OBJECT:
        continue
    pos = struct.unpack_from(">3f", x, 0x48)
    sc = struct.unpack_from(">3f", x, 0x54)
    R = world_rot(uid(x))
    world = [R[0][0] * sc[0], R[0][1] * sc[0], R[0][2] * sc[0], 0,
             R[1][0] * sc[1], R[1][1] * sc[1], R[1][2] * sc[1], 0,
             R[2][0] * sc[2], R[2][1] * sc[2], R[2][2] * sc[2], 0,
             pos[0], pos[1], pos[2], 1]
    for i in range(0xA0, len(x) - 3, 4):
        nid = struct.unpack_from(">I", x, i)[0]
        if nid not in nodes:
            continue
        sid = struct.unpack_from(">I", nodes[nid], 0x8C)[0]
        if sid not in scms:
            continue
        mid = struct.unpack_from(">I", scms[sid], 0x44)[0]
        if mid not in models and mid in shape_by_model and not a.no_custom:
            rec = shape_by_model[mid]
            if rec["part"] == SEETHROUGH and not a.seethrough:
                skipped += 1
                continue
            local = list(struct.unpack_from(">16f", nodes[nid], 0x48))
            placed.append((CUSTOM, "%08X" % rec["id"], mat_mul(local, world), uid(x)))
            continue
        if mid not in models:
            unresolved += 1
            continue
        pack, model = models[mid]
        obj_models.setdefault(uid(x), set()).add(model.upper())
        if not a.all and model.upper().startswith(GADGETS):
            skipped += 1
            continue
        local = list(struct.unpack_from(">16f", nodes[nid], 0x48))
        placed.append((pack, model, mat_mul(local, world), uid(x)))

# --- environment: the backdrop the track places is only the base piece -------
# ENVIRONMENT/ENV_<X>/PANO<n>/SCENECHUNKS.BIN defines it as a prefab: one
# transform node (232-byte chunk) per part -- sky dome, trees, fence, grass,
# buildings, power lines, single props -- with the prefab's root model ID at
# +0x4C, the part's model ID at +0x9C and its local 4x4 matrix (row vectors)
# at +0xA8. Each part goes in at part matrix * the base's placement; collision
# meshes (*_CL) are left out.
env_parts = {}
env_roots = [os.path.join(a.data, "WORLD", "TRACKSTUDIO2", d) for d in ("ENVIRONMENT", "THEMES")]
for dp, dn, fn in (w for r in env_roots for w in os.walk(r)):
    for f in fn:
        if f.upper() != "SCENECHUNKS.BIN":
            continue
        for t, x in chunks(open(os.path.join(dp, f), "rb").read()):
            if len(x) != 232:
                continue
            root, part = struct.unpack_from(">II", x, 0x4C)[0], struct.unpack_from(">I", x, 0x9C)[0]
            if root in models and part in models and root != part:
                ent = (part, list(struct.unpack_from(">16f", x, 0xA8)))
                lst = env_parts.setdefault(models[root][1], [])
                if ent not in lst:   # the same prefab is in more than one scene file
                    lst.append(ent)
# Theme prefabs work the same way (Track Studio's pod: POD_FRONTENDPOD01 -> body,
# sides, supports, windows); a part the object already places with its own nodes
# is not added twice.
n_env = 0
for pack, model, m, oid in list(placed):
    for part, local in env_parts.get(model, []):
        ppack, pmodel = models[part]
        if pmodel.upper().endswith(("_CL", "_OC", "_LOD1", "_LOD2")) or (not a.all and pmodel.upper().startswith(GADGETS)) or pmodel.upper() in obj_models.get(oid, ()):
            continue
        placed.append((ppack, pmodel, mat_mul(local, m), oid)); n_env += 1
        if a.verbose: print("   prefab part", model, "->", pmodel)
if n_env:
    print("prefabs: %d parts added (environment, theme props)" % n_env)

# --- the pod interior ---------------------------------------------------------
# The pod menu is drawn inside the pod: WORLD/CREATIONSTATION/SCENERY.BIN lists
# its pieces as named transform records (a 4x4 row-vector matrix 96 bytes before
# each name in the second half of the file): walls, windows, ceiling, controller,
# strings, floor, background, and placers for the planet, two moons and the four
# players' karts. They go in relative to the placed frontend pod (POD_FRONTENDPOD01).
pod_world = next((m for pk, mo, m, oid in placed if mo.upper() == "POD_FRONTENDPOD01"), None)
scen = os.path.join(a.data, "WORLD", "CREATIONSTATION", "SCENERY.BIN")
if pod_world is not None and os.path.isfile(scen) and not a.no_pod_interior:
    import re
    sd = open(scen, "rb").read()[16:]
    names = [(m_.start(), m_.group().decode()) for m_ in re.finditer(rb"(?:POD|CreationStation)[A-Za-z0-9_]*", sd)]
    half = len(names) // 2
    by_name = {}
    for (pk, mo) in models.values():
        by_name.setdefault(mo.upper(), pk)
    stand_in = {"POD_PLANET01_PLACER": "POD_PLANET_LEVEL_0", "POD_MOON01_PLACER": "POD_MOON_LEVEL_0",
                "POD_MOON02_PLACER": "POD_MOON_LEVEL_0"}
    n_pod = 0
    for off, nm in names[half:]:
        if off < 96 or "PLAYER" in nm.upper():
            continue
        local = list(struct.unpack_from(">16f", sd, off - 96))
        if abs(local[15] - 1) > 1e-3:
            continue
        mo = stand_in.get(nm.upper(), nm.upper())
        if mo in by_name:
            placed.append((by_name[mo], mo, mat_mul(local, pod_world), None)); n_pod += 1
    print("pod interior: %d pieces" % n_pod)

# --- merge the model glbs ---------------------------------------------------
def read_glb(p):
    b = open(p, "rb").read()
    jl = struct.unpack_from("<I", b, 12)[0]
    j = json.loads(b[20:20 + jl])
    bin_ = b""
    o = 20 + jl
    if o + 8 <= len(b):
        bl = struct.unpack_from("<I", b, o)[0]
        bin_ = b[o + 8:o + 8 + bl]
    return j, bin_


_glb_index = None


def find_glb(pack, model):
    """<models>/<pack>/<model>.GLB; else the same model name in any exported pack
    (export_models.py names some folders differently, e.g. environment PANO packs)."""
    global _glb_index
    want = model.upper() + ".GLB"
    d = os.path.join(a.models, pack)
    if os.path.isdir(d):
        for f in os.listdir(d):
            if f.upper() == want:
                return os.path.join(d, f)
    if _glb_index is None:
        _glb_index = {}
        for dp in sorted(os.listdir(a.models)):
            full = os.path.join(a.models, dp)
            if os.path.isdir(full):
                for f in os.listdir(full):
                    _glb_index.setdefault(f.upper(), os.path.join(full, f))
    return _glb_index.get(want)


out = {"asset": {"version": "2.0", "generator": "LBPKRecomp trk_to_gltf.py"}, "scene": 0,
       "scenes": [{"name": name, "nodes": []}], "nodes": [], "meshes": [], "materials": [],
       "textures": [], "images": [], "samplers": [], "accessors": [], "bufferViews": [],
       "buffers": [{"byteLength": 0}]}
blob = bytearray()
used_ext = set()
loaded = {}   # model key -> (base node index offset list of scene roots, model json, node offset)
missing = set()


def add_model(key, path):
    """Append one glb's meshes/materials/etc.; return (its json, node remap base)."""
    j, b = read_glb(path)
    base = {k: len(out[k]) for k in ("meshes", "materials", "textures", "images", "samplers",
                                     "accessors", "bufferViews")}
    while len(blob) % 4:
        blob.append(0)
    boff = len(blob)
    blob.extend(b)
    for bv in j.get("bufferViews", []):
        bv = dict(bv); bv["buffer"] = 0; bv["byteOffset"] = bv.get("byteOffset", 0) + boff
        out["bufferViews"].append(bv)
    for ac in j.get("accessors", []):
        ac = dict(ac)
        if "bufferView" in ac:
            ac["bufferView"] += base["bufferViews"]
        out["accessors"].append(ac)
    for im in j.get("images", []):
        im = dict(im)
        if "bufferView" in im:
            im["bufferView"] += base["bufferViews"]
        out["images"].append(im)
    out["samplers"].extend(j.get("samplers", []))
    for tx in j.get("textures", []):
        tx = dict(tx)
        if "source" in tx:
            tx["source"] += base["images"]
        if "sampler" in tx:
            tx["sampler"] += base["samplers"]
        out["textures"].append(tx)

    def fix_tex(o):
        if isinstance(o, dict):
            for k, v in o.items():
                if k.endswith("Texture") and isinstance(v, dict) and "index" in v:
                    v["index"] += base["textures"]
                fix_tex(v)
        elif isinstance(o, list):
            for v in o:
                fix_tex(v)
    for mt in j.get("materials", []):
        mt = json.loads(json.dumps(mt)); fix_tex(mt); out["materials"].append(mt)
    for me in j.get("meshes", []):
        me = json.loads(json.dumps(me))
        for p in me.get("primitives", []):
            p["attributes"] = {k: v + base["accessors"] for k, v in p["attributes"].items()}
            if "indices" in p:
                p["indices"] += base["accessors"]
            if "material" in p:
                p["material"] += base["materials"]
            for tg in p.get("targets", []):
                for k in tg:
                    tg[k] += base["accessors"]
        out["meshes"].append(me)
    used_ext.update(j.get("extensionsUsed", []))
    return j, base


def copy_tree(j, base, ni):
    """Copy model node ni (and children) into out; return the new index."""
    n = json.loads(json.dumps(j["nodes"][ni]))
    n.pop("skin", None)
    if "mesh" in n:
        n["mesh"] += base["meshes"]
    kids = n.pop("children", [])
    idx = len(out["nodes"])
    out["nodes"].append(n)
    if kids:
        out["nodes"][idx]["children"] = [copy_tree(j, base, k) for k in kids]
    return idx


custom_mesh = {}   # shape ID -> mesh index (None: nothing to build)
node_oid = {}      # top-level instance node -> (object ID, world matrix)
n_custom = 0
def put_acc(data, ctype, typ, fmt, minmax=False, target=None):
    while len(blob) % 4:
        blob.append(0)
    off = len(blob)
    for e in data:
        blob.extend(struct.pack("<" + fmt, *e))
    bv = {"buffer": 0, "byteOffset": off, "byteLength": len(blob) - off}
    if target:
        bv["target"] = target
    out["bufferViews"].append(bv)
    acc = {"bufferView": len(out["bufferViews"]) - 1, "componentType": ctype, "count": len(data), "type": typ}
    if minmax:
        n_ = len(data[0])
        acc["min"] = [min(e[i] for e in data) for i in range(n_)]
        acc["max"] = [max(e[i] for e in data) for i in range(n_)]
    out["accessors"].append(acc)
    return len(out["accessors"]) - 1


def _area(L):
    return 0.5 * sum(L[i][0] * L[(i + 1) % len(L)][1] - L[(i + 1) % len(L)][0] * L[i][1] for i in range(len(L)))


def _inside(pt, L):
    c = False
    for i in range(len(L)):
        (x1, y1), (x2, y2) = L[i], L[i - 1]
        if (y1 > pt[1]) != (y2 > pt[1]) and pt[0] < (x2 - x1) * (pt[1] - y1) / (y2 - y1) + x1:
            c = not c
    return c


def _clean(L):
    out_ = []
    for p_ in L:
        if not out_ or math.dist(out_[-1], p_) > 1e-5:
            out_.append(tuple(p_))
    while len(out_) > 1 and math.dist(out_[0], out_[-1]) <= 1e-5:
        out_.pop()
    return out_


def triangulate(outer, holes):
    """Ear clipping; holes joined to the outline by bridges (outer CCW, holes CW).
    Returns triangles as triples of points."""
    poly = list(outer)
    for h in sorted(holes, key=lambda h: -max(p_[0] for p_ in h)):
        hi = max(range(len(h)), key=lambda k: h[k][0]); hp = h[hi]
        # nearest outline vertex the hole's rightmost point can see
        best, bd = None, float("inf")
        for k, q in enumerate(poly):
            d = math.dist(q, hp)
            if d >= bd:
                continue
            ok = True
            for e in range(len(poly)):
                a_, b_ = poly[e], poly[(e + 1) % len(poly)]
                if q in (a_, b_):
                    continue
                if _seg_x(hp, q, a_, b_):
                    ok = False; break
            if ok:
                for e in range(len(h)):
                    a_, b_ = h[e], h[(e + 1) % len(h)]
                    if hp in (a_, b_):
                        continue
                    if _seg_x(hp, q, a_, b_):
                        ok = False; break
            if ok:
                best, bd = k, d
        if best is None:
            best = min(range(len(poly)), key=lambda k: math.dist(poly[k], hp))
        ring = h[hi:] + h[:hi] + [hp]
        poly = poly[:best + 1] + ring + [poly[best]] + poly[best + 1:]
    tris = []
    idx = list(range(len(poly)))
    guard = 0
    while len(idx) > 3 and guard < 4 * len(poly) * len(poly):
        guard += 1
        n_ = len(idx); found = False
        for i in range(n_):
            a_, b_, c_ = poly[idx[i - 1]], poly[idx[i]], poly[idx[(i + 1) % n_]]
            cr = (b_[0] - a_[0]) * (c_[1] - a_[1]) - (b_[1] - a_[1]) * (c_[0] - a_[0])
            if cr <= 1e-12:
                continue
            ear = True
            for j in idx:
                p_ = poly[j]
                if p_ in (a_, b_, c_):
                    continue
                if _in_tri(p_, a_, b_, c_):
                    ear = False; break
            if ear:
                tris.append((a_, b_, c_)); del idx[i]; found = True
                break
        if not found:   # degenerate leftovers: clip the flattest corner
            i = min(range(n_), key=lambda i: abs((poly[idx[i]][0] - poly[idx[i - 1]][0]) * (poly[idx[(i + 1) % n_]][1] - poly[idx[i - 1]][1])
                                                 - (poly[idx[i]][1] - poly[idx[i - 1]][1]) * (poly[idx[(i + 1) % n_]][0] - poly[idx[i - 1]][0])))
            del idx[i]
    if len(idx) == 3:
        tris.append(tuple(poly[k] for k in idx))
    return tris


def _seg_x(p1, p2, p3, p4):
    def o(a_, b_, c_):
        return (b_[0] - a_[0]) * (c_[1] - a_[1]) - (b_[1] - a_[1]) * (c_[0] - a_[0])
    d1, d2, d3, d4 = o(p3, p4, p1), o(p3, p4, p2), o(p1, p2, p3), o(p1, p2, p4)
    return ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0)) and abs(d1) > 1e-12 and abs(d2) > 1e-12


def _in_tri(p_, a_, b_, c_):
    def o(u, v, w):
        return (v[0] - u[0]) * (w[1] - u[1]) - (v[1] - u[1]) * (w[0] - u[0])
    return o(a_, b_, p_) >= 0 and o(b_, c_, p_) >= 0 and o(c_, a_, p_) >= 0


def _offset(L, w):
    """Move each vertex of a CCW-or-CW loop inward by w along its corner bisector."""
    if w <= 0:
        return list(L)
    sgn = 1 if _area(L) > 0 else -1
    out_ = []
    for i in range(len(L)):
        p0, p1, p2 = L[i - 1], L[i], L[(i + 1) % len(L)]
        def nrm(a_, b_):
            dx, dy = b_[0] - a_[0], b_[1] - a_[1]; ln = math.hypot(dx, dy) or 1
            return (-dy / ln * sgn, dx / ln * sgn)   # inward normal
        n1, n2 = nrm(p0, p1), nrm(p1, p2)
        bx, by = n1[0] + n2[0], n1[1] + n2[1]; bl = math.hypot(bx, by)
        if bl < 1e-6:
            bx, by, bl = n1[0], n1[1], 1.0
        bx, by = bx / bl, by / bl
        cosh = max(bx * n1[0] + by * n1[1], 0.35)   # cap spikes at sharp corners
        out_.append((p1[0] + bx * w / cosh, p1[1] + by * w / cosh))
    return out_


_shape_mats = {}


def shape_material(part, kind):
    """Material index for a material part's face or trim, from its sample model."""
    mp = mat_parts.get(part, {})
    nm = mp.get(kind) or ("CARD_BASIC01" if kind == "face" else "TRIM_CARDBOARDEDGE01")
    if nm in _shape_mats:
        return _shape_mats[nm]
    pth = find_glb("THEMES_COMMON", nm)
    if not pth and kind == "trim":
        pth = find_glb("THEMES_COMMON", mp.get("face") or "CARD_BASIC01")
    mi = None
    if pth:
        jj, bb = add_model(("*mat", nm), pth)
        if jj.get("materials"):
            mi = bb["materials"]
    _shape_mats[nm] = mi
    return mi


def build_shape(rec):
    """Extrude a shape record's outline into a mesh: faces at z = 0 and z = depth
    with the part's face material, side walls (and bevels) with its trim."""
    loops = [L for L in (_clean(L) for L in rec["loops"]) if len(L) >= 3 and abs(_area(L)) > 1e-8]
    if not loops:
        return None
    depth = max(rec["depth"], 1e-3)
    bz = min(max(rec["bevel"][0], 0.0), depth / 2)    # bevel depth (z)
    bw = max(rec["bevel"][1], 0.0)                     # bevel width (inset of the faces)
    # even-odd nesting: a loop inside an odd number of others is a hole
    depthn = [sum(1 for j, M in enumerate(loops) if j != i and _inside(L[0], M)) for i, L in enumerate(loops)]
    fixed = []
    for L, dn in zip(loops, depthn):
        want_ccw = dn % 2 == 0
        fixed.append(L if (_area(L) > 0) == want_ccw else L[::-1])
    loops = fixed
    bw = min(bw, 0.45 * min(math.sqrt(abs(_area(L))) for L in loops)) if bw > 0 else 0.0
    inset = [_offset(L, bw) for L in loops]
    tex = rec["tex"] or 2.0
    rep_ = 4.0 * tex          # world units per face texture repeat (estimate)
    face_P, face_N, face_U, face_I = [], [], [], []
    trim_P, trim_N, trim_U, trim_I = [], [], [], []
    for i, (L, dn) in enumerate(zip(loops, depthn)):
        if dn % 2:
            continue
        holes = [inset[j] for j, M in enumerate(loops) if depthn[j] == dn + 1 and _inside(M[0], L)]
        tris = triangulate(inset[i], holes)
        for z, nz in ((depth, 1.0), (0.0, -1.0)):
            for tri in tris:
                order = tri if nz > 0 else (tri[0], tri[2], tri[1])
                for q in order:
                    face_I.append(len(face_P))
                    face_P.append((q[0], q[1], z)); face_N.append((0.0, 0.0, nz))
                    face_U.append((q[0] / rep_, -q[1] / rep_))
    # sides: back bevel, wall, front bevel -- rings at (outline, z) heights
    for L, Li in zip(loops, inset):
        rings = [(Li, 0.0), (L, bz), (L, depth - bz), (Li, depth)] if (bz > 0 or bw > 0) else [(L, 0.0), (L, depth)]
        per = [0.0]
        for k in range(len(L)):
            per.append(per[-1] + math.dist(L[k], L[(k + 1) % len(L)]))
        for r in range(len(rings) - 1):
            (A, za), (B, zb) = rings[r], rings[r + 1]
            if abs(zb - za) < 1e-6 and A is B:
                continue
            va, vb = za / depth, zb / depth
            for k in range(len(L)):
                k2 = (k + 1) % len(L)
                quad = [(A[k], za), (A[k2], za), (B[k2], zb), (B[k], zb)]
                ex, ey = L[k2][0] - L[k][0], L[k2][1] - L[k][1]; el = math.hypot(ex, ey) or 1
                nx, ny = ey / el, -ex / el      # outward for CCW outlines / CW holes
                # tilt the bevel normals
                dz = zb - za
                dxy = (A[k][0] - B[k][0]) * nx + (A[k][1] - B[k][1]) * ny
                nn = (nx * abs(dz), ny * abs(dz), dxy if r == 0 else -dxy)
                if r == len(rings) - 2 and len(rings) == 4:
                    nn = (nx * abs(dz), ny * abs(dz), abs(dxy))
                elif r == 0 and len(rings) == 4:
                    nn = (nx * abs(dz), ny * abs(dz), -abs(dxy))
                ln = math.sqrt(sum(c * c for c in nn)) or 1
                nn = tuple(c / ln for c in nn)
                us = (per[k] / max(depth, 0.25), per[k + 1] / max(depth, 0.25))
                uv = [(us[0], va), (us[1], va), (us[1], vb), (us[0], vb)]
                base_ = len(trim_P)
                for (pt, z), t_ in zip(quad, uv):
                    trim_P.append((pt[0], pt[1], z)); trim_N.append(nn); trim_U.append(t_)
                trim_I.extend([base_, base_ + 1, base_ + 2, base_, base_ + 2, base_ + 3])
    prims = []
    for P_, N_, U_, I_, kind in ((face_P, face_N, face_U, face_I, "face"), (trim_P, trim_N, trim_U, trim_I, "trim")):
        if not I_:
            continue
        pr = {"attributes": {"POSITION": put_acc(P_, 5126, "VEC3", "3f", True, 34962),
                             "NORMAL": put_acc(N_, 5126, "VEC3", "3f", target=34962),
                             "TEXCOORD_0": put_acc(U_, 5126, "VEC2", "2f", target=34962)},
              "indices": put_acc([(q,) for q in I_], 5125, "SCALAR", "I", target=34963)}
        mi = shape_material(rec["part"], kind)
        if mi is not None:
            pr["material"] = mi
        prims.append(pr)
    if not prims:
        return None
    out["meshes"].append({"name": "PolygonOp_%08x_%s" % (rec["id"], mat_parts.get(rec["part"], {}).get("name", "%08X" % rec["part"])),
                          "primitives": prims})
    return len(out["meshes"]) - 1


for pack, model, m, _oid in placed:
    if pack == CUSTOM:
        if model not in custom_mesh:
            custom_mesh[model] = build_shape(next(r for r in shape_by_model.values() if "%08X" % r["id"] == model))
        if custom_mesh[model] is not None:
            out["scenes"][0]["nodes"].append(len(out["nodes"]))
            node_oid[len(out["nodes"])] = (_oid, m)
            out["nodes"].append({"name": "PolygonOp_" + model.lower(), "matrix": [round(v, 6) for v in m],
                                 "mesh": custom_mesh[model]})
            n_custom += 1
        continue
    key = (pack, model)
    if key not in loaded:
        p = find_glb(pack, model)
        if not p:
            missing.add(key)
            continue
        loaded[key] = add_model(key, p)
    j, base = loaded[key]
    roots = j["scenes"][j.get("scene", 0)]["nodes"] if j.get("scenes") else []
    inst = {"name": model, "matrix": [round(v, 6) for v in m],
            "children": [copy_tree(j, base, r) for r in roots]}
    out["scenes"][0]["nodes"].append(len(out["nodes"]))
    node_oid[len(out["nodes"])] = (_oid, m)
    out["nodes"].append(inst)

# --- motors: hinges, pistons and rotators as glTF animation -------------------
# Gadget settings are (set ID, key hash, f32 value) triples in chunk 0xE8539505
# (u32 count at +0x40, triples from +0x48); a gadget's set ID is its scene
# model's ID. HINGEMOTOR: Angle (degrees), Time (s per swing), Pause; PISTONMOTOR:
# Distance, Time, Pause; ROTATEMOTOR: Speed. InputAction 1 runs all the time, 2
# waits for a switch. The motor moves everything linked below it (link chunk
# 0x85F3F461 child -> parent: motor -> MOTOR_CONNECTOR01 -> the parts). Hinges
# turn about the motor's local Z (21 of 24 hinged parts in a race memory dump
# keep their distance along it); the piston axis (local Z) and rotate speed scale are
# assumptions. Each motor becomes a pivot node at the motor with an animated
# child holding its parts; nested motors nest.
n_anim = 0
SMOOTH_HZ = 30   # keys per second of an eased motor cycle
if not a.no_anim:
    MOTOR_KEYS = {hash_upper32(k): k for k in ("Angle", "Time", "Pause", "Distance", "Speed", "InputAction",
                                                  "StartDistance", "Sync")}
    msets = {}
    for t, x in cl:
        if t == 0xE8539505 and len(x) >= 0x48:
            cnt_ = struct.unpack_from(">I", x, 0x40)[0]
            for i in range(cnt_):
                if 0x48 + 12 * i + 12 > len(x):
                    break
                sid_, k_, v_ = struct.unpack_from(">IIf", x, 0x48 + 12 * i)
                if k_ in MOTOR_KEYS:
                    msets.setdefault(sid_, {})[MOTOR_KEYS[k_]] = v_
    motors = {}
    for oid, x in objects.items():
        kinds_ = obj_models.get(oid, set())
        kind = next((k for k in ("HINGEMOTOR", "PISTONMOTOR", "ROTATEMOTOR") if k in kinds_), None)
        if not kind:
            continue
        prm = {}
        for i in range(0xA0, len(x) - 3, 4):
            nid = struct.unpack_from(">I", x, i)[0]
            if nid in nodes:
                prm = msets.get(struct.unpack_from(">I", nodes[nid], 0x8C)[0], prm) or prm
        if prm.get("InputAction", 1) != 1 and not a.animate_triggered:
            continue
        motors[oid] = (kind, prm)

    def owner_motor(oid):
        seen_ = set()
        p_ = joint_parent.get(oid)
        while p_ is not None and p_ not in seen_:
            if p_ in motors:
                return p_
            seen_.add(p_); p_ = joint_parent.get(p_)
        return None

    def inv_rigid(m):   # inverse of a row-vector rotation+translation matrix
        R = [[m[r * 4 + c] for c in range(3)] for r in range(3)]
        t = m[12:15]
        Rt = [[R[c][r] for c in range(3)] for r in range(3)]
        ti = [-sum(t[k] * Rt[k][c] for k in range(3)) for c in range(3)]
        return [Rt[0][0], Rt[0][1], Rt[0][2], 0, Rt[1][0], Rt[1][1], Rt[1][2], 0,
                Rt[2][0], Rt[2][1], Rt[2][2], 0, ti[0], ti[1], ti[2], 1]

    mworld, anim_node = {}, {}
    for oid in motors:
        R = world_rot(oid)
        pos_ = struct.unpack_from(">3f", objects[oid], 0x48)
        mworld[oid] = [R[0][0], R[0][1], R[0][2], 0, R[1][0], R[1][1], R[1][2], 0,
                       R[2][0], R[2][1], R[2][2], 0, pos_[0], pos_[1], pos_[2], 1]
    for oid in motors:   # pivot + animated child for every motor
        pv = len(out["nodes"]); out["nodes"].append({"name": "MOTOR_%08X_%s" % (oid, motors[oid][0]), "children": []})
        an = len(out["nodes"]); out["nodes"].append({"name": "MOTOR_%08X_anim" % oid, "children": []})
        out["nodes"][pv]["children"].append(an)
        anim_node[oid] = (pv, an)
    roots_ = out["scenes"][0]["nodes"]
    for oid in motors:   # place each pivot under its owning motor (or the scene)
        pv, _an = anim_node[oid]
        om = owner_motor(oid)
        m = mworld[oid]
        if om is not None:
            m = mat_mul(m, inv_rigid(mworld[om]))
            out["nodes"][anim_node[om][1]]["children"].append(pv)
        else:
            roots_.append(pv)
        out["nodes"][pv]["matrix"] = [round(v, 6) for v in m]
    moved = set()
    for ni, (oid, m) in node_oid.items():
        om = owner_motor(oid) if oid is not None else None
        if om is None:
            continue
        out["nodes"][ni]["matrix"] = [round(v, 6) for v in mat_mul(m, inv_rigid(mworld[om]))]
        out["nodes"][anim_node[om][1]]["children"].append(ni)
        moved.add(ni)
    out["scenes"][0]["nodes"] = [n_ for n_ in roots_ if n_ not in moved]
    # keyframes
    channels, samplers, cycles = [], [], []

    def key_acc(vals, typ):
        return put_acc([v if isinstance(v, tuple) else (v,) for v in vals], 5126, typ,
                       {"SCALAR": "f", "VEC3": "3f", "VEC4": "4f"}[typ], minmax=(typ == "SCALAR"))
    for oid, (kind, prm) in motors.items():
        an = anim_node[oid][1]
        if not out["nodes"][an]["children"]:
            continue
        T_ = max(prm.get("Time", 1.0), 0.05); P_ = max(prm.get("Pause", 0.0), 0.0)
        if kind == "ROTATEMOTOR":
            spd = prm.get("Speed", 1.0) * 36.0          # degrees per second (assumed scale)
            per = 360.0 / max(abs(spd), 1e-3)
            times = [per * k / 4 for k in range(5)]
            vals = [(0.0, 0.0, math.sin(math.radians(90 * k * (1 if spd >= 0 else -1)) / 2),
                     math.cos(math.radians(90 * k) / 2)) for k in range(5)]
            path, typ = "rotation", "VEC4"
        elif kind == "HINGEMOTOR":
            # swings +-Angle around the rest pose (live angles in the dump lie
            # within +-Angle); Time per swing, Pause at each end
            A_ = math.radians(prm.get("Angle", 30.0))
            times = [0.0, T_ / 2, T_ / 2 + P_, 1.5 * T_ + P_, 1.5 * T_ + 2 * P_, 2 * T_ + 2 * P_]
            angs = [0.0, A_, A_, -A_, -A_, 0.0]
            vals = [(0.0, 0.0, math.sin(g_ / 2), math.cos(g_ / 2)) for g_ in angs]
            path, typ = "rotation", "VEC4"
        else:
            D_ = prm.get("Distance", 1.0)
            times = [0.0, T_, T_ + P_, 2 * T_ + P_, 2 * T_ + 2 * P_]
            vals = [(0.0, 0.0, d_) for d_ in (0.0, D_, D_, 0.0, 0.0)]
            path, typ = "translation", "VEC3"
        n_anim += 1
        if kind != "ROTATEMOTOR" and not a.no_smooth:
            # Eased motion: each move starts and stops gently (smoothstep), the
            # way the game's motors look, instead of constant speed with a hard
            # stop. A hinge's swing runs -Angle -> +Angle as ONE move (the rest
            # pose, where the cycle starts, is mid-swing); a piston's runs
            # 0 -> Distance and back. Baked at SMOOTH_HZ keys per second.
            ease = lambda u: u * u * (3.0 - 2.0 * u)
            per_ = 2 * T_ + 2 * P_
            n_ = max(8, int(math.ceil(per_ * SMOOTH_HZ)))
            times, vals = [], []
            for k in range(n_ + 1):
                t_ = per_ * k / n_
                if kind == "HINGEMOTOR":
                    tau = (t_ + T_ / 2) % per_           # 0 = start of a -A -> +A swing
                    if tau < T_: g_ = -A_ + 2 * A_ * ease(tau / T_)
                    elif tau < T_ + P_: g_ = A_
                    elif tau < 2 * T_ + P_: g_ = A_ - 2 * A_ * ease((tau - T_ - P_) / T_)
                    else: g_ = -A_
                    vals.append((0.0, 0.0, math.sin(g_ / 2), math.cos(g_ / 2)))
                else:
                    if t_ < T_: d_ = D_ * ease(t_ / T_)
                    elif t_ < T_ + P_: d_ = D_
                    elif t_ < 2 * T_ + P_: d_ = D_ * (1.0 - ease((t_ - T_ - P_) / T_))
                    else: d_ = 0.0
                    vals.append((0.0, 0.0, d_))
                times.append(t_)
        elif P_ == 0.0:   # drop duplicate key times
            keep = [0, 1, 3, 5] if len(times) == 6 else [0, 1, 3]
            times = [times[k] for k in keep]; vals = [vals[k] for k in keep]
        cycles.append((an, path, typ, times, vals))
    # One clip plays every motor: repeat each cycle to fill the longest one,
    # its period stretched a little so the clip loops without a jump.
    clip_len = max((c[3][-1] for c in cycles), default=0.0)
    for an, path, typ, times, vals in cycles:
        per = times[-1]
        reps = max(1, round(clip_len / per)) if per > 0 else 1
        k_ = clip_len / (per * reps) if per > 0 else 1.0
        T2, V2 = [], []
        for r in range(reps):
            for i, (t_, v_) in enumerate(zip(times, vals)):
                if r and i == 0:
                    continue
                T2.append((r * per + t_) * k_); V2.append(v_)
        times, vals = T2, V2
        samplers.append({"input": key_acc(times, "SCALAR"), "output": key_acc(vals, typ), "interpolation": "LINEAR"})
        channels.append({"sampler": len(samplers) - 1, "target": {"node": an, "path": path}})
    if channels:
        out["animations"] = [{"name": "LBPK_Motors", "channels": channels, "samplers": samplers}]
        print("motors: %d animated (%s)" % (n_anim, ", ".join("%s x%d" % kv for kv in
              __import__("collections").Counter(k for k, _ in motors.values()).most_common())))

# --- road: road-pack pieces bent along the track splines ---------------------
# TRACK_DEFINITION (0x580579B6): after the 0x40-byte resource header, i16 flags,
# i16 theme, i32 control point count n, then 5 cubic Hermite splines, each 256
# positions then 256 tangents (vec3, big-endian, padded to 256). Spline 0 is
# the centreline, 1/2 the road edges (right/left looking along the track,
# +-14 at the start of Tutorial Loop), 3/4 the outer (shoulder) edges.
# Road pieces are modelled with X across (deck -10..10, shoulder -17..-10 on
# the left), Y along (one piece = 20 units), Z up: the deck is stretched onto
# the edge splines, the shoulder onto edge..outer, mirrored for the right side.
COMP = {5120: ("b", 1), 5121: ("B", 1), 5122: ("h", 2), 5123: ("H", 2), 5125: ("I", 4), 5126: ("f", 4)}
NCOMP = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}


def acc_read(j, b, ai):
    ac = j["accessors"][ai]; bv = j["bufferViews"][ac["bufferView"]]
    fmt, sz = COMP[ac["componentType"]]; nc = NCOMP[ac["type"]]
    st = bv.get("byteStride", sz * nc); off = bv.get("byteOffset", 0) + ac.get("byteOffset", 0)
    return [struct.unpack_from("<%d%s" % (nc, fmt), b, off + i * st) for i in range(ac["count"])], ac


def herm(p0, t0, p1, t1, s):
    h00 = 2 * s ** 3 - 3 * s ** 2 + 1; h10 = s ** 3 - 2 * s ** 2 + s
    h01 = -2 * s ** 3 + 3 * s ** 2; h11 = s ** 3 - s ** 2
    return [h00 * p0[k] + h10 * t0[k] + h01 * p1[k] + h11 * t1[k] for k in range(3)]


road_pieces = 0
fence_nodes = []   # (node index, start, end): set on the terrain once it is built
road_samples = []   # (x, y) along the centreline, for the water level
road_cal = []       # (x, y, z) road spline points, to calibrate the terrain heights
td = [x for t, x in cl if t == 0x580579B6]
# The count is a u16 (low half); the high half is a flag (0-2). Arenas have no road (n = 0).
if td and not a.no_road and 2 <= (struct.unpack_from(">I", td[0], 0x44)[0] & 0xFFFF) <= 256:
    x = td[0]
    n = struct.unpack_from(">I", x, 0x44)[0] & 0xFFFF
    S, o = [], 0x48
    for s in range(5):
        Pp = [struct.unpack_from(">3f", x, o + i * 12) for i in range(n)]; o += 256 * 12
        Tt = [struct.unpack_from(">3f", x, o + i * 12) for i in range(n)]; o += 256 * 12
        S.append((Pp, Tt))
    closed = math.dist(S[0][0][0], S[0][0][-1]) < 1e-3

    def ev(sp, u):  # u in [0, n-1]
        i = min(int(u), n - 2); s = u - i
        Pp, Tt = S[sp]
        return herm(Pp[i], Tt[i], Pp[i + 1], Tt[i + 1], s)
    # arc length table on the centreline
    SUB = 64
    us = [k / SUB for k in range((n - 1) * SUB + 1)]
    pts = [ev(0, u) for u in us]
    arc = [0.0]
    for k in range(1, len(pts)):
        arc.append(arc[-1] + math.dist(pts[k - 1], pts[k]))
    total = arc[-1]

    def u_at(dist):
        dist = max(0.0, min(total, dist))
        lo, hi = 0, len(arc) - 1
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if arc[mid] <= dist: lo = mid
            else: hi = mid
        f = (dist - arc[lo]) / max(arc[hi] - arc[lo], 1e-9)
        return us[lo] + f * (us[hi] - us[lo])
    road_samples = [(pp[0], pp[1]) for pp in pts[::8]]
    # control points of the centreline and both edges, to calibrate the terrain heights
    road_cal = [struct.unpack_from(">3f", x, 0x48 + sp_ * 2 * 256 * 12 + i_ * 12) for sp_ in (0, 1, 2) for i_ in range(n)]
    count = max(1, round(total / 20.0))
    plen = total / count

    # One road piece per spline segment: the track's sections (below) are one per
    # segment, 20 nominal units apart, and a piece's Y 0..20 is stretched over
    # its segment by arc length.
    seg_arc = []
    for i in range(n - 1):
        L, prev = [0.0], ev(0, i)
        for k in range(1, 17):
            q = ev(0, i + k / 16.0); L.append(L[-1] + math.dist(prev, q)); prev = q
        seg_arc.append(L)

    def u_seg(i, f):
        L = seg_arc[i]; d = max(0.0, min(1.0, f)) * L[-1]
        for k in range(16):
            if L[k + 1] >= d or k == 15:
                return i + (k + (d - L[k]) / max(L[k + 1] - L[k], 1e-9)) / 16.0

    def place(px, py, pz, seg, side):
        """Piece-local vertex -> world, for the piece on segment seg; side -1 =
        mirrored onto the right. Deck X -10..10 spans the edge splines (2 left,
        1 right); beyond them, 7 units of shoulder out to the outer splines (4, 3)."""
        u = u_seg(seg, py / 20.0)
        X = px if side > 0 else -px
        if -10.0 <= X <= 10.0:
            l, r = ev(2, u), ev(1, u); f = (X + 10.0) / 20.0
            p = [l[i] + (r[i] - l[i]) * f for i in range(3)]
        else:
            e, ou = (ev(2, u), ev(4, u)) if X < 0 else (ev(1, u), ev(3, u))
            f = (abs(X) - 10.0) / 7.0
            p = [e[i] + (ou[i] - e[i]) * f for i in range(3)]
        p[2] += pz
        return p

    # Sections: after the splines, u32 count, then 28-byte entries [flags][0]
    # [f32 offset = segment * 20][0][part][part][0]. Flag bit 0x8 marks an edge
    # (bit 0: 0 left, 1 right; 0x800 / 0x1000 a per-side option), otherwise the
    # surface (0x2000 road, 0x80 bridge). Parts are hash_upper32 of their names
    # in ROADS/PARTS.BIN (Track_Surface_GardenRoad, Track_Edge_Runoff, ...), and
    # each part record names its pieces by model ID: *_MID_*, *_START_* (Y 10..20,
    # where the part begins) and *_END_* (Y 0..10, where it stops).
    import re
    from collections import Counter, defaultdict
    sections = defaultdict(dict)
    so = 0x48 + 5 * 2 * 256 * 12
    if so + 4 <= len(x):
        sc_n = struct.unpack_from(">I", x, so)[0]
        for k in range(min(sc_n, 4096)):
            if so + 4 + 28 * (k + 1) > len(x):
                break
            fl, _z, off, _t, pid, _p2, _z2 = struct.unpack_from(">IIfIIII", x, so + 4 + 28 * k)
            seg = int(round(off / 20.0))
            if 0 <= seg < n - 1:
                sections[seg]["edge%d" % (fl & 1) if fl & 0x8 else "surf"] = pid
    part_models = {}
    pp = os.path.join(a.data, "WORLD", "TRACKSTUDIO2", "ROADS", "PARTS.BIN")
    if sections and os.path.isfile(pp):
        pd = open(pp, "rb").read()
        pnames = [(mm.start(), mm.group().decode()) for mm in re.finditer(rb"Track_[A-Za-z0-9_]+(?=\0)", pd)]
        for ii, (po, pn) in enumerate(pnames):
            pend = pnames[ii + 1][0] if ii + 1 < len(pnames) else len(pd)
            got = {}
            for kk in range(po, pend - 3):
                v = struct.unpack_from(">I", pd, kk)[0]
                if v in models:
                    mn = models[v][1].upper()
                    if mn.endswith(("_CL", "_CL1", "_OC")) or "XSPLIT" in mn:
                        continue
                    for tag in ("_START_", "_END_", "_MID_"):
                        if tag in mn:
                            got.setdefault(tag, models[v]); break
            part_models.setdefault(hash_upper32(pn), (pn, got))
    road_inst = defaultdict(list)    # (pack, model, side) -> segments
    if sections and part_models:
        segs = n - 1
        used = Counter()
        for kind, side in (("surf", 1), ("edge0", 1), ("edge1", -1)):
            for i in range(segs):
                P = sections[i].get(kind)
                Q = sections[(i - 1) % segs].get(kind) if (closed or i > 0) else None
                pm = part_models.get(P, (None, {}))[1]
                qm = part_models.get(Q, (None, {}))[1]
                if P == Q:
                    picks = [pm.get("_MID_")]
                else:   # the old part ends in the first half, the new one starts in the second
                    picks = [qm.get("_END_") or None, pm.get("_START_") or pm.get("_MID_")]
                for pk in picks:
                    if pk:
                        road_inst[(pk[0], pk[1], side)].append(i)
                if P in part_models:
                    used[part_models[P][0]] += 1
        print("road: %d sections, parts %s" % (segs, ", ".join("%s x%d" % kv for kv in used.most_common())))
    style = a.road_style
    road_variant = 0
    if not style and not road_inst:
        # The track's sections name road parts by ID (Track_Edge_BlackboardSidewalk01 ...);
        # ROADS/PARTS.BIN stores each part as [u32 ID][u32 ?][name].
        import re
        pp = os.path.join(a.data, "WORLD", "TRACKSTUDIO2", "ROADS", "PARTS.BIN")
        if os.path.isfile(pp):
            pd = open(pp, "rb").read()
            parts = {}
            for mm in re.finditer(rb"Track_(?:Edge|Surface)_[A-Za-z0-9]+", pd):
                st = mm.start()
                if st >= 8:
                    parts[struct.unpack_from(">I", pd, st - 8)[0]] = mm.group().decode()
            from collections import Counter
            ref = Counter(parts[v] for v in struct.unpack_from(">%dI" % (len(x) // 4), x[:len(x) // 4 * 4]) if v in parts)
            for nm, _ in ref.most_common():
                mm = re.match(r"Track_(?:Edge|Surface)_([A-Za-z]+?)(?:Sidewalk|Road|Bridge|Edge)(\d*)", nm)
                if mm and find_glb(a.road_pack, "RD_%s_MID_01" % mm.group(1).upper()):
                    style = mm.group(1).upper()
                    if mm.group(2): road_variant = int(mm.group(2))   # SkySidewalk03 -> *_SKY_MID_03
                    print("road style:", style, "variant", road_variant or 1, "(track part %s)" % nm); break
    if not style and not road_inst:
        styles = []
        d = os.path.join(a.models, a.road_pack)
        if os.path.isdir(d):
            styles = sorted({f.upper()[3:-len("_MID_01.GLB")] for f in os.listdir(d)
                             if f.upper().startswith("RD_") and f.upper().endswith("_MID_01.GLB")})
        from collections import Counter
        themes = Counter(pk for pk, *_ in placed if pk.startswith("THEMES_") and pk not in ("THEMES_COMMON", "THEMES_RACE", "THEMES_TRACKSTUDIO"))
        for th, _ in themes.most_common():
            hit = [st for st in styles if st in th[len("THEMES_"):]]
            if hit:
                style = max(hit, key=len); break
        style = style or "RACE"
        print("road style:", style, "(from", (themes.most_common(1) or [("none",)])[0][0] + ")")
    a.road_style = style
    def first_piece(kind):   # the track's variant, else the first that exists (SPACE has no RO_*_MID_01)
        for k in ([road_variant] if road_variant else []) + list(range(1, 6)):
            nm = "%s_%s_MID_%02d" % (kind, a.road_style, k)
            if find_glb(a.road_pack, nm):
                return nm
        return "%s_%s_MID_01" % (kind, a.road_style)
    if not road_inst:   # no usable sections: one style all the way round
        rd, ro = first_piece("RD"), first_piece("RO")
        for model, side in ((rd, 1), (ro, 1), (ro, -1)):
            road_inst[(a.road_pack, model, side)] = list(range(n - 1))
    road_node = {"name": "ROAD", "children": []}
    for (rpack, model, side), segl in sorted(road_inst.items()):
        p = find_glb(rpack, model)
        if not p:
            print("   no road piece:", rpack + "/" + model); continue
        key = (rpack, model)
        if key not in loaded:
            loaded[key] = add_model(key, p)
        j, base = loaded[key]
        _, b = read_glb(p)
        prims = []
        for me in j["meshes"]:
            for pr in me["primitives"]:
                pos, _ = acc_read(j, b, pr["attributes"]["POSITION"])
                idx = [i[0] for i in acc_read(j, b, pr["indices"])[0]] if "indices" in pr else list(range(len(pos)))
                others = {k: acc_read(j, b, v) for k, v in pr["attributes"].items() if k not in ("POSITION", "NORMAL")}
                P_out, I_out, O_out = [], [], {k: [] for k in others}
                for k in segl:
                    vb = len(P_out)
                    for v in pos:
                        P_out.append(place(v[0], v[1], v[2], k, side))
                    for kk, (vals, _) in others.items():
                        O_out[kk].extend(vals)
                    for t in range(0, len(idx) - 2, 3):
                        tri = (idx[t], idx[t + 1], idx[t + 2]) if side > 0 else (idx[t], idx[t + 2], idx[t + 1])
                        I_out.extend(vb + q for q in tri)
                # smooth normals from the bent mesh
                N = [[0.0, 0.0, 0.0] for _ in P_out]
                for t in range(0, len(I_out), 3):
                    A_, B_, C_ = (P_out[I_out[t + q]] for q in range(3))
                    e1 = [B_[i] - A_[i] for i in range(3)]; e2 = [C_[i] - A_[i] for i in range(3)]
                    fn = [e1[1] * e2[2] - e1[2] * e2[1], e1[2] * e2[0] - e1[0] * e2[2], e1[0] * e2[1] - e1[1] * e2[0]]
                    for q in range(3):
                        for i in range(3): N[I_out[t + q]][i] += fn[i]
                N = [[c / (math.sqrt(sum(cc * cc for cc in nn)) or 1) for c in nn] for nn in N]

                def add_acc(data, ctype, typ, fmt, minmax=False, target=None):
                    while len(blob) % 4: blob.append(0)
                    off = len(blob)
                    for e in data: blob.extend(struct.pack("<" + fmt, *e))
                    bv = {"buffer": 0, "byteOffset": off, "byteLength": len(blob) - off}
                    if target: bv["target"] = target
                    out["bufferViews"].append(bv)
                    acc = {"bufferView": len(out["bufferViews"]) - 1, "componentType": ctype, "count": len(data), "type": typ}
                    if minmax:
                        acc["min"] = [min(e[i] for e in data) for i in range(3)]
                        acc["max"] = [max(e[i] for e in data) for i in range(3)]
                    out["accessors"].append(acc)
                    return len(out["accessors"]) - 1
                attrs = {"POSITION": add_acc(P_out, 5126, "VEC3", "3f", True, 34962),
                         "NORMAL": add_acc(N, 5126, "VEC3", "3f", target=34962)}
                for kk, (vals, ac) in others.items():
                    fmt, sz = COMP[ac["componentType"]]; nc = NCOMP[ac["type"]]
                    ai = add_acc(O_out[kk], ac["componentType"], ac["type"], "%d%s" % (nc, fmt), target=34962)
                    if ac.get("normalized"): out["accessors"][ai]["normalized"] = True
                    attrs[kk] = ai
                np_ = {"attributes": attrs, "indices": add_acc([(i,) for i in I_out], 5125, "SCALAR", "I", target=34963)}
                if "material" in pr: np_["material"] = pr["material"] + base["materials"]
                prims.append(np_)
        out["meshes"].append({"name": "%s%s" % (model, "" if side > 0 else "_R"), "primitives": prims})
        road_node["children"].append(len(out["nodes"]))
        out["nodes"].append({"name": model + ("" if side > 0 else "_R"), "mesh": len(out["meshes"]) - 1})
        road_pieces += len(segl)
    # Edge fence: the game strings 10-unit FNC_RACE01 rails beside the road
    # wherever the section's edge is a sidewalk or runoff (not Empty, not a
    # bridge): the track file never names the fence, but a race memory dump holds
    # ~200 instances against 9 the track places. They stand on the outer edge
    # of the shoulder (outer splines 4 / 3): in a Garden Grip race frame the rail
    # runs right beside the road, between it and a cut-out 19 units from the
    # centreline. Heights come from the terrain when it is built.
    fence_model = next(((pk, mo) for (pk, mo) in models.values() if mo.upper() == a.edge_fence.upper()), None)
    n_fence = 0
    if fence_model and sections and part_models:
        fp = find_glb(*fence_model)
        if fp:
            key = fence_model
            if key not in loaded:
                loaded[key] = add_model(key, fp)
            fj, fbase = loaded[key]
            froots = fj["scenes"][fj.get("scene", 0)]["nodes"] if fj.get("scenes") else []
            def off_pt(sp, u):
                c_, e_ = ev(0, u), ev(sp, u)
                dx_, dy_ = e_[0] - c_[0], e_[1] - c_[1]; dl_ = math.hypot(dx_, dy_) or 1.0
                return [e_[0] + dx_ / dl_ * a.edge_fence_offset, e_[1] + dy_ / dl_ * a.edge_fence_offset, e_[2]]
            for sp, kind in ((4, "edge0"), (3, "edge1")):
                pts_ = [(off_pt(sp, k / 32.0), k / 32.0) for k in range((n - 1) * 32 + 1)]
                acc_ = [0.0]
                for k in range(1, len(pts_)):
                    acc_.append(acc_[-1] + math.dist(pts_[k - 1][0], pts_[k][0]))
                runs = max(1, int(acc_[-1] // 10.0))
                step = acc_[-1] / runs
                j_ = 0
                marks = []
                for r in range(runs + 1):
                    d = r * step
                    while j_ + 1 < len(acc_) - 1 and acc_[j_ + 1] < d:
                        j_ += 1
                    f = (d - acc_[j_]) / max(acc_[j_ + 1] - acc_[j_], 1e-9)
                    A_, B_ = pts_[j_][0], pts_[j_ + 1][0]
                    marks.append(([A_[i] + (B_[i] - A_[i]) * f for i in range(3)],
                                  pts_[j_][1] + (pts_[j_ + 1][1] - pts_[j_][1]) * f))
                for r in range(runs):
                    (P0, u0), (P1, u1) = marks[r], marks[r + 1]
                    seg = min(int((u0 + u1) / 2), n - 2)
                    pn = part_models.get(sections[seg].get(kind), ("",))[0] or ""
                    if not pn or "Empty" in pn or "Bridge" in pn:
                        continue
                    dx = [P1[i] - P0[i] for i in range(3)]
                    ln = math.sqrt(sum(c * c for c in dx)) or 1.0
                    xd = [c / ln for c in dx]
                    yd = [-xd[1], xd[0], 0.0]; yl = math.hypot(yd[0], yd[1]) or 1.0; yd = [c / yl for c in yd]
                    zd = [xd[1] * yd[2] - xd[2] * yd[1], xd[2] * yd[0] - xd[0] * yd[2], xd[0] * yd[1] - xd[1] * yd[0]]
                    sx = ln / 10.0
                    m = [xd[0] * sx, xd[1] * sx, xd[2] * sx, 0, yd[0], yd[1], yd[2], 0, zd[0], zd[1], zd[2], 0,
                         P0[0], P0[1], P0[2], 1]
                    kids = [copy_tree(fj, fbase, rr) for rr in froots]
                    road_node["children"].append(len(out["nodes"]))
                    fence_nodes.append((len(out["nodes"]), P0, P1))
                    out["nodes"].append({"name": fence_model[1], "matrix": [round(v, 6) for v in m], "children": kids})
                    n_fence += 1
    if n_fence:
        print("edge fence: %d x %s" % (n_fence, fence_model[1]))
    if road_node["children"]:
        out["scenes"][0]["nodes"].append(len(out["nodes"]))
        out["nodes"].append(road_node)
    print("road: %s loop %.0f units, %d pieces" % ("closed" if closed else "open", total, road_pieces))

# --- terrain -----------------------------------------------------------------
# The track's terrain is Track Studio sculpt brushes (chunk 0x642A8D6F: brush type
# ID, position, size, half-float stroke points; type names in LOC/EN/TRK_EDIT.BIN:
# "Peak", "Circle Sculpt", ... and "Terrain Material N" fills) that the game bakes
# at load into a 512x512 A8R8G8B8 render target (0x0C41DD00): alpha = height,
# 189-190 at ground level, 2 world units per step; RGB = its normal map; pixel
# (x, y) covers world (2x - 512, 2y - 512). The brush kernels are not decoded, so
# the baked map is an input (taken from a capture of the running game). The
# terrain shader picks one of 8 tiles of a 4096x512 DXT1 atlas per texel.
def edit_names():
    p = os.path.join(a.data, "LOC", "EN", "TRK_EDIT.BIN")
    if not os.path.isfile(p):
        return {}
    b = open(p, "rb").read()
    nb = struct.unpack_from(">I", b, 16 + 0x48)[0]
    hs = struct.unpack_from(">%dI" % (nb // 4), b, 16 + 0x50)
    names = b[16 + 0x50 + nb:].split(b"\0")
    return {h: names[i].decode("utf-8", "replace") for i, h in enumerate(hs) if i < len(names)}


def dxt1_tile(d, W, tile, ts=512):
    def c565(v): return ((v >> 11 & 31) * 255 // 31, (v >> 5 & 63) * 255 // 63, (v & 31) * 255 // 31)
    img = bytearray(ts * ts * 3); bw = W // 4
    for by in range(ts // 4):
        for bx in range(ts // 4):
            o = (by * bw + tile * ts // 4 + bx) * 8
            c0, c1, bits = struct.unpack_from("<HHI", d, o)
            p0, p1 = c565(c0), c565(c1)
            pal = [p0, p1, tuple((2 * x + y) // 3 for x, y in zip(p0, p1)), tuple((x + 2 * y) // 3 for x, y in zip(p0, p1))] \
                if c0 > c1 else [p0, p1, tuple((x + y) // 2 for x, y in zip(p0, p1)), (0, 0, 0)]
            for py in range(4):
                for px in range(4):
                    i = ((by * 4 + py) * ts + bx * 4 + px) * 3
                    img[i:i + 3] = bytes(pal[(bits >> (2 * (py * 4 + px))) & 3])
    return img


def png(rgb, w, h):
    import zlib
    raw = b"".join(b"\0" + bytes(rgb[y * w * 3:(y + 1) * w * 3]) for y in range(h))
    def ck(t, dd): return struct.pack(">I", len(dd)) + t + dd + struct.pack(">I", zlib.crc32(t + dd) & 0xFFFFFFFF)
    return b"\x89PNG\r\n\x1a\n" + ck(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + ck(b"IDAT", zlib.compress(raw, 9)) + ck(b"IEND", b"")


tdir = os.path.join(a.out, "TRACK_" + name, "terrain_src")
hpath = a.terrain_height or os.path.join(tdir, "height_argb512.bin")
apath = a.terrain_atlas or os.path.join(tdir, "atlas_dxt1_4096x512.bin")
if a.capture:
    # A terrain draw binds the 512x512 terrain map (one of our render targets) and
    # the 4096x512 DXT1 atlas; copy both into terrain_src for later runs.
    import glob, re, shutil
    man = open(os.path.join(a.capture, "manifest.txt")).read().split(chr(10) + "op")
    got = None
    for op in man:
        units = re.findall(r"t\d+ off=0x([0-9A-F]{8}) fmt=0x([0-9A-F]{2}) \(\w+\) (\d+)x(\d+)", op)
        hm_ = [u for u in units if u[1] == "A5" and u[2:] == ("512", "512")]
        at_ = [u for u in units if u[1] == "86" and u[2:] == ("4096", "512")]
        if hm_ and at_:
            got = (hm_[0][0], at_[0][0]); break
    if not got:   # the pod and other scenes without terrain
        print("terrain: the capture has no terrain draw; exporting without terrain")
    else:
        rt = os.path.join(a.capture, "rt_0%s.argb" % got[0][1:])
        tx = glob.glob(os.path.join(a.capture, "tex_%s_4096x512_*.raw" % got[1]))
        if not os.path.isfile(rt) or not tx:
            sys.exit("capture lacks %s or the atlas tex_%s_4096x512_*.raw (capture with RSX_CAP_ARGB=1 RSX_CAP_TEX=2)" % (rt, got[1]))
        os.makedirs(tdir, exist_ok=True)
        shutil.copyfile(rt, hpath); shutil.copyfile(tx[0], apath)
        print("terrain inputs from capture: %s, %s" % (os.path.basename(rt), os.path.basename(tx[0])))
if os.path.isfile(hpath):
    hm = open(hpath, "rb").read()
    TW = 512
    alpha = [hm[i * 4] for i in range(TW * TW)]
    base = sorted(alpha)[len(alpha) // 2]                      # most of the map is ground level
    # 5x5 box blur: the map is 8-bit, 2 units per step, so slopes come out terraced
    def blur(src):
        tmp = [0.0] * (TW * TW); dst = [0.0] * (TW * TW)
        for y in range(TW):
            row = src[y * TW:(y + 1) * TW]
            for x in range(TW):
                l, r = max(0, x - 2), min(TW, x + 3); tmp[y * TW + x] = sum(row[l:r]) / (r - l)
        for x in range(TW):
            for y in range(TW):
                t, bt = max(0, y - 2), min(TW, y + 3)
                dst[y * TW + x] = sum(tmp[k * TW + x] for k in range(t, bt)) / (bt - t)
        return dst
    hz = blur(alpha)
    # Height scale and offset: the baked map is 8-bit and its scale and zero differ
    # per track, so fit them to the road, which lies on the ground: z = k * alpha + c
    # over the spline points (outliers -- bridges, jumps -- dropped). Garden Grip
    # fits 0.52 units per step; where the road is too flat to tell (Tutorial Loop,
    # alpha 187..190 along it) the slope is 0.5 and only the offset is fitted.
    # (It was a fixed 2 units per step: Garden Grip's raised infield came out 34
    # units high and buried the road.)
    k_h, c_h = 0.5, -0.6 - 0.5 * base
    cal = []
    for (x_, y_, z_) in road_cal:
        fx = (x_ + 512.0) / 2.0 - 0.5; fy = (y_ + 512.0) / 2.0 - 0.5
        if 0 <= fx < TW - 1 and 0 <= fy < TW - 1:
            cal.append((hz[int(round(fy)) * TW + int(round(fx))], z_))
    if len(cal) >= 8:
        keep = list(range(len(cal)))
        for _ in range(6):
            av = [cal[i][0] for i in keep]; zv = [cal[i][1] for i in keep]
            if max(av) - min(av) >= 6.0:
                ma, mz = sum(av) / len(av), sum(zv) / len(zv)
                var = sum((a_ - ma) ** 2 for a_ in av)
                k_h = sum((a_ - ma) * (z_ - mz) for a_, z_ in zip(av, zv)) / var if var else 0.5
                k_h = min(max(k_h, 0.25), 1.0)
            else:
                k_h = 0.5
            res = sorted(z_ - k_h * a_ for a_, z_ in (cal[i] for i in keep))
            c_h = res[len(res) // 2]
            keep = [i for i in range(len(cal)) if abs(cal[i][1] - (k_h * cal[i][0] + c_h)) < 2.5] or keep
        print("terrain: height %.3f units per step, %.1f at ground level (fitted to %d of %d road points)"
              % (k_h, k_h * base + c_h, len(keep), len(cal)))

    def height(wx, wy):
        fx = min(max((wx + 512.0) / 2.0 - 0.5, 0), TW - 1.001); fy = min(max((wy + 512.0) / 2.0 - 0.5, 0), TW - 1.001)
        x0, y0 = int(fx), int(fy); u, v = fx - x0, fy - y0
        h00, h10 = hz[y0 * TW + x0], hz[y0 * TW + x0 + 1]; h01, h11 = hz[(y0 + 1) * TW + x0], hz[(y0 + 1) * TW + x0 + 1]
        hv = (h00 * (1 - u) + h10 * u) * (1 - v) + (h01 * (1 - u) + h11 * u) * v
        return k_h * hv + c_h - 0.3                           # a little under the road
    for ni, P0, P1 in (fence_nodes if a.edge_fence_offset > 0 else []):   # off the shoulder: stand it on the ground
        z0, z1 = height(P0[0], P0[1]), height(P1[0], P1[1])
        m = out["nodes"][ni]["matrix"]
        d3 = [P1[0] - P0[0], P1[1] - P0[1], z1 - z0]; l3 = math.sqrt(sum(c * c for c in d3)) or 1.0
        m[0:3] = [round(c / 10.0, 6) for c in d3]   # X spans the piece (10 units long)
        m[14] = round(z0, 6)
    STEP, R = 4.0, 512.0
    nn = int(2 * R / STEP) + 1
    P_t, N_t, UV_t, I_t = [], [], [], []
    for j in range(nn):
        for i in range(nn):
            x, y = -R + i * STEP, -R + j * STEP
            z = height(x, y)
            dzx = (height(x + 1, y) - height(x - 1, y)) / 2; dzy = (height(x, y + 1) - height(x, y - 1)) / 2
            ln = math.sqrt(dzx * dzx + dzy * dzy + 1)
            P_t.append((x, y, z)); N_t.append((-dzx / ln, -dzy / ln, 1 / ln))
            UV_t.append((x / a.terrain_repeat, y / a.terrain_repeat))
    for j in range(nn - 1):
        for i in range(nn - 1):
            q = j * nn + i
            I_t.extend((q, q + 1, q + nn + 1, q, q + nn + 1, q + nn))

    def add_raw(data, fmt, ctype, typ, target=None, minmax=False):
        while len(blob) % 4: blob.append(0)
        off = len(blob)
        for e in data: blob.extend(struct.pack("<" + fmt, *e))
        bv = {"buffer": 0, "byteOffset": off, "byteLength": len(blob) - off}
        if target: bv["target"] = target
        out["bufferViews"].append(bv)
        acc = {"bufferView": len(out["bufferViews"]) - 1, "componentType": ctype, "count": len(data), "type": typ}
        if minmax:
            k = len(data[0]); acc["min"] = [min(e[i] for e in data) for i in range(k)]; acc["max"] = [max(e[i] for e in data) for i in range(k)]
        out["accessors"].append(acc)
        return len(out["accessors"]) - 1
    # Ground materials. "Terrain Material N" records (chunk 0x642A8D6F, editor
    # names in LOC/EN/TRK_EDIT.BIN) own world-space polygons: chunk 0xBFF687E0
    # with type 0x7372F1A1 at +0x48, owner (the material record's ID, which the
    # record keeps at +0x74) at +0x44, point count at +0x8C and x,y float pairs
    # from +0x9C. Each polygon is filled with its material, later records over
    # earlier ones; unpainted ground is material 0. Material N is tile N mod 8
    # of the 4096x512 atlas (the game's index maps hold N; its terrain shader
    # picks tile v mod 8). The mesh is split into one primitive per material.
    nm = edit_names()
    mat_of = {}
    for t, x in cl:
        if t == 0x642A8D6F and len(x) > 0x78:
            label = nm.get(struct.unpack_from(">I", x, 0x44)[0], "")
            if label.startswith("Terrain Material "):
                mat_of[struct.unpack_from(">I", x, 0x74)[0]] = int(label.split()[-1])
    polys = []
    for t, x in cl:
        if t == 0xBFF687E0 and len(x) > 0xA0 and struct.unpack_from(">I", x, 0x48)[0] == 0x7372F1A1:
            owner = struct.unpack_from(">I", x, 0x44)[0]
            npts = struct.unpack_from(">I", x, 0x8C)[0]
            if owner in mat_of and 3 <= npts and 0x9C + 8 * npts <= len(x):
                polys.append((mat_of[owner], [struct.unpack_from(">2f", x, 0x9C + 8 * i) for i in range(npts)]))
    MG = 1024                                    # 1 world unit per cell over -512..512
    matmap = bytearray(MG * MG)
    if a.terrain_tile >= 0:
        matmap = bytearray([a.terrain_tile]) * (MG * MG)
    else:
        for mid, pts in polys:                   # even-odd scanline fill per polygon
            for row in range(MG):
                yc = row - 512 + 0.5
                xs = []
                for k in range(len(pts)):
                    (x0, y0), (x1, y1) = pts[k], pts[(k + 1) % len(pts)]
                    if (y0 <= yc) != (y1 <= yc):
                        xs.append(x0 + (yc - y0) * (x1 - x0) / (y1 - y0))
                xs.sort()
                for k in range(0, len(xs) - 1, 2):
                    c0 = max(0, int(math.ceil(xs[k] + 512 - 0.5))); c1 = min(MG - 1, int(math.floor(xs[k + 1] + 512 - 0.5)))
                    if c1 >= c0:
                        matmap[row * MG + c0:row * MG + c1 + 1] = bytes([mid]) * (c1 - c0 + 1)
    if a.matmap_png:
        pal = [(110, 80, 50), (90, 160, 70), (150, 100, 60), (200, 200, 200), (60, 90, 170), (60, 40, 30), (40, 120, 40), (210, 170, 110)]
        rgb = bytearray()
        for r in range(MG - 1, -1, -1):          # north up
            for c in range(MG): rgb += bytes(pal[matmap[r * MG + c] % 8])
        open(a.matmap_png, "wb").write(png(rgb, MG, MG)); print("material map ->", a.matmap_png); sys.exit(0)
    def mat_at(x, y):
        c = min(MG - 1, max(0, int(x + 512))); r = min(MG - 1, max(0, int(y + 512)))
        return matmap[r * MG + c]
    groups = {}
    for k in range(0, len(I_t), 3):
        cx = sum(P_t[I_t[k + q]][0] for q in range(3)) / 3; cy = sum(P_t[I_t[k + q]][1] for q in range(3)) / 3
        groups.setdefault(mat_at(cx, cy), []).extend(I_t[k:k + 3])
    atlas = open(apath, "rb").read() if os.path.isfile(apath) else None
    pos_acc = add_raw(P_t, "3f", 5126, "VEC3", 34962, True)
    nrm_acc = add_raw(N_t, "3f", 5126, "VEC3", 34962)
    uv_acc = add_raw(UV_t, "2f", 5126, "VEC2", 34962)
    prims = []
    for mid in sorted(groups):
        tile = mid % 8
        mat = {"name": "TERRAIN_MATERIAL%d" % mid, "pbrMetallicRoughness": {"metallicFactor": 0.0, "roughnessFactor": 1.0}}
        if atlas:
            tex = png(dxt1_tile(atlas, 4096, tile), 512, 512)
            while len(blob) % 4: blob.append(0)
            off = len(blob); blob.extend(tex)
            out["bufferViews"].append({"buffer": 0, "byteOffset": off, "byteLength": len(tex)})
            out["images"].append({"name": "TERRAIN_TILE%d" % tile, "mimeType": "image/png", "bufferView": len(out["bufferViews"]) - 1})
            out["samplers"].append({"magFilter": 9729, "minFilter": 9987, "wrapS": 10497, "wrapT": 10497})
            out["textures"].append({"source": len(out["images"]) - 1, "sampler": len(out["samplers"]) - 1})
            mat["pbrMetallicRoughness"]["baseColorTexture"] = {"index": len(out["textures"]) - 1}
        out["materials"].append(mat)
        prims.append({"attributes": {"POSITION": pos_acc, "NORMAL": nrm_acc, "TEXCOORD_0": uv_acc},
                      "indices": add_raw([(i,) for i in groups[mid]], "I", 5125, "SCALAR", 34963),
                      "material": len(out["materials"]) - 1})
    tile = ",".join(str(m) for m in sorted(groups))
    print("terrain materials: %d painted polygons; ground uses %s" % (len(polys), ", ".join(
        "%d (%d%%)" % (m, 100 * len(groups[m]) // max(1, len(I_t))) for m in sorted(groups))))
    out["meshes"].append({"name": "TERRAIN", "primitives": prims})
    out["scenes"][0]["nodes"].append(len(out["nodes"]))
    out["nodes"].append({"name": "TERRAIN", "mesh": len(out["meshes"]) - 1})
    print("terrain: %dx%d grid, %d-unit step, materials %s, heights %.0f..%.0f" % (nn, nn, STEP, tile, min(p[2] for p in P_t), max(p[2] for p in P_t)))
    # Water: the game draws one flat water sheet over the whole map (fragment
    # program 4A4154D3) just under ground level; it shows where the terrain dips
    # (Tutorial Loop's pond). Here: a translucent plane at --water-level.
    # The game presses the road into the terrain, and that groove can dip a few
    # units below the water line right beside the shoulders (a thin band of
    # water along the road). Keep the sheet under the lowest ground within 30
    # units of the road; the pond, much deeper, still fills.
    # The track's world settings (chunk 0xA88103BF: lighting, fog, terrain bounds)
    # hold the water level at +0xB0: Tutorial Loop -2.92, Airships -15, Speedy Boat -23.5.
    if a.water_level is None:
        ws = [x_ for t_, x_ in cl if t_ == 0xA88103BF and len(x_) >= 0xB4]
        a.water_level = struct.unpack_from(">f", ws[0], 0xB0)[0] if ws else -2.0
        print("water: track level %.2f" % a.water_level)
    wl = a.water_level
    if road_samples and a.water_below_road:
        near = [height(x + dx, y + dy) for (x, y) in road_samples for dx in (-30, -20, 0, 20, 30) for dy in (-30, -20, 0, 20, 30)]
        wl = min(wl, min(near) - 0.5)
        if wl != a.water_level: print("water: lowered to %.1f below the road groove" % wl)
    a.water_level = wl
    if min(p[2] for p in P_t) < a.water_level - 1.0 and not a.no_water:
        wv = [(-R, -R, a.water_level), (R, -R, a.water_level), (R, R, a.water_level), (-R, R, a.water_level)]
        out["materials"].append({"name": "WATER", "alphaMode": "BLEND", "doubleSided": True,
                                 "pbrMetallicRoughness": {"baseColorFactor": [0.18, 0.38, 0.48, 0.72],
                                                          "metallicFactor": 0.0, "roughnessFactor": 0.1}})
        wp = {"attributes": {"POSITION": add_raw(wv, "3f", 5126, "VEC3", 34962, True),
                             "NORMAL": add_raw([(0.0, 0.0, 1.0)] * 4, "3f", 5126, "VEC3", 34962)},
              "indices": add_raw([(0,), (1,), (2,), (0,), (2,), (3,)], "I", 5125, "SCALAR", 34963),
              "material": len(out["materials"]) - 1}
        out["meshes"].append({"name": "WATER", "primitives": [wp]})
        out["scenes"][0]["nodes"].append(len(out["nodes"]))
        out["nodes"].append({"name": "WATER", "mesh": len(out["meshes"]) - 1})
        print("water: plane at z=%.1f" % a.water_level)
else:
    print("terrain: no baked map at", hpath)

# glTF is Y-up; the game is Z-up. One root rotated -90 degrees about X makes the
# file open upright anywhere (Blender, Unity); glb_to_unity.py sees it and adds none.
out["nodes"].append({"name": "LBPK_ZupToYup", "rotation": [-0.7071067811865476, 0.0, 0.0, 0.7071067811865476],
                     "children": list(out["scenes"][0]["nodes"])})
out["scenes"][0]["nodes"] = [len(out["nodes"]) - 1]

out["buffers"][0]["byteLength"] = len(blob)
if used_ext:
    out["extensionsUsed"] = sorted(used_ext)
for k in ("meshes", "materials", "textures", "images", "samplers"):
    if not out[k]:
        del out[k]
js = json.dumps(out, separators=(",", ":")).encode()
js += b" " * (-len(js) % 4)
while len(blob) % 4:
    blob.append(0)
od = os.path.join(a.out, "TRACK_" + name)
os.makedirs(od, exist_ok=True)
op = os.path.join(od, name + ".GLB")
with open(op, "wb") as f:
    f.write(struct.pack("<III", 0x46546C67, 2, 12 + 8 + len(js) + 8 + len(blob)))
    f.write(struct.pack("<II", len(js), 0x4E4F534A)); f.write(js)
    f.write(struct.pack("<II", len(blob), 0x004E4942)); f.write(blob)
if n_custom:
    print("custom shapes: %d placed (%d distinct)" % (n_custom, sum(1 for v in custom_mesh.values() if v is not None)))
print("%s: %d placed models (%d distinct), %d gadgets skipped, %d unresolved IDs, %d models without an export"
      % (op, len(out["nodes"][-1]["children"]), len(loaded), skipped, unresolved, len(missing)))
for k in sorted(missing):
    print("   no glb:", "/".join(k))
