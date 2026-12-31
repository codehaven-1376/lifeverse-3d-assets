#!/usr/bin/env python3
"""LIFEVERSE asset pipeline: source/procedural -> normalized LOD GLBs + preview.

Run headless (Blender 4.x, CPU only, no addons beyond built-in glTF):

    blender --background --python scripts/blender_process.py -- \
        --manifest manifest.json --category buildings --out dist
    blender --background --python scripts/blender_process.py -- \
        --manifest manifest.json --asset vehicle_sedan --out dist
    blender --background --python scripts/blender_process.py -- \
        --manifest manifest.json --all --out dist [--sources sources]

Per asset:
  1. Import sources/<source_file> (glb/gltf/fbx/obj) if it exists; otherwise,
     when the manifest status is "procedural_placeholder" (or no source is
     declared), build the detailed procedural model via
     build_procedural_hd.build_asset().
  2. Rotate so the front faces +Z in exported glTF space (manifest
     source_forward), scale to target_dimensions_m, centre X/Z on 0 and put
     min Y on 0 (glTF space; in Blender that is centre X/Y, min Z = 0).
  3. Recalculate normals outward, smooth-shade by angle (handles the
     Blender 4.1 removal of mesh.use_auto_smooth), preserve named nodes
     (wheel_FL/FR/RL/RR, steering_wheel, head/torso/arm_L/...).
  4. Cap embedded textures per LOD (2048/1024/512), decimate LOD1/LOD2 to
     the manifest triangle budgets, export dist/<id>/lod{0,1,2}.glb with
     embedded textures, render a 1024x1024 3/4 preview to
     dist/previews/<id>.png (Eevee, studio background, sun + fill).

Manifest schema (tolerant reader; see _asset_field helpers):
    {"assets": [{"id": "vehicle_sedan", "category": "vehicles",
                  "source_file": "vehicle_sedan.glb",
                  "status": "procedural_placeholder",
                  "source_forward": "+Z",
                  "target_dimensions_m": {"x": 1.82, "y": 1.46, "z": 4.65},
                  "tri_budgets": {"lod0": 60000, "lod1": 25000, "lod2": 10000}}]}
target_dimensions_m is in glTF space: x=width, y=height, z=depth/length.
A list [x, y, z] and width/height/depth keys are also accepted, as are
"lod_tri_budgets"/"budgets" and list budgets [lod0, lod1, lod2].
Assets without a category are categorised from their id via
build_procedural_hd. Default budgets when the manifest omits them:
buildings 40k/15k/6k, vehicles 60k/25k/10k, people 20k/8k/3k, props 20k/8k/3k.

Exit code is non-zero if any selected asset failed; other assets still run.
"""
import json
import math
import os
import re
import sys
import traceback

# Make sibling scripts importable regardless of Blender's cwd.
_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__)) if "__file__" in globals() else os.getcwd()
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

import bmesh
import bpy
from mathutils import Matrix, Vector

import build_procedural_hd as procedural

DEFAULT_BUDGETS = {
    "buildings": (40000, 15000, 6000),
    "vehicles": (60000, 25000, 10000),
    "people": (20000, 8000, 3000),
    "props": (20000, 8000, 3000),
}
TEXTURE_CAPS = (2048, 1024, 512)
CATEGORY_ALIASES = {
    "building": "buildings", "buildings": "buildings",
    "vehicle": "vehicles", "vehicles": "vehicles",
    "person": "people", "people": "people", "character": "people",
    "characters": "people", "prop": "props", "props": "props",
}


# --------------------------------------------------------------------------
# Manifest handling
# --------------------------------------------------------------------------
def load_manifest(path):
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    if isinstance(data, dict) and isinstance(data.get("assets"), list):
        return data["assets"]
    if isinstance(data, list):
        return data
    if isinstance(data, dict):  # {id: {...}, ...}
        assets = []
        for key, value in data.items():
            if isinstance(value, dict):
                entry = dict(value)
                entry.setdefault("id", key)
                assets.append(entry)
        return assets
    raise ValueError("unrecognised manifest format in %s" % path)


def asset_category(asset):
    raw = str(asset.get("category") or asset.get("kind") or "").strip().lower()
    if raw in CATEGORY_ALIASES:
        return CATEGORY_ALIASES[raw]
    return procedural.category_of(asset.get("id", ""))


def target_dims(asset):
    """Return (x, y, z) target size in glTF metres; entries may be None."""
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
    return DEFAULT_BUDGETS.get(asset_category(asset), (20000, 8000, 3000))


def select_assets(assets, args):
    if args.asset:
        wanted = {a.strip().lower() for a in args.asset.split(",") if a.strip()}
        chosen = [a for a in assets if str(a.get("id", "")).lower() in wanted
                  or procedural.resolve_asset_id(a.get("id", "")) in
                  {procedural.resolve_asset_id(w) for w in wanted}]
        if not chosen:
            # Allow building a known procedural asset absent from the manifest.
            for w in wanted:
                cid = procedural.resolve_asset_id(w)
                if cid:
                    chosen.append({"id": cid, "category": procedural.category_of(cid),
                                   "status": "procedural_placeholder"})
        return chosen
    if args.category:
        cat = CATEGORY_ALIASES.get(args.category.strip().lower())
        if cat is None:
            raise ValueError("unknown category %r (buildings|vehicles|people|props)"
                             % args.category)
        return [a for a in assets if asset_category(a) == cat]
    return list(assets)  # --all (and default)


# --------------------------------------------------------------------------
# Scene utilities
# --------------------------------------------------------------------------
def clear_scene():
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete()
    for datablocks in (bpy.data.meshes, bpy.data.curves, bpy.data.cameras,
                       bpy.data.lights, bpy.data.armatures):
        for block in list(datablocks):
            if block.users == 0:
                datablocks.remove(block)
    for col in list(bpy.data.collections):
        if col.users <= 1:
            try:
                bpy.data.collections.remove(col)
            except Exception:
                pass
    # Images/materials: drop orphans so texture caps of the previous asset
    # never leak into the next export. Cached procedural materials are
    # rebuilt on demand because build_procedural_hd checks its own cache;
    # clear that too when its materials are gone.
    for mat_ in list(bpy.data.materials):
        if mat_.users == 0:
            bpy.data.materials.remove(mat_)
    for img in list(bpy.data.images):
        if img.users == 0:
            bpy.data.images.remove(img)
    # Cached material references are stale after the orphan removal above
    # (touching v.name raises ReferenceError: Material has been removed),
    # so drop the cache outright; materials rebuild on demand.
    procedural._MAT_CACHE = {}


def mesh_objects():
    return [o for o in bpy.context.scene.objects if o.type == "MESH"]


def root_objects():
    return [o for o in bpy.context.scene.objects if o.parent is None
            and o.type in ("MESH", "ARMATURE", "EMPTY", "FONT", "CURVE")]


def world_bbox(objects=None):
    """World-space (min, max) Vector pair over evaluated mesh geometry."""
    deps = bpy.context.evaluated_depsgraph_get()
    lo = Vector((math.inf,) * 3)
    hi = Vector((-math.inf,) * 3)
    found = False
    for obj in (objects if objects is not None else mesh_objects()):
        if obj.type != "MESH":
            continue
        evaluated = obj.evaluated_get(deps)
        for corner in evaluated.bound_box:
            world = evaluated.matrix_world @ Vector(corner)
            lo = Vector(map(min, lo, world))
            hi = Vector(map(max, hi, world))
            found = True
    if not found:
        raise RuntimeError("no mesh geometry in scene")
    return lo, hi


def tri_count(objects=None):
    deps = bpy.context.evaluated_depsgraph_get()
    total = 0
    for obj in (objects if objects is not None else mesh_objects()):
        if obj.type != "MESH":
            continue
        evaluated = obj.evaluated_get(deps)
        mesh = evaluated.to_mesh()
        mesh.calc_loop_triangles()
        total += len(mesh.loop_triangles)
        evaluated.to_mesh_clear()
    return total


# --------------------------------------------------------------------------
# Import / build
# --------------------------------------------------------------------------
def import_source(path):
    ext = os.path.splitext(path)[1].lower()
    before = set(bpy.data.objects)
    if ext in (".glb", ".gltf"):
        bpy.ops.import_scene.gltf(filepath=path)
    elif ext == ".fbx":
        bpy.ops.import_scene.fbx(filepath=path)
    elif ext == ".obj":
        if hasattr(bpy.ops.wm, "obj_import"):  # Blender >= 3.2
            bpy.ops.wm.obj_import(filepath=path)
        else:
            bpy.ops.import_scene.obj(filepath=path)
    else:
        raise ValueError("unsupported source format: %s" % path)
    new = [o for o in bpy.data.objects if o not in before]
    if not any(o.type == "MESH" for o in new):
        raise RuntimeError("import of %s produced no meshes" % path)
    return new


def obtain_geometry(asset, sources_dir):
    """Import the source file if present, else build procedurally."""
    asset_id = asset.get("id", "")
    source_file = asset.get("source_file") or asset.get("source") or ""
    status = str(asset.get("status") or "").strip().lower()
    candidates = []
    if source_file and os.path.splitext(str(source_file))[1].lower() in (
            ".glb", ".gltf", ".fbx", ".obj"):
        candidates.append(os.path.join(sources_dir, str(source_file)))
        candidates.append(str(source_file))  # absolute / cwd-relative path
    for ext in (".glb", ".gltf", ".fbx", ".obj"):
        candidates.append(os.path.join(sources_dir, str(asset_id) + ext))
    for path in candidates:
        if os.path.isfile(path) and os.path.getsize(path) > 0:
            print("[process] %s: importing %s" % (asset_id, path))
            import_source(os.path.abspath(path))
            return "source"
    if status in ("procedural_placeholder", "procedural", "placeholder", ""):
        print("[process] %s: no source file, building procedural HD model" % asset_id)
        procedural.build_asset(asset_id)
        return "procedural"
    raise FileNotFoundError(
        "%s: source file not found (looked in %s) and status %r is not "
        "procedural_placeholder" % (asset_id, sources_dir, status))


# --------------------------------------------------------------------------
# Normalisation: forward, scale, centre, ground, normals, smoothing
# --------------------------------------------------------------------------
# Rotation about the up axis that turns a declared glTF forward into +Z.
# The same signed angle works about Blender's Z (see module docstring).
_FORWARD_ROTATION_DEG = {"+z": 0.0, "z": 0.0, "+x": -90.0, "x": -90.0,
                         "-z": 180.0, "-x": 90.0,
                         # Blender-space declarations, just in case:
                         "-y": 0.0, "+y": 180.0, "y": 180.0}


def rotate_forward(asset):
    raw = str(asset.get("source_forward") or asset.get("forward") or "+Z")
    key = raw.strip().lower().replace(" ", "")
    angle = _FORWARD_ROTATION_DEG.get(key)
    if angle is None:
        print("[process] WARNING unknown source_forward %r, assuming +Z" % raw)
        return
    if angle == 0.0:
        return
    rot = Matrix.Rotation(math.radians(angle), 4, "Z")
    for obj in root_objects():
        obj.matrix_world = rot @ obj.matrix_world
    bpy.context.view_layer.update()


def scale_to_target(asset):
    tx, ty, tz = target_dims(asset)
    if not any((tx, ty, tz)):
        print("[process] %s: no target_dimensions_m, keeping native scale"
              % asset.get("id"))
        return
    lo, hi = world_bbox()
    size = hi - lo  # Blender: x=width, y=depth, z=height
    # Map glTF targets onto Blender axes: x->x, z(depth)->y, y(height)->z.
    pairs = [(tx, size.x), (tz, size.y), (ty, size.z)]
    ratios = [t / s for t, s in pairs if t and s > 1e-9]
    if not ratios:
        return
    if asset_category(asset) == "people" and ty and size.z > 1e-9:
        factor = ty / size.z  # people: exact height, proportions preserved
    else:
        factor = min(ratios)  # fit inside the target box, proportionally
    if abs(factor - 1.0) < 1e-6:
        return
    scale = Matrix.Diagonal((factor, factor, factor, 1.0))
    for obj in root_objects():
        obj.matrix_world = scale @ obj.matrix_world
    bpy.context.view_layer.update()
    print("[process] %s: scaled x%.4f toward target %s"
          % (asset.get("id"), factor, (tx, ty, tz)))


def centre_and_ground():
    lo, hi = world_bbox()
    offset = Vector((-(lo.x + hi.x) / 2.0, -(lo.y + hi.y) / 2.0, -lo.z))
    if offset.length < 1e-9:
        return
    shift = Matrix.Translation(offset)
    for obj in root_objects():
        obj.matrix_world = shift @ obj.matrix_world
    bpy.context.view_layer.update()


def bake_transforms():
    """Apply transforms into mesh data (names/hierarchy of named nodes kept).

    Objects with an armature modifier keep their hierarchy (skinned people);
    everything else is unparented with its world matrix baked in, which makes
    decimation and glTF export predictable.
    """
    bpy.context.view_layer.update()
    for obj in list(mesh_objects()):
        if any(mod.type == "ARMATURE" for mod in obj.modifiers):
            continue
        if obj.data.users > 1:
            obj.data = obj.data.copy()
        matrix = obj.matrix_world.copy()
        obj.parent = None
        obj.matrix_world = Matrix.Identity(4)
        obj.data.transform(matrix)
        # Negative-determinant matrices flip winding; fix normals after.
        if matrix.determinant() < 0:
            obj.data.flip_normals()
        obj.data.update()


def fix_normals_and_smoothing(angle_deg=40.0):
    for obj in mesh_objects():
        if obj.data.users > 1:
            obj.data = obj.data.copy()
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
        bm.to_mesh(obj.data)
        bm.free()
        # Smooth by angle, across Blender versions:
        #  >= 4.1: bpy.ops.object.shade_auto_smooth (use_auto_smooth removed)
        #  <= 4.0: mesh.use_auto_smooth + auto_smooth_angle
        done = False
        if hasattr(bpy.ops.object, "shade_auto_smooth"):
            try:
                bpy.ops.object.select_all(action="DESELECT")
                obj.select_set(True)
                bpy.context.view_layer.objects.active = obj
                bpy.ops.object.shade_auto_smooth(angle=math.radians(angle_deg))
                done = True
            except Exception:
                done = False
        if not done and hasattr(obj.data, "use_auto_smooth"):
            for poly in obj.data.polygons:
                poly.use_smooth = True
            try:
                obj.data.use_auto_smooth = True
                obj.data.auto_smooth_angle = math.radians(angle_deg)
            except Exception:
                pass
        elif not done:
            for poly in obj.data.polygons:
                poly.use_smooth = True


# --------------------------------------------------------------------------
# Textures, LODs, export, preview
# --------------------------------------------------------------------------
def cap_textures(max_size):
    """Downscale every image in the file to at most max_size on its long edge.

    Called with descending caps (2048 -> 1024 -> 512) so the destructive
    resize is safe: each LOD export embeds the current, capped images.
    """
    for img in bpy.data.images:
        if img.size[0] == 0 or img.size[1] == 0:
            continue
        longest = max(img.size)
        if longest <= max_size:
            continue
        factor = max_size / float(longest)
        new_w = max(1, int(round(img.size[0] * factor)))
        new_h = max(1, int(round(img.size[1] * factor)))
        try:
            img.scale(new_w, new_h)
            try:
                img.pack()
            except Exception:
                pass
            print("[process] texture %s capped to %dx%d" % (img.name, new_w, new_h))
        except Exception as exc:
            print("[process] WARNING could not cap texture %s: %s" % (img.name, exc))


def export_glb(path, objects):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    bpy.ops.object.select_all(action="DESELECT")
    for obj in objects:
        obj.select_set(True)
    if objects:
        bpy.context.view_layer.objects.active = objects[0]
    kwargs = dict(filepath=os.path.abspath(path), export_format="GLB",
                  use_selection=True, export_apply=True, export_yup=True,
                  export_materials="EXPORT")
    try:
        bpy.ops.export_scene.gltf(**kwargs)
    except TypeError:
        # Older/newer exporter with a trimmed parameter set.
        bpy.ops.export_scene.gltf(filepath=os.path.abspath(path),
                                  export_format="GLB", use_selection=True)
    if not (os.path.isfile(path) and os.path.getsize(path) > 0):
        raise RuntimeError("glTF export produced no file: %s" % path)
    print("[process] exported %s (%.1f KB)" % (path, os.path.getsize(path) / 1024.0))


def decimated_copies(objects, ratio):
    """Duplicate objects with a Decimate modifier baked in; return copies.

    Originals are hidden (not deleted) so LOD2 can decimate from LOD0 again
    with its own ratio instead of compounding LOD1's error.
    """
    copies = []
    for obj in objects:
        if obj.type != "MESH":
            continue
        dup = obj.copy()
        dup.data = obj.data.copy()
        # Blender will suffix this (wheel_FL.001) while the original exists;
        # process_asset renames originals aside before exporting the copies
        # so named nodes keep their exact names in every LOD.
        dup.name = obj.name
        bpy.context.scene.collection.objects.link(dup)
        deps = bpy.context.evaluated_depsgraph_get()
        # Bake existing modifiers (bevel/subdiv) before decimating.
        evaluated = dup.evaluated_get(deps)
        baked = bpy.data.meshes.new_from_object(evaluated)
        old = dup.data
        dup.data = baked
        if old.users == 0:
            bpy.data.meshes.remove(old)
        dup.modifiers.clear()
        mesh = dup.data
        # Weld split vertices first: collapse decimation stalls far above
        # the target ratio on unwelded imported meshes.
        if ratio >= 0.999:
            copies.append(dup)
            continue
        bm = bmesh.new()
        bm.from_mesh(mesh)
        bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=0.001)
        bm.to_mesh(mesh)
        bm.free()
        mesh.validate(verbose=False, clean_customdata=False)
        mesh.calc_loop_triangles()
        tris = len(mesh.loop_triangles)
        if tris >= 8 and ratio < 0.999:
            mod = dup.modifiers.new("lod_decimate", "DECIMATE")
            mod.decimate_type = "COLLAPSE"
            mod.ratio = max(0.01, min(1.0, ratio))
            mod.use_collapse_triangulate = True
            deps = bpy.context.evaluated_depsgraph_get()
            evaluated = dup.evaluated_get(deps)
            decimated = bpy.data.meshes.new_from_object(evaluated)
            decimated.validate(verbose=False, clean_customdata=False)
            # Collapse can spike stray vertices far outside the original
            # bounds on thin meshes (bus door grew 8 m tall); delete any
            # vertex outside the pre-decimation bbox (+5 cm margin).
            if len(mesh.vertices) and len(decimated.vertices):
                lo = [min(v.co[i] for v in mesh.vertices) - 0.05
                      for i in range(3)]
                hi = [max(v.co[i] for v in mesh.vertices) + 0.05
                      for i in range(3)]
                bm = bmesh.new()
                bm.from_mesh(decimated)
                stray = [v for v in bm.verts
                         if any(v.co[i] < lo[i] or v.co[i] > hi[i]
                                for i in range(3))]
                if stray:
                    bmesh.ops.delete(bm, geom=stray, context="VERTS")
                # Loose verts survive decimation and fool grounding
                # (exporter drops them, shifting the real bbox).
                loose = [v for v in bm.verts if not v.link_faces]
                if loose:
                    bmesh.ops.delete(bm, geom=loose, context="VERTS")
                bm.to_mesh(decimated)
                decimated.validate(verbose=False, clean_customdata=False)
                bm.free()
            old = dup.data
            dup.data = decimated
            dup.modifiers.clear()
            if old.users == 0:
                bpy.data.meshes.remove(old)
        copies.append(dup)
    return copies


def remove_objects(objects):
    for obj in objects:
        data = obj.data if obj.type == "MESH" else None
        bpy.data.objects.remove(obj, do_unlink=True)
        if data is not None and data.users == 0:
            bpy.data.meshes.remove(data)


def render_preview(path):
    """1024x1024 3/4 view, Eevee, studio background, sun + fill, auto-framed."""
    scene = bpy.context.scene
    lo, hi = world_bbox()
    centre = (lo + hi) / 2.0
    radius = max((hi - lo).length / 2.0, 0.5)
    # Front is -Y in Blender, so view from front-right-above.
    direction = Vector((0.85, -1.0, 0.55)).normalized()
    fov = math.radians(40.0)
    distance = radius / math.tan(fov / 2.0) * 1.12

    cam_data = bpy.data.cameras.new("preview_camera")
    cam_data.lens = 50.0
    cam_data.clip_start = max(0.01, distance / 100.0)
    cam_data.clip_end = distance * 20.0
    cam = bpy.data.objects.new("preview_camera", cam_data)
    scene.collection.objects.link(cam)
    cam.location = centre + direction * distance
    look = (centre - cam.location).to_track_quat("-Z", "Y")
    cam.rotation_euler = look.to_euler()
    scene.camera = cam

    sun_data = bpy.data.lights.new("preview_sun", "SUN")
    sun_data.energy = 3.2
    sun_data.angle = math.radians(4.0)
    sun = bpy.data.objects.new("preview_sun", sun_data)
    scene.collection.objects.link(sun)
    sun.rotation_euler = (math.radians(52), math.radians(18), math.radians(-38))

    fill_data = bpy.data.lights.new("preview_fill", "AREA")
    fill_data.energy = 80.0 * radius * radius
    fill_data.shape = "DISK"
    fill_data.size = radius * 2.5
    fill = bpy.data.objects.new("preview_fill", fill_data)
    scene.collection.objects.link(fill)
    fill.location = centre + Vector((-radius * 2.2, -radius * 2.6, radius * 1.8))
    fill.rotation_euler = (centre - fill.location).to_track_quat("-Z", "Y").to_euler()

    world = bpy.data.worlds.new("preview_world")
    world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    if bg:
        bg.inputs[0].default_value = (0.72, 0.76, 0.80, 1.0)
        bg.inputs[1].default_value = 0.85
    scene.world = world

    # Eevee engine id changed in 4.2 (BLENDER_EEVEE -> BLENDER_EEVEE_NEXT).
    for engine in ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE"):
        try:
            scene.render.engine = engine
            break
        except Exception:
            continue
    scene.render.resolution_x = 1024
    scene.render.resolution_y = 1024
    scene.render.resolution_percentage = 100
    scene.render.film_transparent = False
    scene.render.image_settings.file_format = "PNG"
    scene.render.filepath = os.path.abspath(path)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    try:
        try:
            bpy.ops.render.render(write_still=True)
        except Exception as exc:  # Eevee needs OpenGL; CI runners are CPU-only
            print("[process] Eevee preview failed (%s); retrying Cycles CPU" % exc)
            scene.render.engine = "CYCLES"
            scene.cycles.samples = 16
            scene.cycles.device = "CPU"
            scene.cycles.use_denoising = False
            bpy.ops.render.render(write_still=True)
    finally:
        for obj in (cam, sun, fill):
            bpy.data.objects.remove(obj, do_unlink=True)
    if not (os.path.isfile(path) and os.path.getsize(path) > 0):
        raise RuntimeError("preview render produced no file: %s" % path)
    print("[process] preview %s" % path)


# --------------------------------------------------------------------------
# Per-asset driver
# --------------------------------------------------------------------------

def normalize_node_names(asset):
    """Rename source nodes to pipeline convention (wheel_FL, steering_wheel)."""
    renames = {"wheel_fl": "wheel_FL", "wheel_fr": "wheel_FR",
               "wheel_rl": "wheel_RL", "wheel_rr": "wheel_RR",
               "wheel_f": "wheel_F", "wheel_r": "wheel_R",
               "wheel_front_l": "wheel_FL", "wheel_front_r": "wheel_FR",
               "wheel_rear_l": "wheel_RL", "wheel_rear_r": "wheel_RR",
               "steering_wheel": "steering_wheel", "steeringwheel": "steering_wheel"}
    for k, v in (asset.get("node_renames") or {}).items():
        renames[str(k).lower()] = str(v)
    for obj in bpy.data.objects:
        target = renames.get(obj.name.strip().lower().replace(" ", "_"))
        if target and obj.name != target:
            obj.name = target

def process_asset(asset, sources_dir, out_dir):
    asset_id = str(asset.get("id") or "").strip()
    if not asset_id:
        raise ValueError("manifest asset without id: %r" % (asset,))
    clear_scene()
    origin = obtain_geometry(asset, sources_dir)
    normalize_node_names(asset)
    rotate_forward(asset)
    scale_to_target(asset)
    centre_and_ground()
    bake_transforms()
    # Re-centre after baking (bound_box based bbox can shift slightly).
    lo, hi = world_bbox()
    offset = Vector((-(lo.x + hi.x) / 2.0, -(lo.y + hi.y) / 2.0, -lo.z))
    if offset.length > 1e-6:
        shift = Matrix.Translation(offset)
        for obj in root_objects():
            obj.matrix_world = shift @ obj.matrix_world
        bpy.context.view_layer.update()
        bake_transforms()
    fix_normals_and_smoothing()

    objects = mesh_objects()
    base_tris = tri_count(objects)
    budgets = tri_budgets(asset)
    print("[process] %s (%s): %d objects, %d tris, budgets %s"
          % (asset_id, origin, len(objects), base_tris, budgets))
    if budgets[0] and base_tris > budgets[0]:
        print("[process] WARNING %s LOD0 %d tris exceeds budget %d; "
              "decimating LOD0 to budget" % (asset_id, base_tris, budgets[0]))

    asset_out = os.path.join(out_dir, asset_id)
    results = {}
    # Preview first, at full quality, before any decimation/texture caps.
    # Non-fatal: a preview failure must not lose the GLBs.
    try:
        render_preview(os.path.join(out_dir, "previews", asset_id + ".png"))
    except Exception as exc:
        print("[process] WARNING preview failed for %s: %s" % (asset_id, exc))

    for lod in range(3):
        cap_textures(TEXTURE_CAPS[lod])
        budget = budgets[lod] if lod < len(budgets) else None
        path = os.path.join(asset_out, "lod%d.glb" % lod)
        if True:
            # Always export baked copies: evaluated-mesh baking applies
            # armature/modifier transforms that direct export misses
            # (skinned source people exported unscaled at LOD0).
            ratio = (budget / float(base_tris)
                     if budget and base_tris > budget else 1.0)
            copies = decimated_copies(objects, ratio)
            # Collapse decimation can undershoot on many-small-mesh assets;
            # run a second, stronger pass until within budget (max 3).
            for _pass in range(3):
                current = tri_count(copies)
                if not budget or current <= budget * 1.02:
                    break
                stronger = decimated_copies(
                    copies, max(0.02, (budget * 0.92) / float(current)))
                remove_objects(copies)
                copies = stronger
            # Collapse has a per-mesh floor; many-small-mesh assets can
            # still bust the budget. Join copies into one mesh (material
            # slots preserved) and decimate that, unless required named
            # nodes (wheels/body parts) must stay separate.
            keep_names = {"wheel_FL", "wheel_FR", "wheel_RL", "wheel_RR",
                          "steering_wheel", "head", "torso", "arm_L",
                          "arm_R", "leg_L", "leg_R"}
            copy_names = [re.sub(r"\.\d+$", "", o.name) for o in objects]
            if (budget and tri_count(copies) > budget * 1.02 and len(copies) > 1
                    and not any(n.split(".")[0] in keep_names
                                for n in copy_names)):
                bpy.ops.object.select_all(action="DESELECT")
                for c in copies:
                    c.select_set(True)
                bpy.context.view_layer.objects.active = copies[0]
                bpy.ops.object.join()
                joined = bpy.context.view_layer.objects.active
                current = tri_count([joined])
                print("[process] %s lod%d: joined %d meshes (%d tris), "
                      "decimating to budget" % (asset_id, lod,
                                                len(copies), current))
                copies = decimated_copies(
                    [joined], max(0.02, (budget * 0.95) / float(current)))
                remove_objects([joined])
                copy_names = [asset_id]
            # Decimation can eat the lowest vertices; re-ground copies.
            # Use actual vertices: bound_box can be stale after decimation.
            deps = bpy.context.evaluated_depsgraph_get()
            pts = []
            for c in copies:
                ev = c.evaluated_get(deps)
                m = ev.to_mesh()
                pts.extend(ev.matrix_world @ v.co for v in m.vertices)
                ev.to_mesh_clear()
            lo = Vector((min(p.x for p in pts), min(p.y for p in pts),
                         min(p.z for p in pts)))
            hi = Vector((max(p.x for p in pts), max(p.y for p in pts),
                         max(p.z for p in pts)))
            shift = Matrix.Translation(
                Vector((-(lo.x + hi.x) / 2.0, -(lo.y + hi.y) / 2.0, -lo.z)))
            if shift.translation.length > 1e-6:
                for c in copies:
                    if c.parent is None:
                        c.matrix_world = shift @ c.matrix_world
                bpy.context.view_layer.update()
            original_names = [re.sub(r"\.\d+$", "", o.name) for o in objects]
            try:
                # Free the exact names (wheel_FL, steering_wheel, head, ...)
                # for the copies; originals get them back afterwards.
                for obj in objects:
                    obj.name = obj.name + "__lod_src"
                for copy, name in zip(copies, copy_names):
                    copy.name = name
                export_glb(path, copies)
                results[lod] = tri_count(copies)
            finally:
                remove_objects(copies)
                for obj, name in zip(objects, original_names):
                    obj.name = name
        print("[process] %s lod%d: %d tris (budget %s)"
              % (asset_id, lod, results[lod], budget))
    return results


def main(argv):
    import argparse
    parser = argparse.ArgumentParser(description="LIFEVERSE Blender asset pipeline")
    parser.add_argument("--manifest", default="manifest.json")
    parser.add_argument("--category", help="buildings|vehicles|people|props")
    parser.add_argument("--asset", help="single asset id (comma-separated allowed)")
    parser.add_argument("--all", action="store_true", help="process every asset")
    parser.add_argument("--out", default="dist")
    parser.add_argument("--sources", default="sources",
                        help="directory holding source models (default: sources/)")
    args = parser.parse_args(argv)

    manifest_path = os.path.abspath(args.manifest)
    if not os.path.isfile(manifest_path):
        print("[process] ERROR manifest not found: %s" % manifest_path)
        return 2
    # Relative --out/--sources resolve against the manifest's directory so CI
    # can invoke from anywhere.
    base_dir = os.path.dirname(manifest_path)
    out_dir = args.out if os.path.isabs(args.out) else os.path.join(base_dir, args.out)
    sources_dir = args.sources if os.path.isabs(args.sources) \
        else os.path.join(base_dir, args.sources)

    assets = load_manifest(manifest_path)
    chosen = select_assets(assets, args)
    if not chosen:
        print("[process] ERROR no assets selected")
        return 2
    print("[process] %d asset(s) selected; out=%s sources=%s"
          % (len(chosen), out_dir, sources_dir))

    failures = []
    for asset in chosen:
        asset_id = asset.get("id", "<no id>")
        try:
            process_asset(asset, sources_dir, out_dir)
            print("[process] OK %s" % asset_id)
        except Exception:
            failures.append(asset_id)
            print("[process] FAILED %s" % asset_id)
            traceback.print_exc()
    print("[process] summary: %d/%d succeeded%s"
          % (len(chosen) - len(failures), len(chosen),
             ("; failed: " + ", ".join(map(str, failures))) if failures else ""))
    return 1 if failures else 0


if __name__ == "__main__":
    _argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    sys.exit(main(_argv))
