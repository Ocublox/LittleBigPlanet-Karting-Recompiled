"""Copy exported LBPK models into a Unity project as .gltf + shared textures.

    py glb_to_unity.py <unity project> <pack folder> [<pack folder> ...] [--lods] [--src <build>/export/models]

export_models.py writes one self-contained .glb per model, and the same
texture is embedded again in every model that uses it (the road pack is 228 MB
of images holding 59 MB of distinct ones). This splits each glb into
<model>.gltf + <model>.bin and moves its images into one shared folder,
Assets/LBPK/Textures/<sha1>.png, named by content hash, so each texture is
written and imported once however many models reference it.

Output: Assets/LBPK/Models/<PACK>/<MODEL>.gltf (+ .bin), Assets/LBPK/Textures.
Unity imports .gltf with the glTFast package (com.unity.cloud.gltfast). LOD
copies (*_LOD1..) are skipped unless --lods is given. Existing files are
overwritten; nothing else in the project is touched.
"""
import argparse
import hashlib
import json
import os
import re
import struct
import sys
import lbpk_paths   # LBPK_BUILD_DIR / RPCS3_DIR (see lbpk_paths.py)

ap = argparse.ArgumentParser()
ap.add_argument("project")
ap.add_argument("packs", nargs="+")
ap.add_argument("--src", default=lbpk_paths.build("export", "models"))
ap.add_argument("--lods", action="store_true")
a = ap.parse_args()

root = os.path.join(a.project, "Assets", "LBPK")
tex_dir = os.path.join(root, "Textures")
os.makedirs(tex_dir, exist_ok=True)
known = {f[:-4] for f in os.listdir(tex_dir) if f.endswith(".png")}
MIME_EXT = {"image/png": ".png", "image/jpeg": ".jpg"}


def add_position_bounds(j, blob):
    """glTF requires min/max on POSITION accessors; ufg doesn't write them, and
    glTFast refuses such meshes (MeshBoundsMissing). Compute them."""
    pos = set()
    for m in j.get("meshes", []):
        for p in m.get("primitives", []):
            if "POSITION" in p.get("attributes", {}):
                pos.add(p["attributes"]["POSITION"])
            for t in p.get("targets", []):
                if "POSITION" in t:
                    pos.add(t["POSITION"])
    for i in pos:
        acc = j["accessors"][i]
        if "min" in acc and "max" in acc:
            continue
        if acc.get("componentType") != 5126 or acc.get("type") != "VEC3" or "bufferView" not in acc:
            continue
        bv = j["bufferViews"][acc["bufferView"]]
        base = bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
        stride = bv.get("byteStride", 12)
        lo = [float("inf")] * 3; hi = [float("-inf")] * 3
        for k in range(acc["count"]):
            v = struct.unpack_from("<3f", blob, base + k * stride)
            for c in range(3):
                if v[c] < lo[c]: lo[c] = v[c]
                if v[c] > hi[c]: hi[c] = v[c]
        if acc["count"]:
            acc["min"], acc["max"] = lo, hi


def split_glb(path, out_dir):
    d = open(path, "rb").read()
    jl = struct.unpack_from("<I", d, 12)[0]
    j = json.loads(d[20:20 + jl])
    off = 20 + jl
    bl, _bt = struct.unpack_from("<II", d, off)
    blob = d[off + 8: off + 8 + bl]
    views = j.get("bufferViews", [])
    image_views = set()
    for im in j.get("images", []):
        bv = views[im["bufferView"]]
        o = bv.get("byteOffset", 0)
        data = blob[o:o + bv["byteLength"]]
        h = hashlib.sha1(data).hexdigest()[:16]
        ext = MIME_EXT.get(im.get("mimeType", "image/png"), ".png")
        if h not in known:
            open(os.path.join(tex_dir, h + ext), "wb").write(data)
            known.add(h)
        image_views.add(im["bufferView"])
        rel = os.path.relpath(os.path.join(tex_dir, h + ext), out_dir).replace("\\", "/")
        im.pop("bufferView", None); im.pop("mimeType", None)
        im["uri"] = rel
    # Rebuild the binary buffer without the image views, renumbering the rest.
    new_blob = bytearray(); remap = {}
    for i, bv in enumerate(views):
        if i in image_views:
            continue
        o = bv.get("byteOffset", 0)
        while len(new_blob) % 4:
            new_blob.append(0)
        nb = dict(bv); nb["byteOffset"] = len(new_blob)
        new_blob += blob[o:o + bv["byteLength"]]
        remap[i] = len(remap)
        views[i] = nb
    j["bufferViews"] = [views[i] for i in sorted(remap, key=remap.get)]
    for acc in j.get("accessors", []):
        if "bufferView" in acc:
            acc["bufferView"] = remap[acc["bufferView"]]
    add_position_bounds(j, new_blob)
    # LBP Karting is Z-up and ufg writes its coordinates as they are; glTF
    # (and Unity, after glTFast's conversion) is Y-up. Parent the scene under
    # one node rotated -90 degrees about X: (x, y, z) -> (x, z, -y).
    for sc in j.get("scenes", []):
        roots = sc.get("nodes", [])
        if len(roots) == 1 and j["nodes"][roots[0]].get("name") == "LBPK_ZupToYup":
            continue   # already Y-up (trk_to_gltf.py writes its root itself)
        root_node = {"name": "LBPK_ZupToYup", "rotation": [-0.7071067811865476, 0.0, 0.0, 0.7071067811865476],
                     "children": list(sc.get("nodes", []))}
        j.setdefault("nodes", []).append(root_node)
        sc["nodes"] = [len(j["nodes"]) - 1]
    name = os.path.splitext(os.path.basename(path))[0]
    # Material manifest for the Unity editor tool (Standard materials, normal
    # maps): per glTF material, its colour and normal texture as asset paths.
    images = j.get("images", []); textures = j.get("textures", [])

    def tex_asset(ref):
        if not ref or ref.get("index", -1) < 0 or ref["index"] >= len(textures):
            return ""
        src = textures[ref["index"]].get("source", -1)
        if src < 0 or src >= len(images):
            return ""
        p = os.path.normpath(os.path.join(out_dir, images[src]["uri"]))
        return "Assets/" + os.path.relpath(p, os.path.join(a.project, "Assets")).replace("\\", "/")
    rel_model = "Assets/" + os.path.relpath(os.path.join(out_dir, name + ".gltf"),
                                            os.path.join(a.project, "Assets")).replace("\\", "/")
    manifest[rel_model] = [{
        "name": m.get("name", "material%d" % i),
        "baseColor": tex_asset(m.get("pbrMetallicRoughness", {}).get("baseColorTexture")),
        "normal": tex_asset(m.get("normalTexture")),
        "alphaMode": m.get("alphaMode", "OPAQUE"),
        "color": m.get("pbrMetallicRoughness", {}).get("baseColorFactor", [1, 1, 1, 1]),
    } for i, m in enumerate(j.get("materials", []))]
    j["buffers"] = [{"byteLength": len(new_blob), "uri": name + ".bin"}]
    open(os.path.join(out_dir, name + ".bin"), "wb").write(new_blob)
    with open(os.path.join(out_dir, name + ".gltf"), "w", encoding="utf-8") as f:
        json.dump(j, f, separators=(",", ":"))


MANIFEST = os.path.join(root, "lbpk_materials.json")
manifest = {}
if os.path.exists(MANIFEST):   # keep earlier runs' entries (packs added later)
    for e in json.load(open(MANIFEST, encoding="utf-8")).get("models", []):
        manifest[e["path"]] = e["materials"]

total = 0
for pack in a.packs:
    src = os.path.join(a.src, pack)
    if not os.path.isdir(src):
        print("no such pack:", src); continue
    out = os.path.join(root, "Models", pack)
    os.makedirs(out, exist_ok=True)
    n = 0
    for f in sorted(os.listdir(src)):
        if not f.upper().endswith(".GLB"):
            continue
        if not a.lods and re.search(r"_LOD\d", f, re.I):
            continue
        split_glb(os.path.join(src, f), out)
        n += 1
    total += n
    print("%-36s %4d models" % (pack, n))
# Unity's JsonUtility reads arrays of objects, not maps: write a list.
with open(MANIFEST, "w", encoding="utf-8") as f:
    json.dump({"models": [{"path": k, "materials": v} for k, v in sorted(manifest.items())]}, f, indent=0)
# The editor tool that turns the manifest into Standard materials and prefabs.
tool_src = os.path.join(os.path.dirname(os.path.abspath(__file__)), "unity", "LBPKMaterialBuilder.cs")
if os.path.exists(tool_src):
    ed = os.path.join(root, "Editor"); os.makedirs(ed, exist_ok=True)
    open(os.path.join(ed, "LBPKMaterialBuilder.cs"), "w", encoding="utf-8").write(open(tool_src, encoding="utf-8").read())
size = sum(os.path.getsize(os.path.join(tex_dir, f)) for f in os.listdir(tex_dir))
print("%d models; %d shared textures (%d MB) in %s" % (total, len(known), size >> 20, tex_dir))
