#!/usr/bin/env python3
"""Validate LIFEVERSE dist GLBs against the manifest. Pure Python, no bpy.

    python3 scripts/validate_glb.py --manifest manifest.json --dist dist --all
    python3 scripts/validate_glb.py --manifest manifest.json --dist dist \
        --category vehicles
    python3 scripts/validate_glb.py --file some/model.glb   # parser smoke test

Checks per dist/<id>/lod{0,1,2}.glb:
  * GLB container: magic 'glTF', version 2, declared length, JSON chunk.
  * Triangle count vs manifest tri budget for that LOD (defaults by
    category when the manifest omits budgets; 5% tolerance).
  * World bounding box (node transforms applied to accessor min/max):
    min Y ~= 0, X/Z centred on 0, size vs target_dimensions_m
    (proportional fit: no dimension may exceed target by >15%, and the
    largest fill ratio must be >= 0.75; people: height within 10%).
  * Embedded textures present when the material set references images
    (image count reported; zero images is a warning, not a failure,
    because purely procedural PBR materials are legitimate).
  * Required node names: vehicles wheel_FL/FR/RL/RR + steering_wheel
    (rickshaw wheel_F/RL/RR, motorcycle wheel_F/R, both with the
    handlebar exported as steering_wheel); people head/torso/arm_L/
    arm_R/leg_L/leg_R.

The glTF parsing is done manually (struct + json) so CI needs no
third-party packages; if trimesh happens to be installed it is used as an
independent cross-check of the triangle count only.

Exit code: 0 = all pass, 1 = validation failures, 2 = usage/IO error.
"""
import argparse
import json
import math
import os
import struct
import sys

DEFAULT_BUDGETS = {
    "buildings": (40000, 15000, 6000),
    "vehicles": (60000, 25000, 10000),
    "people": (20000, 8000, 3000),
    "props": (20000, 8000, 3000),
}
CATEGORY_ALIASES = {
    "building": "buildings", "buildings": "buildings",
    "vehicle": "vehicles", "vehicles": "vehicles",
    "person": "people", "people": "people", "character": "people",
    "characters": "people", "prop": "props", "props": "props",
}
# Keyword fallback for categorising manifest ids without a category field.
_ID_KEYWORDS = [
    ("buildings", ("building", "tower", "plaza", "supermarket", "bank",
                   "apartment", "hospital", "petrol")),
    ("vehicles", ("vehicle", "sedan", "hatchback", "suv", "rickshaw",
                  "motorcycle", "pickup", "bus")),
    ("people", ("person", "shalwar", "abaya", "cashier", "police", "doctor")),
    ("props", ("prop", "tree", "lamp", "traffic", "bench", "shelf",
               "fridge", "checkout", "cafe", "desk")),
]
PEOPLE_NODES = ("head", "torso", "arm_L", "arm_R", "leg_L", "leg_R")
CAR_NODES = ("wheel_FL", "wheel_FR", "wheel_RL", "wheel_RR", "steering_wheel")


# --------------------------------------------------------------------------
# Minimal matrix math (column-major 4x4, glTF convention)
# --------------------------------------------------------------------------
def mat_identity():
    return [1.0 if i % 5 == 0 else 0.0 for i in range(16)]


def mat_mul(a, b):
    """a * b for column-major 4x4 matrices stored as flat lists."""
    out = [0.0] * 16
    for col in range(4):
        for row in range(4):
            out[col * 4 + row] = sum(a[k * 4 + row] * b[col * 4 + k]
                                     for k in range(4))
    return out


def mat_from_trs(translation, rotation_xyzw, scale):
    x, y, z, w = rotation_xyzw
    xx, yy, zz = x * x, y * y, z * z
    xy, xz, yz = x * y, x * z, y * z
    wx, wy, wz = w * x, w * y, w * z
    rot = [
        1 - 2 * (yy + zz), 2 * (xy + wz), 2 * (xz - wy), 0.0,
        2 * (xy - wz), 1 - 2 * (xx + zz), 2 * (yz + wx), 0.0,
        2 * (xz + wy), 2 * (yz - wx), 1 - 2 * (xx + yy), 0.0,
        0.0, 0.0, 0.0, 1.0,
    ]
    sx, sy, sz = scale
    scl = [sx, 0, 0, 0, 0, sy, 0, 0, 0, 0, sz, 0, 0, 0, 0, 1.0]
    tx, ty, tz = translation
    trn = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, tx, ty, tz, 1.0]
    return mat_mul(trn, mat_mul(rot, scl))


def mat_apply(m, p):
    x, y, z = p
    return (m[0] * x + m[4] * y + m[8] * z + m[12],
            m[1] * x + m[5] * y + m[9] * z + m[13],
            m[2] * x + m[6] * y + m[10] * z + m[14])


# --------------------------------------------------------------------------
# GLB parsing
# --------------------------------------------------------------------------
class GlbError(Exception):
    pass


def parse_glb(path):
    """Return dict with gltf JSON, triangle count, bbox, node names, images."""
    with open(path, "rb") as fh:
        data = fh.read()
    if len(data) < 20:
        raise GlbError("file too small (%d bytes)" % len(data))
    magic, version, length = struct.unpack_from("<III", data, 0)
    if magic != 0x46546C67:  # 'glTF'
        raise GlbError("bad magic 0x%08x (not a GLB)" % magic)
    if version != 2:
        raise GlbError("glTF version %d, expected 2" % version)
    if length != len(data):
        raise GlbError("declared length %d != file size %d" % (length, len(data)))
    chunk_len, chunk_type = struct.unpack_from("<II", data, 12)
    if chunk_type != 0x4E4F534A:  # 'JSON'
        raise GlbError("first chunk is not JSON")
    if 20 + chunk_len > len(data):
        raise GlbError("JSON chunk overruns file")
    try:
        gltf = json.loads(data[20:20 + chunk_len].decode("utf-8"))
    except Exception as exc:
        raise GlbError("JSON chunk does not parse: %s" % exc)
    if str(gltf.get("asset", {}).get("version", "")).split(".")[0] != "2":
        raise GlbError("asset.version is not 2.x: %r"
                       % gltf.get("asset", {}).get("version"))

    accessors = gltf.get("accessors", [])
    meshes = gltf.get("meshes", [])
    nodes = gltf.get("nodes", [])

    # Triangle count across all mesh primitives.
    triangles = 0
    for mesh in meshes:
        for prim in mesh.get("primitives", []):
            mode = prim.get("mode", 4)
            if "indices" in prim:
                count = accessors[prim["indices"]].get("count", 0)
            elif "POSITION" in prim.get("attributes", {}):
                count = accessors[prim["attributes"]["POSITION"]].get("count", 0)
            else:
                continue
            if mode == 4:      # TRIANGLES
                triangles += count // 3
            elif mode in (5, 6):  # TRIANGLE_STRIP / FAN
                triangles += max(0, count - 2)

    # World bbox: walk the default scene, composing node transforms and
    # transforming each POSITION accessor's min/max corners.
    scenes = gltf.get("scenes", [])
    scene_idx = gltf.get("scene", 0)
    roots = scenes[scene_idx].get("nodes", []) if scenes else list(range(len(nodes)))
    lo = [math.inf] * 3
    hi = [-math.inf] * 3
    node_names = []

    def visit(node_idx, parent_matrix):
        node = nodes[node_idx]
        if node.get("name"):
            node_names.append(node["name"])
        if "matrix" in node:
            local = [float(v) for v in node["matrix"]]
        else:
            local = mat_from_trs(node.get("translation", (0, 0, 0)),
                                 node.get("rotation", (0, 0, 0, 1)),
                                 node.get("scale", (1, 1, 1)))
        world = mat_mul(parent_matrix, local)
        if "mesh" in node:
            for prim in meshes[node["mesh"]].get("primitives", []):
                pos_idx = prim.get("attributes", {}).get("POSITION")
                if pos_idx is None:
                    continue
                acc = accessors[pos_idx]
                amin, amax = acc.get("min"), acc.get("max")
                if not amin or not amax:
                    continue
                for cx in (amin[0], amax[0]):
                    for cy in (amin[1], amax[1]):
                        for cz in (amin[2], amax[2]):
                            p = mat_apply(world, (cx, cy, cz))
                            for i in range(3):
                                lo[i] = min(lo[i], p[i])
                                hi[i] = max(hi[i], p[i])
        for child in node.get("children", []):
            visit(child, world)

    for root in roots:
        visit(root, mat_identity())
    if lo[0] == math.inf:
        raise GlbError("no mesh geometry / POSITION bounds found")

    return {
        "gltf": gltf,
        "triangles": triangles,
        "bbox_min": tuple(lo),
        "bbox_max": tuple(hi),
        "size": tuple(hi[i] - lo[i] for i in range(3)),
        "node_names": node_names,
        "images": len(gltf.get("images", [])),
        "textures": len(gltf.get("textures", [])),
        "materials": len(gltf.get("materials", [])),
        "meshes": len(meshes),
        "file_size": len(data),
    }


def trimesh_cross_check(path, manual_triangles):
    """Optional independent triangle count; returns note string or None."""
    try:
        import trimesh  # noqa: F401  (optional dependency)
    except Exception:
        return None
    try:
        scene = trimesh.load(path, force="scene")
        total = 0
        for geom in scene.geometry.values():
            total += len(getattr(geom, "faces", []))
        if total != manual_triangles:
            return ("trimesh counts %d tris vs manual %d (instancing/skin "
                    "differences possible)" % (total, manual_triangles))
        return "trimesh cross-check agrees (%d tris)" % total
    except Exception as exc:
        return "trimesh cross-check failed: %s" % exc


# --------------------------------------------------------------------------
# Manifest handling (mirrors blender_process.py's tolerant reader)
# --------------------------------------------------------------------------
def load_manifest(path):
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    if isinstance(data, dict) and isinstance(data.get("assets"), list):
        return data["assets"]
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        assets = []
        for key, value in data.items():
            if isinstance(value, dict):
                entry = dict(value)
                entry.setdefault("id", key)
                assets.append(entry)
        return assets
    raise ValueError("unrecognised manifest format")


def asset_category(asset):
    raw = str(asset.get("category") or asset.get("kind") or "").strip().lower()
    if raw in CATEGORY_ALIASES:
        return CATEGORY_ALIASES[raw]
    aid = str(asset.get("id", "")).lower()
    for cat, keywords in _ID_KEYWORDS:
        if any(k in aid for k in keywords):
            return cat
    return None


def target_dims(asset):
    raw = asset.get("target_dimensions_m") or asset.get("dimensions_m") \
        or asset.get("target_size_m") or asset.get("size_m")
    if raw is None:
        return (None, None, None)
    if isinstance(raw, (list, tuple)):
        vals = list(raw) + [None, None, None]
        return tuple(float(v) if v else None for v in vals[:3])
    if isinstance(raw, dict):
        def pick(*keys):
            for k in keys:
                if raw.get(k):
                    return float(raw[k])
            return None
        return (pick("x", "width", "w"), pick("y", "height", "h"),
                pick("z", "depth", "length", "d", "l"))
    return (None, None, None)


def tri_budgets(asset):
    raw = asset.get("tri_budgets") or asset.get("lod_tri_budgets") \
        or asset.get("budgets") or asset.get("triangle_budgets")
    if isinstance(raw, dict):
        vals = [raw.get(k) for k in ("lod0", "lod1", "lod2")]
        if any(vals):
            return tuple(int(v) if v else None for v in vals)
    if isinstance(raw, (list, tuple)) and raw:
        vals = list(raw) + [None, None, None]
        return tuple(int(v) if v else None for v in vals[:3])
    return DEFAULT_BUDGETS.get(asset_category(asset), (None, None, None))


def required_nodes(asset):
    if isinstance(asset.get("required_nodes"), list):
        return tuple(asset["required_nodes"])
    cat = asset_category(asset)
    aid = str(asset.get("id", "")).lower()
    if cat == "people":
        return PEOPLE_NODES
    if cat == "vehicles":
        if "rickshaw" in aid:
            return ("wheel_F", "wheel_RL", "wheel_RR", "steering_wheel")
        if "motorcycle" in aid or "motorbike" in aid:
            return ("wheel_F", "wheel_R", "steering_wheel")
        return CAR_NODES
    return ()


# --------------------------------------------------------------------------
# Validation
# --------------------------------------------------------------------------
def validate_one(path, asset, lod):
    """Return (errors, warnings, info_dict_or_None)."""
    errors, warnings = [], []
    if not os.path.isfile(path):
        return (["missing file %s" % path], warnings, None)
    try:
        info = parse_glb(path)
    except GlbError as exc:
        return (["%s: %s" % (os.path.basename(path), exc)], warnings, None)
    except Exception as exc:
        return (["%s: unreadable (%s)" % (os.path.basename(path), exc)], warnings, None)

    budgets = tri_budgets(asset)
    budget = budgets[lod] if lod < len(budgets) else None
    if budget and info["triangles"] > budget * 1.05:
        errors.append("lod%d %d tris > budget %d (+5%% tol)"
                      % (lod, info["triangles"], budget))
    if info["triangles"] == 0:
        errors.append("lod%d has zero triangles" % lod)

    lo, hi, size = info["bbox_min"], info["bbox_max"], info["size"]
    ground_tol = max(0.05, size[1] * 0.02)
    if abs(lo[1]) > ground_tol:
        errors.append("min Y %.3f not ~0 (tol %.3f)" % (lo[1], ground_tol))
    for axis, name in ((0, "X"), (2, "Z")):
        centre = (lo[axis] + hi[axis]) / 2.0
        tol = max(0.10, size[axis] * 0.08)
        if abs(centre) > tol:
            warnings.append("%s centre %.3f off origin (tol %.3f)" % (name, centre, tol))

    tx, ty, tz = target_dims(asset)
    targets = (tx, ty, tz)
    if any(targets):
        if asset_category(asset) == "people" and ty:
            if abs(size[1] - ty) > ty * 0.10:
                errors.append("height %.2f m vs target %.2f m (>10%% off)"
                              % (size[1], ty))
        else:
            ratios = []
            for axis in range(3):
                if targets[axis]:
                    ratio = size[axis] / targets[axis]
                    ratios.append(ratio)
                    if ratio > 1.15:
                        errors.append("size[%s] %.2f exceeds target %.2f by >15%%"
                                      % ("xyz"[axis], size[axis], targets[axis]))
            if ratios and max(ratios) < 0.75:
                errors.append("model fills only %.0f%% of target box "
                              "(proportional fit should touch one axis)"
                              % (max(ratios) * 100))

    if info["images"] == 0:
        warnings.append("no embedded textures (procedural PBR only)")
    have = {str(n).lower() for n in info["node_names"]}
    missing = [n for n in required_nodes(asset) if n.lower() not in have]
    if missing:
        errors.append("missing required node(s): %s" % ", ".join(missing))
    return errors, warnings, info


def fmt_size(size):
    return "%.2fx%.2fx%.2f" % size


def main(argv=None):
    parser = argparse.ArgumentParser(description="Validate LIFEVERSE dist GLBs")
    parser.add_argument("--manifest", default="manifest.json")
    parser.add_argument("--dist", default="dist")
    parser.add_argument("--category", help="buildings|vehicles|people|props")
    parser.add_argument("--asset", help="single asset id")
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--file", help="validate one GLB file only (parser check)")
    parser.add_argument("--lods", default="0,1,2", help="comma list, default 0,1,2")
    args = parser.parse_args(argv)

    if args.file:
        if not os.path.isfile(args.file):
            print("ERROR: no such file: %s" % args.file)
            return 2
        try:
            info = parse_glb(args.file)
        except GlbError as exc:
            print("FAIL %s: %s" % (args.file, exc))
            return 1
        print("OK   %s" % args.file)
        print("     size %.1f KB | meshes %d | materials %d | images %d | "
              "triangles %d" % (info["file_size"] / 1024.0, info["meshes"],
                                info["materials"], info["images"],
                                info["triangles"]))
        print("     bbox min (%.3f, %.3f, %.3f) max (%.3f, %.3f, %.3f) "
              "size %s m" % (info["bbox_min"] + info["bbox_max"]
                             + (fmt_size(info["size"]),)))
        print("     nodes (%d): %s" % (len(info["node_names"]),
                                       ", ".join(info["node_names"][:24])
                                       + (" ..." if len(info["node_names"]) > 24 else "")))
        note = trimesh_cross_check(args.file, info["triangles"])
        if note:
            print("     " + note)
        return 0

    if not os.path.isfile(args.manifest):
        print("ERROR: manifest not found: %s" % args.manifest)
        return 2
    base_dir = os.path.dirname(os.path.abspath(args.manifest))
    dist_dir = args.dist if os.path.isabs(args.dist) else os.path.join(base_dir, args.dist)
    assets = load_manifest(args.manifest)
    if args.asset:
        assets = [a for a in assets if str(a.get("id", "")).lower() == args.asset.lower()]
    elif args.category:
        cat = CATEGORY_ALIASES.get(args.category.strip().lower())
        if cat is None:
            print("ERROR: unknown category %r" % args.category)
            return 2
        assets = [a for a in assets if asset_category(a) == cat]
    if not assets:
        print("ERROR: no assets selected")
        return 2
    lods = [int(v) for v in args.lods.split(",") if v.strip() != ""]

    header = "%-34s %-5s %9s %9s  %-17s %5s  %s" % (
        "ASSET", "LOD", "TRIS", "BUDGET", "SIZE m (x*y*z)", "IMG", "RESULT")
    print(header)
    print("-" * len(header))
    total_fail = 0
    total_checks = 0
    for asset in assets:
        aid = str(asset.get("id", "<no id>"))
        budgets = tri_budgets(asset)
        for lod in lods:
            total_checks += 1
            path = os.path.join(dist_dir, aid, "lod%d.glb" % lod)
            errors, warnings, info = validate_one(path, asset, lod)
            budget = budgets[lod] if lod < len(budgets) else None
            if info:
                row = "%-34s lod%-2d %9d %9s  %-17s %5d  %s" % (
                    aid[:34], lod, info["triangles"],
                    str(budget) if budget else "-",
                    fmt_size(info["size"]), info["images"],
                    "FAIL" if errors else "pass")
            else:
                row = "%-34s lod%-2d %9s %9s  %-17s %5s  FAIL" % (
                    aid[:34], lod, "-", str(budget) if budget else "-", "-", "-")
            print(row)
            for err in errors:
                print("    ERROR: %s" % err)
            for warn in warnings:
                print("    warn:  %s" % warn)
            if errors:
                total_fail += 1
    print("-" * len(header))
    print("%d/%d checks passed" % (total_checks - total_fail, total_checks))
    return 1 if total_fail else 0


if __name__ == "__main__":
    sys.exit(main())
