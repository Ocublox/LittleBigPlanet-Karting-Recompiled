// LBPKRecomp: builds Standard-shader materials and prefabs for the exported
// LittleBigPlanet Karting models (port/glb_to_unity.py copies this file into
// Assets/LBPK/Editor). Menu: LBPK > Build Standard Materials and Prefabs.
//
// glTFast imports each .gltf with its own glTF/PbrMetallicRoughness materials.
// This reads Assets/LBPK/lbpk_materials.json (written by glb_to_unity.py) and:
//   1. normal maps: the game stores many of them swizzled (DXT5nm style: X in
//      alpha, Y in green, red and blue 255). Those are rewritten as plain RGB
//      tangent-space normals (Z rebuilt), then every normal texture is set to
//      Texture Type = Normal map.
//   2. colour textures with real transparency get Alpha Is Transparency, and
//      their materials use Standard's Cutout mode (foliage, fences, decals).
//   3. one shared Standard material per (colour, normal, mode) combination,
//      in Assets/LBPK/Materials.
//   4. a prefab per model, Assets/LBPK/Prefabs/<PACK>/<MODEL>.prefab, using
//      the meshes glTFast imported and the Standard materials.
// Safe to run again: converted normal maps are tagged in the importer's
// userData and never converted twice; materials and prefabs are overwritten.
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEngine;
using UnityEngine.Rendering;

public static class LBPKMaterialBuilder
{
    [Serializable] class MatEntry { public string name, baseColor, normal, alphaMode; public float[] color; }
    [Serializable] class ModelEntry { public string path; public MatEntry[] materials; }
    [Serializable] class Manifest { public ModelEntry[] models; }

    const string Root = "Assets/LBPK";
    const string NormalTag = "lbpk-normal-v1";

    [MenuItem("LBPK/Build Standard Materials and Prefabs")]
    public static void BuildAll()
    {
        var manifestPath = Path.Combine(Root, "lbpk_materials.json");
        if (!File.Exists(manifestPath)) { Debug.LogError("[LBPK] no " + manifestPath + " (run port/glb_to_unity.py)"); return; }
        var man = JsonUtility.FromJson<Manifest>(File.ReadAllText(manifestPath));
        var models = man.models ?? new ModelEntry[0];
        try
        {
            var normals = new HashSet<string>(models.SelectMany(m => m.materials).Select(x => x.normal).Where(p => !string.IsNullOrEmpty(p)));
            var colours = new HashSet<string>(models.SelectMany(m => m.materials).Select(x => x.baseColor).Where(p => !string.IsNullOrEmpty(p)));
            int swizzled = PrepareNormals(normals);
            var cutout = PrepareColours(colours);
            var mats = new Dictionary<string, Material>();
            int prefabs = 0;
            Directory.CreateDirectory(Path.Combine(Root, "Materials"));
            for (int i = 0; i < models.Length; i++)
            {
                var m = models[i];
                if (i % 25 == 0 && EditorUtility.DisplayCancelableProgressBar("LBPK", "Prefabs: " + m.path, (float)i / models.Length)) break;
                if (BuildPrefab(m, mats, cutout)) prefabs++;
            }
            AssetDatabase.SaveAssets();
            Debug.Log($"[LBPK] {normals.Count} normal maps ({swizzled} unswizzled), {cutout.Count(kv => kv.Value)} cutout colour textures, " +
                      $"{mats.Count} Standard materials, {prefabs} prefabs");
        }
        finally { EditorUtility.ClearProgressBar(); }
    }

    // ---- normal maps --------------------------------------------------------
    static int PrepareNormals(IEnumerable<string> paths)
    {
        int converted = 0, i = 0; var list = paths.ToList();
        AssetDatabase.StartAssetEditing();
        try
        {
            foreach (var p in list)
            {
                if (i++ % 10 == 0) EditorUtility.DisplayProgressBar("LBPK", "Normal maps: " + p, (float)i / list.Count);
                var imp = AssetImporter.GetAtPath(p) as TextureImporter;
                if (imp == null) continue;
                if (imp.userData != NormalTag)
                {
                    if (Unswizzle(p)) converted++;
                    imp.userData = NormalTag;
                }
                imp.textureType = TextureImporterType.NormalMap;
                imp.sRGBTexture = false;
                imp.SaveAndReimport();
            }
        }
        finally { AssetDatabase.StopAssetEditing(); }
        return converted;
    }

    // DXT5nm-style (R=G-ish constant 255, B 255, X in A) -> RGB normal.
    static bool Unswizzle(string path)
    {
        var tex = new Texture2D(2, 2, TextureFormat.RGBA32, false, true);
        if (!tex.LoadImage(File.ReadAllBytes(path))) return false;
        var px = tex.GetPixels32();
        int step = Math.Max(1, px.Length / 4096), highRB = 0, n = 0;
        byte aMin = 255, aMax = 0;
        for (int k = 0; k < px.Length; k += step)
        {
            n++;
            if (px[k].r >= 250 && px[k].b >= 250) highRB++;
            if (px[k].a < aMin) aMin = px[k].a;
            if (px[k].a > aMax) aMax = px[k].a;
        }
        bool swz = highRB >= n * 0.98 && aMax - aMin > 8;
        if (!swz) { UnityEngine.Object.DestroyImmediate(tex); return false; }
        for (int k = 0; k < px.Length; k++)
        {
            float x = px[k].a / 255f * 2f - 1f, y = px[k].g / 255f * 2f - 1f;
            float z = Mathf.Sqrt(Mathf.Max(0f, 1f - x * x - y * y));
            px[k] = new Color32((byte)Mathf.RoundToInt((x * 0.5f + 0.5f) * 255f), px[k].g,
                                (byte)Mathf.RoundToInt((z * 0.5f + 0.5f) * 255f), 255);
        }
        tex.SetPixels32(px); tex.Apply();
        File.WriteAllBytes(path, tex.EncodeToPNG());
        UnityEngine.Object.DestroyImmediate(tex);
        return true;
    }

    // ---- colour textures ----------------------------------------------------
    static Dictionary<string, bool> PrepareColours(IEnumerable<string> paths)
    {
        var res = new Dictionary<string, bool>(); var list = paths.ToList(); int i = 0;
        AssetDatabase.StartAssetEditing();
        try
        {
            foreach (var p in list)
            {
                if (i++ % 10 == 0) EditorUtility.DisplayProgressBar("LBPK", "Colour textures: " + p, (float)i / list.Count);
                bool cut = false;
                var tex = new Texture2D(2, 2, TextureFormat.RGBA32, false);
                if (File.Exists(p) && tex.LoadImage(File.ReadAllBytes(p)))
                {
                    var px = tex.GetPixels32(); int clear = 0;
                    for (int k = 0; k < px.Length; k++) if (px[k].a < 128) clear++;
                    cut = clear > px.Length / 500;   // more than 0.2% see-through pixels
                }
                UnityEngine.Object.DestroyImmediate(tex);
                res[p] = cut;
                var imp = AssetImporter.GetAtPath(p) as TextureImporter;
                if (imp != null && imp.alphaIsTransparency != cut)
                {
                    imp.alphaIsTransparency = cut;
                    imp.SaveAndReimport();
                }
            }
        }
        finally { AssetDatabase.StopAssetEditing(); }
        return res;
    }

    // ---- materials ------------------------------------------------------------
    static Material GetMaterial(MatEntry e, Dictionary<string, Material> mats, Dictionary<string, bool> cutout)
    {
        // An untextured BLEND material (the track exporter's water) is see-through;
        // textured ones keep the cutout look the game's alpha textures need.
        bool fade = e.alphaMode == "BLEND" && string.IsNullOrEmpty(e.baseColor);
        bool cut = !fade && (e.alphaMode == "MASK" || e.alphaMode == "BLEND" ||
                   (!string.IsNullOrEmpty(e.baseColor) && cutout.TryGetValue(e.baseColor, out var c) && c));
        Color col = (e.color != null && e.color.Length == 4) ? new Color(e.color[0], e.color[1], e.color[2], e.color[3]) : Color.white;
        string key = (e.baseColor ?? "") + "|" + (e.normal ?? "") + "|" + (fade ? "fade" : cut ? "cut" : "opq") +
                     (col != Color.white ? "|" + ColorUtility.ToHtmlStringRGBA(col) : "");
        if (mats.TryGetValue(key, out var mat)) return mat;
        string baseName = Sanitize(string.IsNullOrEmpty(e.name) ? "material" : e.name);
        // Named after the game's material; if that name is already taken by a
        // different texture combination, add a stable hash of the combination.
        string path = $"{Root}/Materials/{baseName}.mat";
        var existing = AssetDatabase.LoadAssetAtPath<Material>(path);
        if ((existing != null && existing.GetTag("LBPKKey", false) != key) || mats.Values.Any(v => AssetDatabase.GetAssetPath(v) == path))
            path = $"{Root}/Materials/{baseName}_{StableHash(key):X8}.mat";
        mat = AssetDatabase.LoadAssetAtPath<Material>(path);
        bool create = mat == null;
        if (create) mat = new Material(Shader.Find("Standard"));
        mat.shader = Shader.Find("Standard");
        mat.SetOverrideTag("LBPKKey", key);
        mat.color = col;
        mat.SetFloat("_Metallic", 0f);
        mat.SetFloat("_Glossiness", 0.15f);
        if (!string.IsNullOrEmpty(e.baseColor)) mat.mainTexture = AssetDatabase.LoadAssetAtPath<Texture2D>(e.baseColor);
        if (!string.IsNullOrEmpty(e.normal))
        {
            mat.SetTexture("_BumpMap", AssetDatabase.LoadAssetAtPath<Texture2D>(e.normal));
            mat.SetFloat("_BumpScale", 1f);
            mat.EnableKeyword("_NORMALMAP");
        }
        else mat.DisableKeyword("_NORMALMAP");
        if (fade)
        {
            mat.SetFloat("_Mode", 2f);
            mat.SetOverrideTag("RenderType", "Transparent");
            mat.SetInt("_SrcBlend", (int)BlendMode.SrcAlpha);
            mat.SetInt("_DstBlend", (int)BlendMode.OneMinusSrcAlpha);
            mat.SetInt("_ZWrite", 0);
            mat.DisableKeyword("_ALPHATEST_ON");
            mat.EnableKeyword("_ALPHABLEND_ON");
            mat.DisableKeyword("_ALPHAPREMULTIPLY_ON");
            mat.SetFloat("_Glossiness", 0.85f);
            mat.renderQueue = (int)RenderQueue.Transparent;
        }
        else if (cut)
        {
            mat.SetFloat("_Mode", 1f);
            mat.SetOverrideTag("RenderType", "TransparentCutout");
            mat.SetInt("_SrcBlend", (int)BlendMode.One);
            mat.SetInt("_DstBlend", (int)BlendMode.Zero);
            mat.SetInt("_ZWrite", 1);
            mat.EnableKeyword("_ALPHATEST_ON");
            mat.DisableKeyword("_ALPHABLEND_ON");
            mat.DisableKeyword("_ALPHAPREMULTIPLY_ON");
            mat.SetFloat("_Cutoff", 0.5f);
            mat.renderQueue = (int)RenderQueue.AlphaTest;
        }
        else
        {
            mat.SetFloat("_Mode", 0f);
            mat.SetOverrideTag("RenderType", "");
            mat.SetInt("_SrcBlend", (int)BlendMode.One);
            mat.SetInt("_DstBlend", (int)BlendMode.Zero);
            mat.SetInt("_ZWrite", 1);
            mat.DisableKeyword("_ALPHATEST_ON");
            mat.renderQueue = -1;
        }
        if (create) AssetDatabase.CreateAsset(mat, path);
        else EditorUtility.SetDirty(mat);
        mats[key] = mat;
        return mat;
    }

    static uint StableHash(string s)   // FNV-1a: string.GetHashCode differs between runs
    {
        uint h = 2166136261u;
        foreach (char c in s) { h ^= c; h *= 16777619u; }
        return h;
    }

    static string Sanitize(string s)
    {
        foreach (var c in Path.GetInvalidFileNameChars()) s = s.Replace(c, '_');
        return s.Replace('.', '_');
    }

    // ---- prefabs ----------------------------------------------------------------
    static bool BuildPrefab(ModelEntry m, Dictionary<string, Material> mats, Dictionary<string, bool> cutout)
    {
        var src = AssetDatabase.LoadAssetAtPath<GameObject>(m.path);
        if (src == null) return false;
        var go = (GameObject)UnityEngine.Object.Instantiate(src);
        go.name = Path.GetFileNameWithoutExtension(m.path);
        var byName = new Dictionary<string, MatEntry>();
        foreach (var e in m.materials ?? new MatEntry[0]) if (e.name != null && !byName.ContainsKey(e.name)) byName[e.name] = e;
        foreach (var r in go.GetComponentsInChildren<Renderer>(true))
        {
            var sm = r.sharedMaterials;
            for (int k = 0; k < sm.Length; k++)
            {
                MatEntry e = null;
                if (sm[k] != null) byName.TryGetValue(sm[k].name, out e);
                if (e == null && m.materials != null && k < m.materials.Length) e = m.materials[k];
                if (e != null) sm[k] = GetMaterial(e, mats, cutout);
            }
            r.sharedMaterials = sm;
        }
        var rel = m.path.Substring((Root + "/Models/").Length);
        var prefabPath = $"{Root}/Prefabs/{Path.ChangeExtension(rel, ".prefab")}";
        Directory.CreateDirectory(Path.GetDirectoryName(prefabPath));
        // Tracks carry their motors (hinges, pistons, rotators) as one glTF
        // animation: copy it to a looping clip and play it with an Animator.
        var clip = AssetDatabase.LoadAllAssetsAtPath(m.path).OfType<AnimationClip>().FirstOrDefault();
        if (clip != null)
        {
            var baseName = Path.ChangeExtension(prefabPath, null);
            var loopClip = UnityEngine.Object.Instantiate(clip);
            loopClip.name = clip.name;
            var st = AnimationUtility.GetAnimationClipSettings(loopClip);
            st.loopTime = true;
            AnimationUtility.SetAnimationClipSettings(loopClip, st);
            AssetDatabase.DeleteAsset(baseName + "_motors.anim");
            AssetDatabase.CreateAsset(loopClip, baseName + "_motors.anim");
            AssetDatabase.DeleteAsset(baseName + "_motors.controller");
            var ctl = UnityEditor.Animations.AnimatorController.CreateAnimatorControllerAtPathWithClip(
                baseName + "_motors.controller", loopClip);
            var anim = go.GetComponent<Animator>() ?? go.AddComponent<Animator>();
            anim.runtimeAnimatorController = ctl;
        }
        PrefabUtility.SaveAsPrefabAsset(go, prefabPath);
        UnityEngine.Object.DestroyImmediate(go);
        return true;
    }
}
