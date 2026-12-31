#!/usr/bin/env python3
"""LIFEVERSE detailed procedural HD asset builders (Blender 4.x, headless bpy).

Fallback geometry for all 30 LIFEVERSE assets when no licensed source model
exists in sources/. These are NOT dummy boxes: curved/bevelled vehicle bodies
from extruded side profiles, glazed buildings with mullions/parapets/AC units/
signboards, A-pose people with named body parts and clothing, branched tree
with leaf cards, stocked shelves, etc.

Coordinate convention (Blender scene space):
    X = right, Y = back (asset FRONT faces -Y), Z = up, ground plane Z=0.
The glTF exporter (export_yup=True) maps this to glTF space as
    (x, y, z)_blender -> (x, z, -y)_gltf
so the exported GLB has Y-up, min Y = 0 and front facing +Z, as required.

Materials are Principled PBR. If Poly Haven texture sets exist under
sources/textures/ (see fetch_sources.py) they are wired in (diffuse /
roughness / normal); otherwise a subtle procedural noise variation + bump is
generated with shader nodes so surfaces never look flat-shaded CG plastic.

Public API:
    build_asset(asset_id) -> bpy.types.Collection
        Accepts canonical ids ("vehicle_sedan"), numbered ids
        ("08_vehicle_sedan", "08", 8) and loose slugs ("sedan", "glass tower").
CLI (inside Blender):
    blender --background --python scripts/build_procedural_hd.py -- \
        --asset vehicle_sedan [--save out.blend] [--export out.glb]
"""
import math
import os
import re
import sys

import bmesh
import bpy
from mathutils import Matrix, Vector

# --------------------------------------------------------------------------
# Canonical asset registry: (number, canonical id, category)
# --------------------------------------------------------------------------
ASSETS = [
    (1, "building_glass_tower", "buildings"),
    (2, "building_plaza", "buildings"),
    (3, "building_supermarket", "buildings"),
    (4, "building_bank", "buildings"),
    (5, "building_apartments", "buildings"),
    (6, "building_hospital", "buildings"),
    (7, "building_petrol_pump", "buildings"),
    (8, "vehicle_sedan", "vehicles"),
    (9, "vehicle_hatchback", "vehicles"),
    (10, "vehicle_suv", "vehicles"),
    (11, "vehicle_rickshaw", "vehicles"),
    (12, "vehicle_motorcycle_125", "vehicles"),
    (13, "vehicle_pickup", "vehicles"),
    (14, "vehicle_bus", "vehicles"),
    (15, "person_man_shalwar_kameez", "people"),
    (16, "person_woman_abaya", "people"),
    (17, "person_office_man", "people"),
    (18, "person_cashier", "people"),
    (19, "person_police", "people"),
    (20, "person_doctor", "people"),
    (21, "prop_tree", "props"),
    (22, "prop_street_lamp", "props"),
    (23, "prop_traffic_light", "props"),
    (24, "prop_bus_stop", "props"),
    (25, "prop_bench_planter", "props"),
    (26, "prop_mart_shelf", "props"),
    (27, "prop_fridge_wall", "props"),
    (28, "prop_checkout_counter", "props"),
    (29, "prop_cafe_set", "props"),
    (30, "prop_office_desk", "props"),
]
_BY_NUMBER = {n: cid for n, cid, _ in ASSETS}
_CATEGORY = {cid: cat for _, cid, cat in ASSETS}

# Loose keyword -> canonical id, for manifest ids that differ from ours.
_KEYWORDS = [
    ("glass_tower", 1), ("tower", 1), ("plaza", 2), ("supermarket", 3),
    ("super_mart", 3), ("mart_building", 3), ("bank", 4), ("apartment", 5),
    ("residential", 5), ("hospital", 6), ("petrol", 7), ("fuel", 7),
    ("sedan", 8), ("hatchback", 9), ("suv", 10), ("rickshaw", 11),
    ("motorcycle", 12), ("motorbike", 12), ("pickup", 13), ("bus_vehicle", 14),
    ("vehicle_bus", 14), ("shalwar", 15), ("abaya", 16), ("office_man", 17),
    ("office_worker", 17), ("cashier", 18), ("police", 19), ("doctor", 20),
    ("tree", 21), ("street_lamp", 22), ("lamp", 22), ("traffic", 23),
    ("bus_stop", 24), ("bench", 25), ("planter", 25), ("mart_shelf", 26),
    ("shelf", 26), ("fridge", 27), ("checkout", 28), ("cafe", 29),
    ("office_desk", 30), ("desk", 30),
]


def resolve_asset_id(asset_id):
    """Map any reasonable manifest id to a canonical builder id, or None."""
    if isinstance(asset_id, int):
        return _BY_NUMBER.get(asset_id)
    s = str(asset_id).strip().lower().replace("-", "_").replace(" ", "_")
    if s in _CATEGORY:
        return s
    m = re.match(r"^(?:asset_?)?0*(\d{1,2})(?:_|$)", s)
    if m and int(m.group(1)) in _BY_NUMBER:
        # A leading number is authoritative only if the rest does not
        # clearly name a different asset.
        rest = s[m.end():]
        for kw, num in _KEYWORDS:
            if kw in rest and num != int(m.group(1)):
                return _BY_NUMBER[num]
        return _BY_NUMBER[int(m.group(1))]
    if s.isdigit():
        return _BY_NUMBER.get(int(s))
    for kw, num in _KEYWORDS:
        if kw in s:
            return _BY_NUMBER[num]
    return None


def category_of(asset_id):
    cid = resolve_asset_id(asset_id)
    return _CATEGORY.get(cid) if cid else None


# --------------------------------------------------------------------------
# Texture lookup (Poly Haven sets fetched into sources/textures/)
# --------------------------------------------------------------------------
def _texture_dirs():
    dirs = []
    env = os.environ.get("LIFEVERSE_TEXTURES_DIR")
    if env:
        dirs.append(env)
    here = os.path.dirname(os.path.abspath(__file__)) if "__file__" in globals() else os.getcwd()
    dirs += [
        os.path.join(os.getcwd(), "sources", "textures"),
        os.path.join(os.path.dirname(here), "sources", "textures"),
        os.path.join(here, "sources", "textures"),
    ]
    return [d for d in dirs if os.path.isdir(d)]


_TEX_INDEX = None


def _texture_index():
    """basename(lower) -> full path, for every image under sources/textures/."""
    global _TEX_INDEX
    if _TEX_INDEX is None:
        _TEX_INDEX = {}
        for root in _texture_dirs():
            for dirpath, _dirs, files in os.walk(root):
                for fn in files:
                    if fn.lower().endswith((".jpg", ".jpeg", ".png", ".exr")):
                        _TEX_INDEX.setdefault(fn.lower(), os.path.join(dirpath, fn))
    return _TEX_INDEX


# Material name fragment -> preferred Poly Haven set name fragments.
_TEX_HINTS = {
    "concrete": ("concrete",), "plaster": ("plaster", "concrete"),
    "brick": ("brick",), "asphalt": ("asphalt",), "paving": ("paving", "cobblestone", "concrete"),
    "wood": ("wood", "planks"), "marble": ("marble",), "tile": ("tile",),
    "metal": ("metal",), "rust": ("rust", "metal"), "fabric": ("fabric",),
    "leather": ("leather",), "grass": ("grass",), "bark": ("bark", "wood"),
}


def _find_texture_maps(mat_name):
    """Return {'diffuse': path, 'rough': path, 'normal': path} or {}."""
    hints = []
    for frag, names in _TEX_HINTS.items():
        if frag in mat_name:
            hints.extend(names)
    if not hints:
        return {}
    index = _texture_index()
    if not index:
        return {}
    maps = {}
    for path in index.values():
        base = os.path.basename(path).lower()
        if not any(h in base for h in hints):
            continue
        if any(k in base for k in ("diff", "albedo", "color", "basecolor")):
            maps.setdefault("diffuse", path)
        elif "rough" in base:
            maps.setdefault("rough", path)
        elif any(k in base for k in ("nor_gl", "normal", "_nor")):
            maps.setdefault("normal", path)
    # Only use a set when we at least have a diffuse map.
    return maps if "diffuse" in maps else {}


# --------------------------------------------------------------------------
# Materials
# --------------------------------------------------------------------------
_MAT_CACHE = {}


def mat(name, color, roughness=0.7, metallic=0.0, emission=None,
        emission_strength=1.0, alpha=1.0, textured=True):
    """Principled PBR material, cached by name. color is linear-ish sRGB tuple."""
    if name in _MAT_CACHE:
        return _MAT_CACHE[name]
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    if alpha < 1.0:
        # Blender 4.x: blend_method removed in 4.2 in favour of surface_render_method.
        for attr, val in (("blend_method", "BLEND"), ("surface_render_method", "BLENDED")):
            try:
                setattr(m, attr, val)
            except Exception:
                pass
        m.diffuse_color = (*color[:3], alpha)
    nt = m.node_tree
    bsdf = nt.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (*color[:3], 1.0)
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Metallic"].default_value = metallic
    if "Alpha" in bsdf.inputs:
        bsdf.inputs["Alpha"].default_value = alpha
    if emission is not None:
        # 4.0 renamed "Emission" -> "Emission Color".
        for sock in ("Emission Color", "Emission"):
            if sock in bsdf.inputs:
                bsdf.inputs[sock].default_value = (*emission[:3], 1.0)
                break
        if "Emission Strength" in bsdf.inputs:
            bsdf.inputs["Emission Strength"].default_value = emission_strength

    maps = _find_texture_maps(name.lower()) if textured else {}
    tex_coord = nt.nodes.new("ShaderNodeTexCoord")
    mapping = nt.nodes.new("ShaderNodeMapping")
    mapping.inputs["Scale"].default_value = (1.0, 1.0, 1.0)
    nt.links.new(tex_coord.outputs["Object"], mapping.inputs["Vector"])
    if maps:
        def _img(path, colorspace):
            node = nt.nodes.new("ShaderNodeTexImage")
            img = bpy.data.images.load(path, check_existing=True)
            try:
                img.colorspace_settings.name = colorspace
            except Exception:
                pass
            node.image = img
            node.projection = "BOX"
            node.projection_blend = 0.3
            nt.links.new(mapping.outputs["Vector"], node.inputs["Vector"])
            return node
        diff = _img(maps["diffuse"], "sRGB")
        # Tint the photo texture toward the requested colour so one concrete
        # set can serve several facade colours.
        mix = nt.nodes.new("ShaderNodeMixRGB")
        mix.blend_type = "MULTIPLY"
        mix.inputs["Fac"].default_value = 0.85
        mix.inputs["Color1"].default_value = (*color[:3], 1.0)
        nt.links.new(diff.outputs["Color"], mix.inputs["Color2"])
        nt.links.new(mix.outputs["Color"], bsdf.inputs["Base Color"])
        if "rough" in maps:
            rough = _img(maps["rough"], "Non-Color")
            nt.links.new(rough.outputs["Color"], bsdf.inputs["Roughness"])
        if "normal" in maps:
            nor = _img(maps["normal"], "Non-Color")
            nmap = nt.nodes.new("ShaderNodeNormalMap")
            nt.links.new(nor.outputs["Color"], nmap.inputs["Color"])
            nt.links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])
    elif roughness > 0.25 and metallic < 0.5:
        # Procedural variation: large-scale noise darkening + fine bump.
        noise = nt.nodes.new("ShaderNodeTexNoise")
        noise.inputs["Scale"].default_value = 2.5
        noise.inputs["Detail"].default_value = 4.0
        noise.inputs["Roughness"].default_value = 0.7
        nt.links.new(mapping.outputs["Vector"], noise.inputs["Vector"])
        ramp = nt.nodes.new("ShaderNodeValToRGB")
        ramp.color_ramp.elements[0].position = 0.35
        ramp.color_ramp.elements[0].color = (0.82, 0.82, 0.82, 1.0)
        ramp.color_ramp.elements[1].position = 0.75
        ramp.color_ramp.elements[1].color = (1.05, 1.05, 1.05, 1.0)
        nt.links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
        mix = nt.nodes.new("ShaderNodeMixRGB")
        mix.blend_type = "MULTIPLY"
        mix.inputs["Fac"].default_value = 1.0
        mix.inputs["Color1"].default_value = (*color[:3], 1.0)
        nt.links.new(ramp.outputs["Color"], mix.inputs["Color2"])
        nt.links.new(mix.outputs["Color"], bsdf.inputs["Base Color"])
        bump = nt.nodes.new("ShaderNodeBump")
        bump.inputs["Strength"].default_value = 0.15
        bump.inputs["Distance"].default_value = 0.02
        nt.links.new(noise.outputs["Fac"], bump.inputs["Height"])
        nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    _MAT_CACHE[name] = m
    return m


# Shared palette -------------------------------------------------------------
def M():
    """Frequently used materials (built lazily, cached)."""
    return {
        "glass": mat("glass_blue", (0.10, 0.22, 0.32), 0.08, 0.9, alpha=0.55, textured=False),
        "glass_dark": mat("glass_dark", (0.04, 0.07, 0.10), 0.05, 0.9, alpha=0.72, textured=False),
        "glass_clear": mat("glass_clear", (0.75, 0.85, 0.88), 0.05, 0.0, alpha=0.28, textured=False),
        "alu": mat("metal_aluminium", (0.62, 0.64, 0.66), 0.35, 0.9),
        "steel": mat("metal_steel_dark", (0.25, 0.26, 0.28), 0.4, 0.85),
        "chrome": mat("metal_chrome", (0.85, 0.87, 0.88), 0.12, 1.0, textured=False),
        "black_plastic": mat("plastic_black", (0.03, 0.03, 0.035), 0.6, 0.0),
        "rubber": mat("rubber_tyre", (0.015, 0.015, 0.017), 0.95, 0.0),
        "white": mat("paint_white", (0.92, 0.92, 0.90), 0.5, 0.0),
        "concrete": mat("concrete_light", (0.62, 0.60, 0.56), 0.9, 0.0),
        "concrete_dark": mat("concrete_dark", (0.38, 0.37, 0.35), 0.92, 0.0),
        "paving": mat("paving_grey", (0.45, 0.44, 0.42), 0.95, 0.0),
        "asphalt": mat("asphalt_dark", (0.08, 0.08, 0.085), 0.98, 0.0),
        "red": mat("paint_red", (0.55, 0.05, 0.04), 0.35, 0.1),
        "green": mat("paint_green", (0.03, 0.30, 0.12), 0.4, 0.1),
        "blue": mat("paint_blue", (0.04, 0.16, 0.45), 0.35, 0.1),
        "yellow": mat("paint_yellow", (0.85, 0.62, 0.05), 0.45, 0.0),
        "wood": mat("wood_warm", (0.42, 0.27, 0.15), 0.75, 0.0),
        "wood_dark": mat("wood_dark", (0.25, 0.15, 0.08), 0.8, 0.0),
        "skin": mat("skin_tone", (0.55, 0.36, 0.24), 0.65, 0.0, textured=False),
        "hair": mat("hair_black", (0.02, 0.015, 0.012), 0.55, 0.0, textured=False),
        "leaf": mat("leaf_green", (0.08, 0.32, 0.08), 0.9, 0.0),
        "leaf_light": mat("leaf_light_green", (0.16, 0.45, 0.12), 0.9, 0.0),
        "bark": mat("bark_brown", (0.23, 0.15, 0.09), 0.95, 0.0),
        "lamp_on": mat("lamp_emissive", (1.0, 0.9, 0.7), 0.4, 0.0,
                       emission=(1.0, 0.85, 0.55), emission_strength=2.5, textured=False),
        "headlight": mat("headlight_lens", (0.9, 0.95, 1.0), 0.15, 0.2,
                         emission=(0.9, 0.95, 1.0), emission_strength=0.6, textured=False),
        "taillight": mat("taillight_red", (0.6, 0.02, 0.02), 0.2, 0.0,
                         emission=(0.8, 0.02, 0.02), emission_strength=0.8, textured=False),
    }


# --------------------------------------------------------------------------
# Primitive helpers. Every helper links into the active build collection.
# --------------------------------------------------------------------------
_COL = None  # collection currently being built


def _link(obj):
    (_COL or bpy.context.scene.collection).objects.link(obj)
    return obj


def _finish(obj, material=None, bevel=0.0, smooth=False, subdiv=0):
    if material is not None and obj.type == "MESH":
        obj.data.materials.append(material)
    if bevel > 0 and obj.type == "MESH":
        mod = obj.modifiers.new("bevel", "BEVEL")
        mod.width = bevel
        mod.segments = 2
        mod.limit_method = "ANGLE"
    if subdiv > 0 and obj.type == "MESH":
        mod = obj.modifiers.new("subdiv", "SUBSURF")
        mod.levels = subdiv
        mod.render_levels = subdiv
    if smooth and obj.type == "MESH":
        for p in obj.data.polygons:
            p.use_smooth = True
    return obj


def box(name, loc, dims, material, bevel=0.0, rot=(0, 0, 0)):
    # Build via bmesh rather than primitive_cube_add + obj.dimensions:
    # setting .dimensions on a rotated object distorts it, and the operator
    # links into the active collection instead of the build collection.
    bm = bmesh.new()
    ret = bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.transform(bm, matrix=Matrix.Diagonal((dims[0], dims[1], dims[2], 1.0)),
                        verts=ret["verts"])
    # Simple box UVs so photo textures have something to map onto.
    uv_layer = bm.loops.layers.uv.verify()
    for face in bm.faces:
        for loop in face.loops:
            loop[uv_layer].uv = (loop.vert.co.x + 0.5, loop.vert.co.y + 0.5)
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    _link(obj)
    obj.location = loc
    obj.rotation_euler = rot
    return _finish(obj, material, bevel=min(bevel, min(dims) * 0.45) if bevel else 0.0)


def cyl(name, loc, radius, depth, material, rot=(0, 0, 0), vertices=24,
        radius2=None, bevel=0.0):
    if radius2 is None:
        bpy.ops.mesh.primitive_cylinder_add(vertices=vertices, radius=radius,
                                            depth=depth, location=loc, rotation=rot)
    else:
        bpy.ops.mesh.primitive_cone_add(vertices=vertices, radius1=radius,
                                        radius2=radius2, depth=depth,
                                        location=loc, rotation=rot)
    obj = bpy.context.active_object
    obj.name = name
    for col in list(obj.users_collection):
        col.objects.unlink(obj)
    _link(obj)
    return _finish(obj, material, bevel=bevel, smooth=True)


def sphere(name, loc, scale, material, segments=24, rings=16, rot=(0, 0, 0)):
    bpy.ops.mesh.primitive_uv_sphere_add(segments=segments, ring_count=rings,
                                         radius=1.0, location=loc, rotation=rot)
    obj = bpy.context.active_object
    obj.name = name
    obj.scale = scale
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    for col in list(obj.users_collection):
        col.objects.unlink(obj)
    _link(obj)
    return _finish(obj, material, smooth=True)


def torus(name, loc, major, minor, material, rot=(0, 0, 0), major_seg=28, minor_seg=10):
    bpy.ops.mesh.primitive_torus_add(major_segments=major_seg, minor_segments=minor_seg,
                                     major_radius=major, minor_radius=minor,
                                     location=loc, rotation=rot)
    obj = bpy.context.active_object
    obj.name = name
    for col in list(obj.users_collection):
        col.objects.unlink(obj)
    _link(obj)
    return _finish(obj, material, smooth=True)


def tube(name, p1, p2, radius, material, vertices=12, radius2=None):
    """Cylinder/cone stretched between two points (branches, frame, rails)."""
    a, b = Vector(p1), Vector(p2)
    mid = (a + b) / 2
    direction = b - a
    length = direction.length
    if length < 1e-6:
        return None
    rot = direction.to_track_quat("Z", "Y").to_euler()
    return cyl(name, tuple(mid), radius, length, material, rot=tuple(rot),
               vertices=vertices, radius2=radius2)


def merged_boxes(name, items, material, bevel=0.0):
    """One mesh from many (loc, dims) or (loc, dims, rot_z) boxes.

    Used for window grids, mullions, shelf products, balusters etc. so object
    count (and therefore decimate/export cost in CI) stays low.
    """
    bm = bmesh.new()
    for item in items:
        loc, dims = item[0], item[1]
        rot_z = item[2] if len(item) > 2 else 0.0
        ret = bmesh.ops.create_cube(bm, size=1.0)
        mtx = (Matrix.Translation(loc)
               @ Matrix.Rotation(rot_z, 4, "Z")
               @ Matrix.Diagonal((dims[0], dims[1], dims[2], 1.0)))
        bmesh.ops.transform(bm, matrix=mtx, verts=ret["verts"])
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    _link(obj)
    return _finish(obj, material, bevel=bevel)


def merged_cones(name, items, material, segments=12):
    """One mesh from many (loc, radius, height) upright cones/cylinders."""
    bm = bmesh.new()
    for loc, radius, height in items:
        ret = bmesh.ops.create_cone(bm, segments=segments, radius1=radius,
                                    radius2=radius * 0.82, depth=height)
        bmesh.ops.transform(bm, matrix=Matrix.Translation(loc), verts=ret["verts"])
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    _link(obj)
    return _finish(obj, material, smooth=True)


def extrude_profile(name, profile_yz, width, material, bevel=0.03, x_offset=0.0):
    """Extrude a side profile [(y, z), ...] across X. Vehicle bodies/cabins.

    Profile must be a simple (non self-intersecting) loop, ordered either way.
    Caps are ngons; the bevel modifier rounds the shoulder edges, which is
    what stops the result reading as a slab-sided box.
    """
    n = len(profile_yz)
    hw = width / 2.0
    verts = ([(x_offset - hw, y, z) for y, z in profile_yz]
             + [(x_offset + hw, y, z) for y, z in profile_yz])
    faces = [tuple(range(n - 1, -1, -1)), tuple(range(n, 2 * n))]
    for i in range(n):
        j = (i + 1) % n
        faces.append((i, j, n + j, n + i))
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    # Fix winding so normals point outward regardless of profile order.
    bm = bmesh.new()
    bm.from_mesh(mesh)
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    _link(obj)
    return _finish(obj, material, bevel=bevel, smooth=True)


def sign_text(name, text, loc, size, material, rot=(math.radians(90), 0, 0),
              extrude=0.04, align="CENTER"):
    """Generic signboard lettering as a converted mesh (exports cleanly)."""
    curve = bpy.data.curves.new(name, "FONT")
    curve.body = text
    curve.size = size
    curve.extrude = extrude
    curve.bevel_depth = min(0.008, size * 0.02)
    curve.align_x = align
    curve.align_y = "CENTER"
    obj = bpy.data.objects.new(name, curve)
    _link(obj)
    obj.location = loc
    obj.rotation_euler = rot
    bpy.context.view_layer.update()
    # Convert to mesh via the depsgraph (no operator context juggling).
    deps = bpy.context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(deps)
    mesh = bpy.data.meshes.new_from_object(evaluated)
    mesh_obj = bpy.data.objects.new(name, mesh)
    _link(mesh_obj)
    mesh_obj.matrix_world = obj.matrix_world.copy()
    bpy.data.objects.remove(obj, do_unlink=True)
    if material is not None:
        mesh.materials.append(material)
    return mesh_obj


def join_objects(objs, name):
    """Join mesh objects into one named object (materials preserved).

    Modifiers are baked through the depsgraph first so bevels survive.
    """
    objs = [o for o in objs if o is not None and o.type == "MESH"]
    if not objs:
        return None
    if len(objs) == 1:
        objs[0].name = name
        return objs[0]
    deps = bpy.context.evaluated_depsgraph_get()
    baked = []
    for o in objs:
        ev = o.evaluated_get(deps)
        mesh = bpy.data.meshes.new_from_object(ev)
        new = bpy.data.objects.new(o.name, mesh)
        _link(new)
        new.matrix_world = o.matrix_world.copy()
        baked.append(new)
    for o in objs:
        bpy.data.objects.remove(o, do_unlink=True)
    bpy.ops.object.select_all(action="DESELECT")
    for o in baked:
        o.select_set(True)
    bpy.context.view_layer.objects.active = baked[0]
    bpy.ops.object.join()
    joined = bpy.context.active_object
    joined.name = name
    return joined


def window_grid(prefix, origin, cols, rows, cell_w, cell_h, gap_x, gap_z,
                depth, material, axis="front", fixed=None):
    """Merged glazing panes on a facade.

    axis 'front': panes face -Y at y=fixed, spread over X/Z from origin(x,z).
    axis 'side':  panes face +/-X at x=fixed, spread over Y/Z from origin(y,z).
    """
    items = []
    for r in range(rows):
        for c in range(cols):
            a = origin[0] + c * (cell_w + gap_x) + cell_w / 2
            z = origin[1] + r * (cell_h + gap_z) + cell_h / 2
            if axis == "front":
                items.append(((a, fixed, z), (cell_w, depth, cell_h)))
            else:
                items.append(((fixed, a, z), (depth, cell_w, cell_h)))
    return merged_boxes(prefix, items, material)


def ac_units(prefix, positions, material, grille_mat):
    """Outdoor AC condenser boxes with fan grille discs."""
    bodies, fans = [], []
    for (x, y, z) in positions:
        bodies.append(((x, y, z), (0.85, 0.32, 0.62)))
        fans.append(((x, y - 0.17, z), (0.5, 0.02, 0.5)))
    merged_boxes(prefix + "_ac_bodies", bodies, material, bevel=0.02)
    merged_boxes(prefix + "_ac_fans", fans, grille_mat)


def parapet(prefix, width, depth, z_base, height, thickness, material, y_center=0.0):
    items = [
        ((0, y_center - depth / 2 + thickness / 2, z_base + height / 2),
         (width, thickness, height)),
        ((0, y_center + depth / 2 - thickness / 2, z_base + height / 2),
         (width, thickness, height)),
        ((-width / 2 + thickness / 2, y_center, z_base + height / 2),
         (thickness, depth, height)),
        ((width / 2 - thickness / 2, y_center, z_base + height / 2),
         (thickness, depth, height)),
    ]
    return merged_boxes(prefix + "_parapet", items, material)


# --------------------------------------------------------------------------
# Buildings 01-07. Front facade faces -Y. Dimensions in metres.
# --------------------------------------------------------------------------
def build_building_glass_tower():
    m = M()
    W, D, H = 18.0, 18.0, 54.0
    floors = 14
    fh = H / floors
    box("tower_podium", (0, 0, 0.4), (W + 4, D + 4, 0.8), m["paving"])
    # Curtain-wall core behind the glazing so gaps never show hollow shell.
    box("tower_core", (0, 0, H / 2 + 0.8), (W - 0.6, D - 0.6, H),
        mat("concrete_core_dark", (0.16, 0.17, 0.19), 0.9))
    glass = mat("glass_curtain_teal", (0.08, 0.30, 0.36), 0.06, 0.9, alpha=0.62, textured=False)
    cols = 8
    cell_w = (W - 1.2) / cols - 0.18
    for axis, fixed, origin_x in (("front", -D / 2, -W / 2 + 0.6),
                                  ("front", D / 2, -W / 2 + 0.6),
                                  ("side", -W / 2, -D / 2 + 0.6),
                                  ("side", W / 2, -D / 2 + 0.6)):
        window_grid("tower_glazing", (origin_x, 1.1), cols, floors,
                    cell_w, fh - 0.55, 0.18, 0.55, 0.08, glass,
                    axis=axis, fixed=fixed)
    # Floor slab bands + corner fins give the tower its rhythm/silhouette.
    bands = [((0, 0, 0.8 + i * fh), (W + 0.25, D + 0.25, 0.32)) for i in range(floors + 1)]
    merged_boxes("tower_slab_bands", bands, m["alu"])
    fins = [((sx * (W / 2 + 0.1), sy * (D / 2 + 0.1), H / 2 + 0.8), (0.45, 0.45, H))
            for sx in (-1, 1) for sy in (-1, 1)]
    merged_boxes("tower_corner_fins", fins, m["steel"])
    # Entrance: recessed glass doors, canopy on slim columns, steps.
    box("tower_entrance_glass", (0, -D / 2 - 0.05, 2.2), (7.0, 0.15, 4.4), m["glass_dark"])
    merged_boxes("tower_door_mullions",
                 [((x, -D / 2 - 0.14, 2.2), (0.09, 0.06, 4.4)) for x in (-2.6, -0.9, 0.9, 2.6)],
                 m["chrome"])
    box("tower_canopy", (0, -D / 2 - 1.6, 4.7), (9.0, 3.4, 0.28), m["steel"], bevel=0.06)
    for sx in (-4.0, 4.0):
        cyl("tower_canopy_column", (sx, -D / 2 - 3.0, 2.3), 0.09, 4.6, m["chrome"], vertices=16)
    for i in range(3):
        box("tower_step", (0, -D / 2 - 3.4 - i * 0.35, 0.12 + (2 - i) * 0.14),
            (8.0, 0.4, 0.24), m["concrete"])
    # Roof: parapet, plant room, water tank, antenna mast, helipad ring.
    parapet("tower", W, D, H + 0.8, 1.1, 0.3, m["concrete"])
    box("tower_roof_slab", (0, 0, H + 0.85), (W, D, 0.2), m["concrete_dark"])
    box("tower_plant_room", (-4.5, 4.0, H + 2.2), (6.0, 5.0, 2.6),
        mat("plaster_grey", (0.55, 0.55, 0.53), 0.9), bevel=0.05)
    cyl("tower_water_tank", (5.0, 4.5, H + 2.3), 1.6, 2.8, m["black_plastic"], vertices=24)
    cyl("tower_antenna", (5.0, -5.0, H + 5.0), 0.06, 8.0, m["steel"], vertices=8)
    sphere("tower_beacon", (5.0, -5.0, H + 9.1), (0.16, 0.16, 0.16),
           mat("beacon_red", (0.7, 0.03, 0.03), 0.3, emission=(1, 0.05, 0.05),
               emission_strength=2.0, textured=False), segments=12, rings=8)
    torus("tower_helipad_ring", (0, -1.0, H + 0.98), 3.4, 0.09, m["yellow"],
          major_seg=40, minor_seg=6)
    sign_text("tower_sign", "TOWER", (0, -D / 2 - 0.35, H - 1.6), 1.7,
              mat("sign_white_lit", (0.95, 0.95, 0.95), 0.4,
                  emission=(1, 1, 1), emission_strength=0.7, textured=False))


def _shopfront(prefix, width, y_face, height=3.6, sign=None, sign_mat=None,
               shutter=False):
    """Ground-floor retail frontage: glazing, mullions, fascia sign band."""
    m = M()
    if shutter:
        slats = [((0, y_face, 0.35 + i * 0.32), (width, 0.08, 0.24))
                 for i in range(int(height / 0.32))]
        merged_boxes(prefix + "_shutter", slats, m["alu"])
    else:
        box(prefix + "_shop_glass", (0, y_face, height / 2), (width, 0.1, height),
            m["glass_dark"])
        n = max(2, int(width / 1.6))
        merged_boxes(prefix + "_shop_mullions",
                     [((-width / 2 + width * i / n, y_face - 0.07, height / 2),
                       (0.09, 0.06, height)) for i in range(n + 1)], m["alu"])
        box(prefix + "_shop_door", (0, y_face - 0.06, 1.15), (1.5, 0.08, 2.3),
            m["glass_clear"])
    box(prefix + "_fascia", (0, y_face - 0.18, height + 0.55),
        (width + 0.6, 0.35, 1.1), sign_mat or m["blue"], bevel=0.04)
    if sign:
        sign_text(prefix + "_sign", sign, (0, y_face - 0.42, height + 0.55),
                  0.72, m["white"])


def build_building_plaza():
    """4-storey commercial plaza: shops below, offices above, arcade."""
    m = M()
    W, D, H = 26.0, 15.0, 15.5
    wall = mat("plaster_sand", (0.78, 0.68, 0.52), 0.9)
    box("plaza_podium", (0, 0, 0.25), (W + 3, D + 3, 0.5), m["paving"])
    box("plaza_block", (0, 0.8, H / 2 + 0.5), (W, D - 1.6, H), wall)
    # Arcade columns carrying the upper floors over the shopfronts.
    for i in range(9):
        x = -W / 2 + 1.2 + i * (W - 2.4) / 8
        cyl("plaza_arcade_column", (x, -D / 2 + 0.5, 2.6), 0.32, 4.7,
            mat("marble_column", (0.85, 0.83, 0.78), 0.35), vertices=18)
    box("plaza_arcade_beam", (0, -D / 2 + 0.5, 5.15), (W, 0.7, 0.55), wall)
    _shopfront("plaza_shop_a", 7.5, -D / 2 + 1.55, 4.2, "MOBILES",
               mat("fascia_teal", (0.02, 0.35, 0.38), 0.5))
    # Offset side shops so the frontage reads as separate units.
    for label, x, txt, col in (("b", -8.6, "PHARMACY", (0.05, 0.45, 0.2)),
                               ("c", 8.6, "BAKERY", (0.6, 0.25, 0.05))):
        box(f"plaza_shop_{label}_glass", (x, -D / 2 + 1.55, 2.1), (6.4, 0.1, 4.2),
            m["glass_dark"])
        box(f"plaza_shop_{label}_fascia", (x, -D / 2 + 1.35, 4.75), (6.8, 0.35, 1.0),
            mat(f"fascia_{label}", col, 0.5), bevel=0.04)
        sign_text(f"plaza_shop_{label}_sign", txt, (x, -D / 2 + 1.12, 4.75), 0.62, m["white"])
    # Upper office floors: punched windows with sun-shade ledges.
    for floor in range(3):
        z0 = 6.0 + floor * 3.1
        window_grid("plaza_windows", (-W / 2 + 1.4, z0), 10, 1, 1.7, 1.9, 0.62, 0,
                    0.1, m["glass"], axis="front", fixed=-D / 2 + 0.75)
        ledges = [((-W / 2 + 2.25 + i * 2.32, -D / 2 + 0.55, z0 - 0.08),
                   (1.95, 0.4, 0.12)) for i in range(10)]
        merged_boxes("plaza_window_ledges", ledges, m["concrete"])
        window_grid("plaza_side_windows", (-D / 2 + 2.2, z0), 5, 1, 1.7, 1.9,
                    0.7, 0, 0.1, m["glass"], axis="side", fixed=W / 2 + 0.02)
    ac_units("plaza", [(-9 + i * 4.5, -D / 2 + 0.45, 8.6) for i in range(5)],
             m["white"], m["steel"])
    parapet("plaza", W, D - 1.6, H + 0.5, 0.9, 0.3, wall, y_center=0.8)
    box("plaza_roof_room", (6.5, 3.5, H + 1.7), (5.0, 4.0, 2.4), wall, bevel=0.05)
    cyl("plaza_tank", (-7.5, 3.5, H + 1.9), 1.4, 2.6, m["black_plastic"], vertices=20)
    sign_text("plaza_sign", "CITY PLAZA", (0, -D / 2 + 0.35, H - 0.6), 1.15,
              mat("sign_red_lit", (0.75, 0.06, 0.05), 0.4, emission=(0.9, 0.08, 0.05),
                  emission_strength=0.8, textured=False))


def build_building_supermarket():
    m = M()
    W, D, H = 30.0, 22.0, 7.5
    wall = mat("plaster_cream", (0.86, 0.82, 0.72), 0.85)
    box("mart_slab", (0, 0, 0.2), (W + 6, D + 8, 0.4), m["asphalt"])
    # Parking bay lines in front.
    merged_boxes("mart_parking_lines",
                 [((-12 + i * 3.0, -D / 2 - 5.5, 0.42), (0.14, 5.0, 0.02))
                  for i in range(9)], m["white"])
    box("mart_block", (0, 0, H / 2 + 0.4), (W, D, H), wall)
    # Cladding band + big glazed entrance wall.
    box("mart_cladding_band", (0, -D / 2 - 0.06, H - 0.6), (W + 0.2, 0.18, 2.2),
        mat("cladding_green", (0.03, 0.42, 0.22), 0.45, 0.3))
    box("mart_entrance_glass", (0, -D / 2 - 0.04, 2.5), (16.0, 0.12, 4.6), m["glass"])
    merged_boxes("mart_entrance_mullions",
                 [((-8 + i * 2.0, -D / 2 - 0.12, 2.5), (0.1, 0.07, 4.6))
                  for i in range(9)], m["alu"])
    box("mart_auto_doors", (0, -D / 2 - 0.14, 1.35), (3.6, 0.08, 2.7), m["glass_clear"])
    # Side display windows with poster panels.
    for sx in (-1, 1):
        window_grid("mart_side_windows", (-D / 2 + 2.0, 1.6), 6, 1, 2.2, 2.8, 0.8, 0,
                    0.1, m["glass_dark"], axis="side", fixed=sx * (W / 2 + 0.03))
    posters = [((-11.5 + i * 2.3, -D / 2 - 0.13, 2.4), (1.7, 0.04, 2.4))
               for i in range(3)] + [((7.0 + i * 2.3, -D / 2 - 0.13, 2.4),
                                      (1.7, 0.04, 2.4)) for i in range(3)]
    merged_boxes("mart_posters", posters,
                 mat("poster_colour", (0.85, 0.45, 0.08), 0.6))
    # Entrance canopy + trolley bay + bollards.
    box("mart_canopy", (0, -D / 2 - 1.7, 5.1), (18.0, 3.6, 0.25),
        mat("cladding_green_dark", (0.02, 0.32, 0.17), 0.5, 0.3), bevel=0.05)
    for sx in (-8.4, 8.4):
        cyl("mart_canopy_post", (sx, -D / 2 - 3.2, 2.5), 0.1, 5.0, m["steel"], vertices=14)
    for i in range(5):  # nested shopping trolleys (basket + handle suggestion)
        x = 11.5 + i * 0.55
        box("mart_trolley_basket", (x, -D / 2 - 2.2, 0.85), (0.62, 0.95, 0.55),
            m["chrome"], bevel=0.06)
        box("mart_trolley_base", (x, -D / 2 - 2.2, 0.3), (0.55, 0.85, 0.08), m["steel"])
    merged_cones("mart_bollards",
                 [((-7.5 + i * 3.0, -D / 2 - 4.2, 0.85), 0.09, 0.9) for i in range(6)],
                 m["yellow"], segments=14)
    # Roof plant: HVAC boxes, ducts, parapet.
    parapet("mart", W, D, H + 0.4, 0.8, 0.3, wall)
    for i, x in enumerate((-9, 0, 9)):
        box("mart_hvac", (x, 4.0, H + 1.5), (4.5, 3.0, 2.0), m["alu"], bevel=0.06)
        cyl("mart_hvac_fan", (x, 4.0, H + 2.55), 0.9, 0.18, m["steel"], vertices=20)
    sign_text("mart_sign", "SUPER MART", (0, -D / 2 - 0.32, H - 0.6), 1.5, m["white"])


def build_building_bank():
    m = M()
    W, D, H = 16.0, 14.0, 11.0
    stone = mat("marble_facade", (0.82, 0.80, 0.74), 0.4)
    box("bank_podium", (0, 0, 0.35), (W + 3, D + 4, 0.7), m["paving"])
    box("bank_block", (0, 0.6, H / 2 + 0.7), (W, D - 1.2, H), stone)
    # Classical portico: 4 tall columns + entablature + pediment slab.
    for i, x in enumerate((-6.0, -2.0, 2.0, 6.0)):
        cyl("bank_column", (x, -D / 2 - 0.4, 4.6), 0.42, 7.8, stone, vertices=20)
        box("bank_column_base", (x, -D / 2 - 0.4, 0.95), (1.05, 1.05, 0.5), stone)
        box("bank_column_capital", (x, -D / 2 - 0.4, 8.65), (1.05, 1.05, 0.4), stone)
    box("bank_entablature", (0, -D / 2 - 0.4, 9.35), (W + 0.6, 1.5, 1.0), stone)
    box("bank_pediment", (0, -D / 2 - 0.4, 10.25), (W - 2.0, 1.2, 0.8), stone, bevel=0.05)
    # Glazed banking hall behind columns, bronze doors.
    box("bank_hall_glass", (0, -D / 2 + 0.55, 4.4), (W - 2.5, 0.12, 7.4), m["glass_dark"])
    merged_boxes("bank_hall_mullions",
                 [((-6.75 + i * 1.5, -D / 2 + 0.45, 4.4), (0.09, 0.07, 7.4))
                  for i in range(10)], mat("metal_bronze", (0.45, 0.32, 0.16), 0.35, 0.9))
    box("bank_doors", (0, -D / 2 + 0.42, 1.9), (2.6, 0.1, 3.2),
        mat("metal_bronze_door", (0.38, 0.26, 0.13), 0.3, 0.9))
    # Upper slit windows, side windows, ATM kiosk, flag pole, steps, ramp.
    window_grid("bank_upper_windows", (-W / 2 + 1.6, 8.9), 7, 1, 1.3, 1.7, 0.55, 0,
                0.1, m["glass"], axis="front", fixed=-D / 2 + 0.62)
    for sx in (-1, 1):
        window_grid("bank_side_windows", (-D / 2 + 2.4, 2.2), 4, 2, 1.6, 2.2, 0.9, 1.4,
                    0.1, m["glass"], axis="side", fixed=sx * (W / 2 + 0.03))
    box("bank_atm_kiosk", (W / 2 - 1.6, -D / 2 - 1.3, 1.5), (1.7, 1.1, 3.0),
        m["blue"], bevel=0.05)
    box("bank_atm_screen", (W / 2 - 1.6, -D / 2 - 1.88, 1.7), (0.75, 0.05, 0.6),
        mat("screen_lit", (0.2, 0.5, 0.8), 0.3, emission=(0.2, 0.5, 0.9),
            emission_strength=1.2, textured=False))
    sign_text("bank_atm_sign", "ATM", (W / 2 - 1.6, -D / 2 - 1.9, 2.65), 0.42, m["white"])
    for i in range(4):
        box("bank_step", (0, -D / 2 - 1.6 - i * 0.38, 0.62 - i * 0.16),
            (7.0, 0.42, 0.2), m["concrete"])
    cyl("bank_flagpole", (-W / 2 - 0.8, -D / 2 - 1.6, 4.5), 0.045, 9.0, m["chrome"], vertices=10)
    box("bank_flag", (-W / 2 - 0.05, -D / 2 - 1.6, 8.35), (1.5, 0.03, 0.95), m["green"])
    parapet("bank", W, D - 1.2, H + 0.7, 0.7, 0.3, stone, y_center=0.6)
    sign_text("bank_sign", "BANK", (0, -D / 2 - 1.22, 9.35), 0.85,
              mat("sign_navy", (0.03, 0.10, 0.35), 0.4, textured=False))


def build_building_apartments():
    """6-storey residential block: balconies, railings, AC, laundry hints."""
    m = M()
    W, D, floors, fh = 24.0, 13.0, 6, 3.05
    H = floors * fh
    wall = mat("plaster_peach", (0.82, 0.66, 0.50), 0.9)
    trim = mat("plaster_white_trim", (0.90, 0.88, 0.82), 0.85)
    box("apt_podium", (0, 0, 0.25), (W + 3, D + 4, 0.5), m["paving"])
    box("apt_block", (0, 0.5, H / 2 + 0.5), (W, D - 1.0, H), wall)
    # Vertical stairwell strip with slit windows, centre.
    box("apt_stairwell", (0, -D / 2 + 0.35, H / 2 + 0.5), (3.4, 0.5, H), trim)
    window_grid("apt_stair_windows", (-0.55, 1.6), 1, floors, 1.1, 1.5, 0, fh - 1.5,
                0.08, m["glass_dark"], axis="front", fixed=-D / 2 + 0.06)
    units_x = [-9.3, -5.6, 5.6, 9.3]
    balcony_slabs, rails, balusters, doors, windows, ledges = [], [], [], [], [], []
    for floor in range(floors):
        z_floor = 0.5 + floor * fh
        for x in units_x:
            if floor == 0:
                windows.append(((x, -D / 2 + 0.94, z_floor + 1.7), (2.4, 0.1, 1.7)))
                continue
            balcony_slabs.append(((x, -D / 2 + 0.35, z_floor + 0.08), (3.1, 1.5, 0.16)))
            rails.append(((x, -D / 2 - 0.36, z_floor + 1.08), (3.1, 0.06, 0.07)))
            rails.append(((x - 1.52, -D / 2 + 0.35, z_floor + 1.08), (0.06, 1.45, 0.07)))
            rails.append(((x + 1.52, -D / 2 + 0.35, z_floor + 1.08), (0.06, 1.45, 0.07)))
            for i in range(11):
                balusters.append(((x - 1.45 + i * 0.29, -D / 2 - 0.36, z_floor + 0.6),
                                  (0.035, 0.035, 0.92)))
            doors.append(((x - 0.7, -D / 2 + 0.96, z_floor + 1.25), (1.15, 0.09, 2.3)))
            windows.append(((x + 0.85, -D / 2 + 0.96, z_floor + 1.75), (1.35, 0.09, 1.45)))
            ledges.append(((x + 0.85, -D / 2 + 0.82, z_floor + 0.98), (1.55, 0.32, 0.1)))
    merged_boxes("apt_balcony_slabs", balcony_slabs, trim)
    merged_boxes("apt_balcony_rails", rails, m["steel"])
    merged_boxes("apt_balusters", balusters, m["steel"])
    merged_boxes("apt_balcony_doors", doors, m["glass_dark"])
    merged_boxes("apt_windows", windows, m["glass"])
    merged_boxes("apt_window_ledges", ledges, trim)
    for sx in (-1, 1):
        window_grid("apt_side_windows", (-D / 2 + 2.4, 2.0), 4, floors, 1.4, 1.5,
                    1.15, fh - 1.5, 0.1, m["glass"], axis="side",
                    fixed=sx * (W / 2 + 0.03))
    ac_units("apt", [(x + 1.15, -D / 2 + 0.72, 0.5 + f * fh + 0.55)
                     for f in range(1, floors) for x in units_x[::2]],
             m["white"], m["steel"])
    # Entrance porch, gate pillars, boundary wall stubs, name board.
    box("apt_porch_roof", (0, -D / 2 - 0.9, 3.3), (4.6, 2.2, 0.22), trim, bevel=0.04)
    for sx in (-2.0, 2.0):
        cyl("apt_porch_column", (sx, -D / 2 - 1.8, 1.7), 0.16, 3.2, trim, vertices=14)
    box("apt_entrance_door", (0, -D / 2 + 0.12, 1.55), (1.7, 0.1, 2.9), m["wood_dark"])
    box("apt_name_board", (3.6, -D / 2 - 0.15, 2.3), (2.6, 0.12, 0.85), m["blue"], bevel=0.03)
    sign_text("apt_sign", "RESIDENCY", (3.6, -D / 2 - 0.28, 2.3), 0.4, m["white"])
    parapet("apt", W, D - 1.0, H + 0.5, 0.95, 0.3, trim, y_center=0.5)
    box("apt_roof_room", (-6.0, 3.0, H + 1.65), (5.5, 4.0, 2.3), wall, bevel=0.05)
    for x in (4.5, 8.0):
        cyl("apt_tank", (x, 3.2, H + 1.85), 1.25, 2.5, m["black_plastic"], vertices=20)
    # Clothes lines on two balconies (coloured cloth panels).
    cloth = [((-9.3 + dx, -D / 2 - 0.2, 0.5 + 3 * fh + 1.55), (0.55, 0.03, 0.8))
             for dx in (-0.9, -0.2, 0.5)]
    merged_boxes("apt_laundry", cloth, mat("fabric_colourful", (0.75, 0.35, 0.45), 0.95))


def build_building_hospital():
    m = M()
    W, D, floors, fh = 28.0, 16.0, 5, 3.4
    H = floors * fh
    wall = mat("plaster_hospital_white", (0.90, 0.91, 0.90), 0.8)
    accent = mat("cladding_hospital_teal", (0.05, 0.45, 0.48), 0.45, 0.25)
    box("hosp_slab", (0, 0, 0.25), (W + 6, D + 9, 0.5), m["asphalt"])
    box("hosp_block", (0, 0.8, H / 2 + 0.5), (W, D - 1.6, H), wall)
    # Horizontal teal bands between floors + window rows.
    bands = [((0, 0.8, 0.5 + i * fh), (W + 0.18, D - 1.4, 0.5)) for i in range(1, floors)]
    merged_boxes("hosp_floor_bands", bands, accent)
    for floor in range(1, floors):
        z0 = 0.5 + floor * fh + 0.85
        window_grid("hosp_windows", (-W / 2 + 1.6, z0), 11, 1, 1.7, 1.8, 0.72, 0,
                    0.1, m["glass"], axis="front", fixed=-D / 2 + 0.95)
        for sx in (-1, 1):
            window_grid("hosp_side_windows", (-D / 2 + 2.6, z0), 5, 1, 1.7, 1.8,
                        0.8, 0, 0.1, m["glass"], axis="side", fixed=sx * (W / 2 + 0.03))
    # Emergency entrance: wide canopy, red EMERGENCY, ambulance bay markings.
    box("hosp_entrance_glass", (-7.0, -D / 2 + 0.92, 2.2), (10.0, 0.12, 3.8), m["glass_dark"])
    box("hosp_main_glass", (7.5, -D / 2 + 0.92, 2.2), (9.0, 0.12, 3.8), m["glass"])
    box("hosp_emergency_canopy", (-7.0, -D / 2 - 1.9, 4.6), (12.0, 5.6, 0.35),
        m["white"], bevel=0.06)
    for sx in (-12.4, -1.6):
        cyl("hosp_canopy_column", (sx, -D / 2 - 4.3, 2.3), 0.14, 4.6, m["steel"], vertices=14)
    sign_text("hosp_emergency_sign", "EMERGENCY", (-7.0, -D / 2 - 4.85, 4.6), 0.85,
              mat("sign_emergency_red", (0.8, 0.04, 0.04), 0.4,
                  emission=(1, 0.05, 0.05), emission_strength=1.0, textured=False))
    merged_boxes("hosp_bay_lines",
                 [((-12.5 + i * 2.75, -D / 2 - 5.6, 0.52), (0.16, 6.5, 0.02))
                  for i in range(5)], m["red"])
    box("hosp_ramp", (7.5, -D / 2 - 1.5, 0.45), (6.0, 3.2, 0.18), m["concrete"],
        rot=(math.radians(-7), 0, 0))
    merged_cones("hosp_bollards",
                 [((3.5 + i * 2.2, -D / 2 - 3.4, 0.9), 0.09, 0.9) for i in range(5)],
                 m["steel"], segments=12)
    # Roof: helipad, plant, red cross sign tower.
    parapet("hosp", W, D - 1.6, H + 0.5, 0.9, 0.3, wall, y_center=0.8)
    cyl("hosp_helipad", (-7.0, 1.0, H + 0.62), 4.2, 0.22, m["concrete_dark"], vertices=36)
    torus("hosp_helipad_ring", (-7.0, 1.0, H + 0.76), 3.7, 0.1, m["white"],
          major_seg=40, minor_seg=6)
    sign_text("hosp_helipad_h", "H", (-7.0, 1.0, H + 0.78), 3.2, m["white"],
              rot=(0, 0, 0), extrude=0.03)
    box("hosp_plant", (7.0, 3.5, H + 1.7), (7.0, 4.5, 2.4), m["alu"], bevel=0.06)
    box("hosp_sign_tower", (0, -D / 2 + 0.7, H + 2.1), (9.0, 0.5, 3.2), accent, bevel=0.05)
    sign_text("hosp_sign", "HOSPITAL", (0, -D / 2 + 0.38, H + 2.1), 1.35, m["white"])
    # Red cross emblem beside the sign.
    merged_boxes("hosp_cross",
                 [((-6.2, -D / 2 + 0.4, H + 2.1), (0.55, 0.18, 1.9)),
                  ((-6.2, -D / 2 + 0.4, H + 2.1), (1.9, 0.18, 0.55))], m["red"])
    ac_units("hosp", [(-11 + i * 5.5, -D / 2 + 0.7, 6.2) for i in range(5)],
             m["white"], m["steel"])


def build_building_petrol_pump():
    m = M()
    brand = mat("cladding_petrol_green", (0.02, 0.42, 0.20), 0.4, 0.3)
    box("petrol_forecourt", (0, -1.0, 0.18), (30.0, 24.0, 0.36), m["concrete"])
    merged_boxes("petrol_lane_lines",
                 [((-9 + i * 6.0, -6.0, 0.38), (0.16, 13.0, 0.02)) for i in range(4)],
                 m["yellow"])
    # Convenience store block at the back.
    box("petrol_shop", (0, 7.5, 2.6), (18.0, 7.0, 4.8),
        mat("plaster_petrol_white", (0.9, 0.9, 0.88), 0.8))
    box("petrol_shop_glass", (0, 3.95, 1.9), (14.0, 0.12, 3.2), m["glass_dark"])
    merged_boxes("petrol_shop_mullions",
                 [((-7 + i * 2.0, 3.86, 1.9), (0.09, 0.07, 3.2)) for i in range(8)],
                 m["alu"])
    box("petrol_shop_fascia", (0, 3.85, 4.55), (18.4, 0.4, 1.1), brand, bevel=0.04)
    sign_text("petrol_shop_sign", "MART", (-6.5, 3.58, 4.55), 0.75, m["white"])
    box("petrol_shop_door", (0, 3.88, 1.35), (2.2, 0.09, 2.7), m["glass_clear"])
    # Canopy on 4 columns over the pump islands.
    box("petrol_canopy", (0, -4.5, 6.1), (22.0, 11.0, 0.55), m["white"], bevel=0.08)
    box("petrol_canopy_band", (0, -4.5, 5.72), (22.3, 11.3, 0.35), brand)
    sign_text("petrol_canopy_sign", "PETROL", (0, -10.25, 6.1), 0.95, brand)
    for sx in (-9.5, 9.5):
        for sy in (-8.8, -0.2):
            cyl("petrol_canopy_column", (sx, sy, 2.95), 0.24, 5.9, m["steel"], vertices=16)
            box("petrol_column_clad", (sx, sy, 0.9), (0.72, 0.72, 1.8), brand, bevel=0.04)
    # Two pump islands, two dispensers each, hoses + nozzles, bollards.
    for ix in (-5.5, 5.5):
        box("petrol_island", (ix, -4.5, 0.48), (4.6, 1.5, 0.28), m["concrete_dark"])
        for dx in (-1.3, 1.3):
            px = ix + dx
            box("petrol_pump_body", (px, -4.5, 1.45), (0.85, 0.55, 1.7),
                m["white"], bevel=0.06)
            box("petrol_pump_panel", (px, -4.82, 1.75), (0.65, 0.05, 0.55), brand)
            box("petrol_pump_display", (px, -4.85, 1.92), (0.5, 0.03, 0.3),
                mat("screen_pump", (0.65, 0.85, 0.9), 0.3, emission=(0.5, 0.8, 0.9),
                    emission_strength=0.9, textured=False))
            box("petrol_pump_display_back", (px, -4.15, 1.92), (0.5, 0.03, 0.3),
                mat("screen_pump_b", (0.65, 0.85, 0.9), 0.3, emission=(0.5, 0.8, 0.9),
                    emission_strength=0.9, textured=False))
            # Hose loop: two tubes + nozzle holster.
            tube("petrol_hose", (px + 0.45, -4.5, 1.95), (px + 0.62, -4.5, 1.15),
                 0.035, m["rubber"], vertices=8)
            tube("petrol_hose", (px + 0.62, -4.5, 1.15), (px + 0.45, -4.5, 0.95),
                 0.035, m["rubber"], vertices=8)
            box("petrol_nozzle", (px + 0.47, -4.5, 1.55), (0.09, 0.16, 0.34),
                m["red"], bevel=0.02)
        merged_cones("petrol_bollards",
                     [((ix + dx, -4.5 + dy, 0.85), 0.09, 0.95)
                      for dx in (-2.5, 2.5) for dy in (-0.85, 0.85)],
                     m["yellow"], segments=12)
    # Price totem sign near the road.
    cyl("petrol_totem_pole", (-12.5, -9.5, 3.4), 0.14, 6.8, m["steel"], vertices=12)
    box("petrol_totem", (-12.5, -9.5, 6.6), (2.3, 0.35, 3.4), brand, bevel=0.06)
    sign_text("petrol_totem_sign", "PETROL", (-12.5, -9.72, 7.6), 0.52, m["white"])
    for i, z in enumerate((6.55, 5.75)):
        box("petrol_price_panel", (-12.5, -9.7, z), (1.7, 0.05, 0.62),
            mat("screen_price", (0.08, 0.08, 0.08), 0.4, emission=(0.9, 0.25, 0.1),
                emission_strength=0.7, textured=False))
    # Air/water station + fire extinguisher cabinet.
    box("petrol_air_station", (11.8, 2.5, 0.95), (0.7, 0.5, 1.55), m["blue"], bevel=0.05)
    box("petrol_fire_cabinet", (-10.6, 3.6, 0.85), (0.9, 0.45, 1.3), m["red"], bevel=0.04)


# --------------------------------------------------------------------------
# Vehicles 08-14. Front faces -Y (=> +Z in GLB). Pakistan is right-hand
# drive, so steering wheels sit on the car's right side (x < 0 here, since
# the car's left is +X when facing +Z in glTF space).
# Named nodes: wheel_FL/FR/RL/RR (FL = front, car's left = +X), steering_wheel.
# --------------------------------------------------------------------------
def _wheel(name, loc, radius, width, rim_mat=None):
    m = M()
    x, y, z = loc
    parts = []
    tire = cyl(name + "_tire", loc, radius, width, m["rubber"],
               rot=(0, math.radians(90), 0), vertices=28, bevel=width * 0.18)
    parts.append(tire)
    for sx in (-1, 1):  # sidewall rings
        parts.append(torus(name + "_sidewall",
                           (x + sx * width * 0.42, y, z), radius * 0.78,
                           width * 0.14, m["rubber"], rot=(0, math.radians(90), 0),
                           major_seg=28, minor_seg=8))
    parts.append(cyl(name + "_rim", loc, radius * 0.58, width * 0.92,
                     rim_mat or m["alu"], rot=(0, math.radians(90), 0), vertices=24))
    parts.append(cyl(name + "_hub", loc, radius * 0.20, width * 1.02,
                     m["steel"], rot=(0, math.radians(90), 0), vertices=16))
    for i in range(5):  # spokes, in the YZ plane, rotated about X
        ang = i * math.tau / 5
        cy, cz = y + math.cos(ang) * radius * 0.34, z + math.sin(ang) * radius * 0.34
        parts.append(box(name + "_spoke", (x, cy, cz),
                         (width * 0.98, radius * 0.62, radius * 0.20),
                         rim_mat or m["alu"], bevel=0.015, rot=(ang, 0, 0)))
    return join_objects(parts, name)


def _seat(prefix, loc, material, width=0.52):
    x, y, z = loc
    base = box(prefix + "_base", (x, y, z), (width, 0.52, 0.16), material, bevel=0.06)
    back = box(prefix + "_back", (x, y + 0.30, z + 0.34), (width, 0.15, 0.62),
               material, bevel=0.06, rot=(math.radians(-12), 0, 0))
    head = box(prefix + "_headrest", (x, y + 0.38, z + 0.78), (0.26, 0.11, 0.18),
               material, bevel=0.05)
    return [base, back, head]


def _car_interior(prefix, cabin_y, seat_z, width, dash_y):
    m = M()
    fabric = mat("fabric_seat_grey", (0.16, 0.16, 0.18), 0.95)
    box(prefix + "_floor", (0, cabin_y, seat_z - 0.28), (width, 2.0, 0.1),
        m["black_plastic"])
    box(prefix + "_dash", (0, dash_y, seat_z + 0.42), (width, 0.42, 0.34),
        mat("plastic_dash", (0.07, 0.07, 0.08), 0.7), bevel=0.08)
    box(prefix + "_dash_screen", (0, dash_y + 0.16, seat_z + 0.55), (0.34, 0.04, 0.2),
        mat("screen_car", (0.1, 0.25, 0.4), 0.3, emission=(0.15, 0.35, 0.6),
            emission_strength=0.8, textured=False))
    box(prefix + "_console", (0, cabin_y - 0.55, seat_z + 0.02), (0.3, 0.9, 0.28),
        m["black_plastic"], bevel=0.05)
    for sx in (-0.4, 0.4):
        _seat(prefix + "_front_seat", (sx * width / 1.6, cabin_y - 0.15, seat_z), fabric)
    # Rear bench.
    box(prefix + "_rear_bench", (0, cabin_y + 0.85, seat_z), (width * 0.92, 0.5, 0.18),
        fabric, bevel=0.07)
    box(prefix + "_rear_back", (0, cabin_y + 1.14, seat_z + 0.36),
        (width * 0.92, 0.16, 0.66), fabric, bevel=0.07, rot=(math.radians(-14), 0, 0))
    # Steering wheel (right-hand drive) as ONE named node.
    sx = -width * 0.26
    rim = torus("steering_rim", (sx, dash_y + 0.42, seat_z + 0.48), 0.19, 0.028,
                m["black_plastic"], rot=(math.radians(68), 0, 0),
                major_seg=28, minor_seg=8)
    hub = cyl("steering_hub", (sx, dash_y + 0.42, seat_z + 0.48), 0.07, 0.07,
              m["black_plastic"], rot=(math.radians(68), 0, 0), vertices=16)
    spoke = box("steering_spoke", (sx, dash_y + 0.44, seat_z + 0.44),
                (0.34, 0.04, 0.05), m["steel"], rot=(math.radians(68), 0, 0))
    column = tube("steering_column", (sx, dash_y + 0.15, seat_z + 0.36),
                  (sx, dash_y + 0.40, seat_z + 0.47), 0.032, m["steel"], vertices=10)
    join_objects([rim, hub, spoke, column], "steering_wheel")


def _car(spec):
    """Shared detailed car builder; spec differentiates sedan/hatch/SUV/pickup."""
    m = M()
    L, W = spec["length"], spec["width"]
    hl, hw = L / 2, W / 2
    paint = mat(spec["paint_name"], spec["paint"], 0.28, 0.55, textured=False)
    belt = spec["belt_z"]          # beltline height
    roof = spec["roof_z"]
    cab_f, cab_r = spec["cabin_front_y"], spec["cabin_rear_y"]
    # Lower body: extruded side profile with bevelled shoulders.
    body_profile = [
        (-hl + 0.06, 0.30), (-hl - 0.02, 0.52), (-hl + 0.14, belt - 0.18),
        (-hl + 0.85, belt - 0.04), (hl - 0.55, belt), (hl - 0.05, belt - 0.10),
        (hl + 0.02, 0.55), (hl - 0.06, 0.30), (hl - 0.45, 0.20),
        (-hl + 0.45, 0.20),
    ]
    extrude_profile("body", body_profile, W, paint, bevel=0.09)
    # Cabin glasshouse, narrower, with painted roof panel and pillars.
    glass_profile = [
        (cab_f, belt - 0.05), (cab_f + spec["windshield_run"], roof - 0.06),
        (cab_r - spec["rear_glass_run"], roof - 0.04), (cab_r, belt - 0.02),
        (cab_r - 0.1, belt - 0.12), (cab_f + 0.1, belt - 0.12),
    ]
    extrude_profile("cabin_glass", glass_profile, W - 0.22, m["glass_dark"], bevel=0.07)
    roof_profile = [
        (cab_f + spec["windshield_run"] - 0.12, roof - 0.10),
        (cab_f + spec["windshield_run"] + 0.25, roof + 0.03),
        (cab_r - spec["rear_glass_run"] - 0.2, roof + 0.03),
        (cab_r - spec["rear_glass_run"] + 0.15, roof - 0.10),
        (cab_r - spec["rear_glass_run"] - 0.2, roof - 0.16),
        (cab_f + spec["windshield_run"] + 0.25, roof - 0.16),
    ]
    extrude_profile("roof_panel", roof_profile, W - 0.30, paint, bevel=0.05)
    for sx in (-1, 1):
        x = sx * (hw - 0.13)
        tube("a_pillar", (x, cab_f + 0.05, belt), (x, cab_f + spec["windshield_run"],
             roof - 0.08), 0.045, paint, vertices=8)
        box("b_pillar", (x, (cab_f + cab_r) / 2, (belt + roof) / 2),
            (0.06, 0.09, roof - belt), m["black_plastic"])
        tube("c_pillar", (x, cab_r - 0.05, belt),
             (x, cab_r - spec["rear_glass_run"], roof - 0.08), 0.055, paint, vertices=8)
        # Beltline chrome, door handles, side skirt, rubbing strip.
        box("beltline_trim", (sx * (hw + 0.005), (cab_f + cab_r) / 2, belt - 0.02),
            (0.03, cab_r - cab_f, 0.045), m["chrome"])
        box("side_skirt", (sx * (hw - 0.02), 0, 0.24), (0.08, L * 0.52, 0.16),
            m["black_plastic"], bevel=0.03)
        for dy in (cab_f + 0.75, cab_r - 0.55):
            box("door_handle", (sx * (hw + 0.02), dy, belt - 0.16),
                (0.04, 0.24, 0.05), m["chrome"], bevel=0.02)
        # Mirror on a stalk.
        tube("mirror_stalk", (sx * hw, cab_f + 0.28, belt + 0.12),
             (sx * (hw + 0.14), cab_f + 0.24, belt + 0.20), 0.025, paint, vertices=8)
        box("mirror", (sx * (hw + 0.17), cab_f + 0.24, belt + 0.22),
            (0.07, 0.20, 0.13), paint, bevel=0.03)
        box("mirror_glass", (sx * (hw + 0.17), cab_f + 0.35, belt + 0.22),
            (0.055, 0.02, 0.11), m["chrome"])
    _car_interior("car", (cab_f + cab_r) / 2 - 0.1, 0.62, W - 0.45, cab_f + 0.35)
    # Front face: grille, headlights, indicators, bumper intake, plate.
    box("grille", (0, -hl - 0.03, belt - 0.32), (W * 0.52, 0.08, 0.24),
        m["black_plastic"], bevel=0.03)
    merged_boxes("grille_bars",
                 [((0, -hl - 0.08, belt - 0.40 + i * 0.08), (W * 0.5, 0.03, 0.035))
                  for i in range(3)], m["chrome"])
    for sx in (-1, 1):
        box("headlight", (sx * hw * 0.72, -hl - 0.02, belt - 0.28),
            (0.46, 0.10, 0.20), m["headlight"], bevel=0.05,
            rot=(0, 0, sx * math.radians(6)))
        box("indicator", (sx * hw * 0.72, -hl - 0.03, belt - 0.44),
            (0.42, 0.08, 0.08), mat("indicator_amber", (0.9, 0.5, 0.05), 0.3,
            emission=(0.9, 0.45, 0.05), emission_strength=0.4, textured=False), bevel=0.03)
        cyl("fog_lamp", (sx * hw * 0.66, -hl - 0.04, 0.38), 0.075, 0.06,
            m["headlight"], rot=(math.radians(90), 0, 0), vertices=16)
        box("taillight", (sx * hw * 0.70, hl + 0.02, belt - 0.22),
            (0.48, 0.09, 0.20), m["taillight"], bevel=0.05)
    box("front_intake", (0, -hl - 0.02, 0.36), (W * 0.62, 0.09, 0.22),
        m["black_plastic"], bevel=0.04)
    box("front_plate", (0, -hl - 0.07, 0.52), (0.52, 0.03, 0.15), m["white"])
    box("rear_plate", (0, hl + 0.05, belt - 0.42), (0.52, 0.03, 0.15), m["white"])
    cyl("exhaust", (-hw * 0.62, hl + 0.06, 0.28), 0.045, 0.22, m["chrome"],
        rot=(math.radians(90), 0, 0), vertices=14)
    # Wipers + shark-fin antenna.
    for sx in (-0.35, 0.35):
        tube("wiper", (sx, cab_f - 0.03, belt + 0.02),
             (sx + 0.28, cab_f + spec["windshield_run"] * 0.45, belt + (roof - belt) * 0.4),
             0.014, m["black_plastic"], vertices=6)
    box("antenna_fin", (0, cab_r - spec["rear_glass_run"] - 0.35, roof + 0.09),
        (0.05, 0.24, 0.13), paint, bevel=0.03)
    # Wheels + dark arch liners.
    wr, ww = spec["wheel_radius"], spec["wheel_width"]
    for name, sx, wy in (("wheel_FL", 1, spec["front_axle_y"]),
                         ("wheel_FR", -1, spec["front_axle_y"]),
                         ("wheel_RL", 1, spec["rear_axle_y"]),
                         ("wheel_RR", -1, spec["rear_axle_y"])):
        cyl(name + "_arch", (sx * (hw - 0.015), wy, wr), wr + 0.09, 0.05,
            m["black_plastic"], rot=(0, math.radians(90), 0), vertices=28)
        _wheel(name, (sx * (hw - ww / 2 + 0.02), wy, wr), wr, ww)
    if spec.get("roof_rails"):
        for sx in (-1, 1):
            tube("roof_rail", (sx * (hw - 0.28), cab_f + 0.75, roof + 0.10),
                 (sx * (hw - 0.28), cab_r - 0.55, roof + 0.10), 0.03, m["alu"],
                 vertices=10)
    if spec.get("cladding"):
        for sx in (-1, 1):
            box("arch_cladding", (sx * (hw + 0.01), spec["front_axle_y"], wr + 0.02),
                (0.07, (wr + 0.14) * 2, (wr + 0.14) * 1.15), m["black_plastic"], bevel=0.08)
            box("arch_cladding", (sx * (hw + 0.01), spec["rear_axle_y"], wr + 0.02),
                (0.07, (wr + 0.14) * 2, (wr + 0.14) * 1.15), m["black_plastic"], bevel=0.08)


def build_vehicle_sedan():
    _car(dict(length=4.65, width=1.82, belt_z=0.98, roof_z=1.46,
              cabin_front_y=-1.25, cabin_rear_y=1.55, windshield_run=0.72,
              rear_glass_run=0.78, front_axle_y=-1.48, rear_axle_y=1.48,
              wheel_radius=0.33, wheel_width=0.24,
              paint_name="paint_sedan_silver", paint=(0.68, 0.70, 0.73)))


def build_vehicle_hatchback():
    _car(dict(length=3.95, width=1.76, belt_z=0.96, roof_z=1.50,
              cabin_front_y=-1.15, cabin_rear_y=1.72, windshield_run=0.68,
              rear_glass_run=0.30, front_axle_y=-1.22, rear_axle_y=1.28,
              wheel_radius=0.31, wheel_width=0.22,
              paint_name="paint_hatch_red", paint=(0.62, 0.06, 0.06)))
    m = M()
    # Rear spoiler + wiper on the near-vertical tailgate.
    box("hatch_spoiler", (0, 1.78, 1.52), (1.35, 0.34, 0.07),
        mat("paint_hatch_red", (0.62, 0.06, 0.06), 0.28, 0.55, textured=False), bevel=0.03)
    tube("rear_wiper", (0.1, 1.86, 1.02), (-0.3, 1.80, 1.34), 0.014,
         m["black_plastic"], vertices=6)


def build_vehicle_suv():
    _car(dict(length=4.70, width=1.92, belt_z=1.12, roof_z=1.78,
              cabin_front_y=-1.35, cabin_rear_y=1.95, windshield_run=0.62,
              rear_glass_run=0.42, front_axle_y=-1.52, rear_axle_y=1.52,
              wheel_radius=0.38, wheel_width=0.27, roof_rails=True, cladding=True,
              paint_name="paint_suv_graphite", paint=(0.13, 0.14, 0.16)))
    m = M()
    box("suv_skid_plate", (0, -2.36, 0.34), (1.1, 0.1, 0.3), m["alu"], bevel=0.04)
    for sx in (-1, 1):  # side steps
        box("suv_side_step", (sx * 1.0, 0.1, 0.34), (0.18, 1.9, 0.07),
            m["black_plastic"], bevel=0.03)


def build_vehicle_pickup():
    # Double-cab pickup: car front/cabin, open cargo bed behind.
    _car(dict(length=5.30, width=1.92, belt_z=1.08, roof_z=1.80,
              cabin_front_y=-1.55, cabin_rear_y=0.55, windshield_run=0.60,
              rear_glass_run=0.18, front_axle_y=-1.72, rear_axle_y=1.62,
              wheel_radius=0.39, wheel_width=0.28, cladding=True,
              paint_name="paint_pickup_white", paint=(0.90, 0.90, 0.89)))
    m = M()
    paint = mat("paint_pickup_white", (0.90, 0.90, 0.89), 0.28, 0.55, textured=False)
    # Hollow the bed visually: dark bed floor + inner walls + tailgate top.
    box("pickup_bed_floor", (0, 1.62, 0.86), (1.66, 1.95, 0.08),
        mat("plastic_bed_liner", (0.05, 0.05, 0.055), 0.9), bevel=0.02)
    for sx in (-1, 1):
        box("pickup_bed_wall_inner", (sx * 0.86, 1.62, 1.02), (0.07, 1.95, 0.42),
            mat("plastic_bed_liner", (0.05, 0.05, 0.055), 0.9))
        box("pickup_bed_rail_cap", (sx * 0.90, 1.62, 1.26), (0.16, 2.0, 0.07),
            m["black_plastic"], bevel=0.02)
        # Wheel-arch humps inside the bed.
        box("pickup_bed_arch", (sx * 0.72, 1.62, 0.98), (0.3, 0.95, 0.3),
            mat("plastic_bed_liner", (0.05, 0.05, 0.055), 0.9), bevel=0.09)
    box("pickup_bed_front_wall", (0, 0.68, 1.02), (1.66, 0.07, 0.42),
        mat("plastic_bed_liner", (0.05, 0.05, 0.055), 0.9))
    box("pickup_tailgate_cap", (0, 2.62, 1.24), (1.8, 0.1, 0.09),
        m["black_plastic"], bevel=0.02)
    box("pickup_tailgate_handle", (0, 2.68, 1.08), (0.4, 0.04, 0.07), m["chrome"])
    # Sports bar behind the cab.
    for sx in (-1, 1):
        tube("pickup_sports_bar", (sx * 0.82, 0.78, 1.24), (sx * 0.82, 1.05, 1.78),
             0.04, m["steel"], vertices=10)
    tube("pickup_sports_bar_top", (-0.82, 1.05, 1.78), (0.82, 1.05, 1.78),
         0.04, m["steel"], vertices=10)
    # Cargo: crates + a spare wheel lying in the bed.
    box("pickup_crate_a", (-0.42, 1.15, 1.12), (0.62, 0.55, 0.44), m["wood"], bevel=0.02)
    box("pickup_crate_b", (0.38, 1.22, 1.08), (0.55, 0.48, 0.38),
        mat("plastic_crate_blue", (0.08, 0.25, 0.6), 0.7), bevel=0.02)
    torus("pickup_spare_tyre", (0.35, 2.15, 1.02), 0.30, 0.11, m["rubber"],
          major_seg=24, minor_seg=10)


def build_vehicle_rickshaw():
    """Auto-rickshaw: front cowl + handlebar, canvas canopy, bench for 3."""
    m = M()
    paint = mat("paint_rickshaw_green", (0.03, 0.38, 0.16), 0.35, 0.3, textured=False)
    canvas = mat("fabric_canvas_black", (0.04, 0.04, 0.045), 0.95)
    # Floor pan + rear body tub.
    box("rickshaw_floor", (0, 0.25, 0.42), (1.32, 2.15, 0.12), m["steel"], bevel=0.04)
    box("rickshaw_rear_body", (0, 1.05, 0.78), (1.38, 0.95, 0.72), paint, bevel=0.10)
    box("rickshaw_rear_panel", (0, 1.55, 0.95), (1.30, 0.08, 0.55), paint, bevel=0.04)
    for sx in (-1, 1):
        box("rickshaw_side_panel", (sx * 0.66, 0.55, 0.72), (0.07, 1.15, 0.5),
            paint, bevel=0.03)
        box("rickshaw_mudguard", (sx * 0.62, 1.05, 0.62), (0.24, 0.85, 0.10),
            paint, bevel=0.05)
        box("rickshaw_taillight", (sx * 0.48, 1.60, 0.92), (0.22, 0.05, 0.14),
            m["taillight"], bevel=0.03)
    box("rickshaw_rear_plate", (0, 1.60, 0.62), (0.44, 0.03, 0.14), m["white"])
    # Front cowl (extruded profile), leg shield, headlamp, indicators.
    cowl_profile = [(-1.28, 0.35), (-1.34, 0.78), (-1.18, 1.12), (-0.88, 1.22),
                    (-0.78, 0.85), (-0.85, 0.40)]
    extrude_profile("rickshaw_cowl", cowl_profile, 0.72, paint, bevel=0.08)
    cyl("rickshaw_headlamp", (0, -1.36, 1.02), 0.11, 0.09, m["headlight"],
        rot=(math.radians(90), 0, 0), vertices=20)
    torus("rickshaw_headlamp_rim", (0, -1.40, 1.02), 0.115, 0.02, m["chrome"],
          rot=(math.radians(90), 0, 0), major_seg=20, minor_seg=6)
    for sx in (-1, 1):
        sphere("rickshaw_indicator", (sx * 0.42, -1.22, 0.95), (0.055, 0.055, 0.055),
               mat("indicator_amber", (0.9, 0.5, 0.05), 0.3, textured=False),
               segments=12, rings=8)
    # Windscreen + frame.
    box("rickshaw_windscreen", (0, -0.92, 1.52), (1.05, 0.04, 0.62),
        m["glass_clear"], rot=(math.radians(-14), 0, 0))
    for sx in (-1, 1):
        tube("rickshaw_screen_frame", (sx * 0.54, -0.82, 1.24),
             (sx * 0.54, -1.0, 1.82), 0.022, m["steel"], vertices=8)
    # Handlebar steering (named for animation) + grips + mirrors + dash pod.
    bar_parts = [tube("handlebar_bar", (-0.34, -0.78, 1.28), (0.34, -0.78, 1.28),
                      0.022, m["chrome"], vertices=10),
                 tube("handlebar_stem", (0, -0.95, 1.05), (0, -0.78, 1.28),
                      0.03, m["steel"], vertices=10)]
    for sx in (-1, 1):
        bar_parts.append(cyl("handlebar_grip", (sx * 0.38, -0.78, 1.28), 0.032, 0.14,
                             m["rubber"], rot=(0, math.radians(90), 0), vertices=12))
    join_objects(bar_parts, "steering_wheel")  # handlebar, same control node name
    box("rickshaw_dash_pod", (0, -0.86, 1.22), (0.3, 0.12, 0.14),
        m["black_plastic"], bevel=0.04)
    for sx in (-1, 1):
        tube("rickshaw_mirror_stalk", (sx * 0.3, -0.78, 1.3), (sx * 0.48, -0.82, 1.52),
             0.012, m["chrome"], vertices=6)
        box("rickshaw_mirror", (sx * 0.5, -0.82, 1.56), (0.16, 0.03, 0.11),
            m["black_plastic"], bevel=0.02)
    # Driver saddle + passenger bench with backrest.
    box("rickshaw_driver_seat", (0, -0.28, 0.88), (0.55, 0.5, 0.16),
        mat("leather_seat_black", (0.05, 0.04, 0.04), 0.7), bevel=0.07)
    box("rickshaw_bench", (0, 0.92, 0.88), (1.22, 0.55, 0.18),
        mat("leather_seat_maroon", (0.32, 0.06, 0.08), 0.7), bevel=0.07)
    box("rickshaw_bench_back", (0, 1.28, 1.22), (1.22, 0.14, 0.6),
        mat("leather_seat_maroon", (0.32, 0.06, 0.08), 0.7), bevel=0.07,
        rot=(math.radians(-10), 0, 0))
    # Canvas canopy: curved roof (scaled cylinder segment look via profile),
    # side curtains rolled, support hoops.
    canopy_profile = [(-0.95, 1.86), (-0.55, 2.02), (0.9, 2.04), (1.42, 1.9),
                      (1.42, 1.82), (0.9, 1.95), (-0.55, 1.93), (-0.95, 1.78)]
    extrude_profile("rickshaw_canopy", canopy_profile, 1.34, canvas, bevel=0.04)
    for sx in (-1, 1):
        tube("rickshaw_hoop_front", (sx * 0.64, -0.88, 1.1), (sx * 0.64, -0.9, 1.88),
             0.02, m["steel"], vertices=8)
        tube("rickshaw_hoop_rear", (sx * 0.64, 1.38, 1.05), (sx * 0.64, 1.4, 1.9),
             0.02, m["steel"], vertices=8)
        cyl("rickshaw_curtain_roll", (sx * 0.65, 0.25, 1.8), 0.055, 2.1, canvas,
            rot=(math.radians(90), 0, 0), vertices=12)
    # Engine hump, exhaust, kick lever suggestion, wheels (1 front, 2 rear).
    box("rickshaw_engine", (0, 1.05, 0.45), (0.7, 0.8, 0.4), m["steel"], bevel=0.06)
    tube("rickshaw_exhaust", (0.3, 1.2, 0.35), (0.42, 1.68, 0.38), 0.04,
         m["chrome"], vertices=10)
    _wheel("wheel_F", (0, -1.08, 0.26), 0.26, 0.13)
    _wheel("wheel_RL", (0.62, 1.05, 0.27), 0.27, 0.14)
    _wheel("wheel_RR", (-0.62, 1.05, 0.27), 0.27, 0.14)
    # Front fork + mudguard arc.
    for sx in (-1, 1):
        tube("rickshaw_fork", (sx * 0.09, -1.02, 0.95), (sx * 0.09, -1.08, 0.26),
             0.028, m["steel"], vertices=8)
    for i in range(7):
        ang = math.radians(25 + i * 22)
        box("rickshaw_front_mudguard",
            (0, -1.08 - math.cos(ang) * 0.33, 0.26 + math.sin(ang) * 0.33),
            (0.2, 0.16, 0.035), paint, rot=(ang - math.pi / 2, 0, 0))


def build_vehicle_motorcycle_125():
    """125cc commuter motorcycle: tube frame, tank, spoked-look wheels."""
    m = M()
    paint = mat("paint_bike_blue", (0.05, 0.18, 0.55), 0.3, 0.5, textured=False)
    # Wheels: torus tyre + rim ring + hub + spoke discs (named wheel_F/R).
    def bike_wheel(name, y):
        parts = [torus(name + "_tyre", (0, y, 0.33), 0.27, 0.065, m["rubber"],
                       rot=(0, math.radians(90), 0), major_seg=32, minor_seg=12),
                 torus(name + "_rim", (0, y, 0.33), 0.235, 0.018, m["chrome"],
                       rot=(0, math.radians(90), 0), major_seg=32, minor_seg=6),
                 cyl(name + "_hub", (0, y, 0.33), 0.045, 0.09, m["alu"],
                     rot=(0, math.radians(90), 0), vertices=14)]
        for i in range(8):
            ang = i * math.tau / 8
            parts.append(tube(name + "_spoke", (0, y, 0.33),
                              (0, y + math.cos(ang) * 0.23, 0.33 + math.sin(ang) * 0.23),
                              0.006, m["chrome"], vertices=5))
        return join_objects(parts, name)
    bike_wheel("wheel_F", -0.72)
    bike_wheel("wheel_R", 0.72)
    # Frame tubes.
    tube("bike_frame_down", (0, -0.52, 0.92), (0, -0.05, 0.42), 0.032, paint, vertices=10)
    tube("bike_frame_top", (0, -0.50, 0.95), (0, 0.28, 0.88), 0.032, paint, vertices=10)
    tube("bike_frame_seat", (0, 0.05, 0.45), (0, 0.42, 0.86), 0.028, paint, vertices=10)
    for sx in (-1, 1):
        tube("bike_swingarm", (sx * 0.07, 0.12, 0.40), (sx * 0.07, 0.72, 0.33),
             0.024, m["steel"], vertices=8)
        tube("bike_rear_shock", (sx * 0.10, 0.38, 0.84), (sx * 0.10, 0.66, 0.42),
             0.03, m["chrome"], vertices=10)
        tube("bike_front_fork", (sx * 0.06, -0.55, 1.02), (sx * 0.06, -0.72, 0.33),
             0.026, m["chrome"], vertices=10)
        tube("bike_fork_shroud", (sx * 0.06, -0.58, 0.86), (sx * 0.06, -0.66, 0.55),
             0.04, paint, vertices=10)
    # Tank (teardrop sphere), side covers, seat, tail cowl.
    sphere("bike_tank", (0, -0.18, 0.92), (0.17, 0.34, 0.16), paint, segments=24, rings=16)
    cyl("bike_fuel_cap", (0, -0.28, 1.07), 0.045, 0.03, m["chrome"], vertices=14)
    for sx in (-1, 1):
        box("bike_side_cover", (sx * 0.13, 0.28, 0.68), (0.05, 0.42, 0.3),
            paint, bevel=0.05)
        box("bike_tank_badge", (sx * 0.175, -0.18, 0.92), (0.02, 0.22, 0.09),
            m["chrome"], bevel=0.01)
    box("bike_seat", (0, 0.38, 0.90), (0.30, 0.78, 0.13),
        mat("leather_seat_black", (0.05, 0.04, 0.04), 0.7), bevel=0.06,
        rot=(math.radians(3), 0, 0))
    box("bike_tail_cowl", (0, 0.82, 0.86), (0.24, 0.3, 0.16), paint, bevel=0.05)
    box("bike_taillight", (0, 0.99, 0.84), (0.16, 0.05, 0.1), m["taillight"], bevel=0.03)
    box("bike_rear_plate", (0, 1.02, 0.62), (0.3, 0.03, 0.18), m["white"],
        rot=(math.radians(18), 0, 0))
    # Engine, exhaust with muffler, chain cover, foot pegs, stand.
    box("bike_engine", (0, 0.02, 0.40), (0.34, 0.46, 0.38), m["alu"], bevel=0.06)
    merged_boxes("bike_engine_fins",
                 [((0, -0.08, 0.52 + i * 0.055), (0.3, 0.3, 0.02)) for i in range(4)],
                 m["steel"])
    tube("bike_exhaust_pipe", (0.10, -0.18, 0.45), (0.16, 0.25, 0.34), 0.035,
         m["chrome"], vertices=10)
    cyl("bike_muffler", (0.18, 0.62, 0.42), 0.065, 0.62, m["chrome"],
        rot=(math.radians(90), 0, 0), vertices=18)
    box("bike_chain_cover", (-0.11, 0.48, 0.38), (0.05, 0.62, 0.16),
        m["black_plastic"], bevel=0.04)
    for sx in (-1, 1):
        cyl("bike_footpeg", (sx * 0.24, 0.08, 0.34), 0.025, 0.16, m["rubber"],
            rot=(0, math.radians(90), 0), vertices=10)
    tube("bike_side_stand", (-0.12, 0.18, 0.36), (-0.34, 0.30, 0.02), 0.018,
         m["steel"], vertices=8)
    # Headlamp bucket, indicators, handlebar (steering node), mirrors, dash.
    cyl("bike_headlamp", (0, -0.66, 0.98), 0.095, 0.13, m["black_plastic"],
        rot=(math.radians(90), 0, 0), vertices=20)
    cyl("bike_headlamp_lens", (0, -0.73, 0.98), 0.085, 0.03, m["headlight"],
        rot=(math.radians(90), 0, 0), vertices=20)
    for sx in (-1, 1):
        sphere("bike_indicator", (sx * 0.20, -0.64, 0.94), (0.04, 0.05, 0.04),
               mat("indicator_amber", (0.9, 0.5, 0.05), 0.3, textured=False),
               segments=12, rings=8)
    bar = [tube("handlebar_bar", (-0.30, -0.46, 1.10), (0.30, -0.46, 1.10),
                0.018, m["chrome"], vertices=10),
           tube("handlebar_riser", (0, -0.52, 1.0), (0, -0.46, 1.10),
                0.024, m["steel"], vertices=8)]
    for sx in (-1, 1):
        bar.append(cyl("handlebar_grip", (sx * 0.34, -0.46, 1.10), 0.028, 0.13,
                       m["rubber"], rot=(0, math.radians(90), 0), vertices=12))
        bar.append(tube("handlebar_lever", (sx * 0.26, -0.46, 1.09),
                        (sx * 0.36, -0.56, 1.07), 0.008, m["alu"], vertices=6))
    join_objects(bar, "steering_wheel")  # handlebar, same control node name
    box("bike_dash", (0, -0.50, 1.06), (0.24, 0.08, 0.12), m["black_plastic"], bevel=0.03)
    for sx in (-1, 1):
        tube("bike_mirror_stalk", (sx * 0.24, -0.46, 1.11), (sx * 0.34, -0.48, 1.30),
             0.01, m["chrome"], vertices=6)
        box("bike_mirror", (sx * 0.36, -0.48, 1.33), (0.15, 0.03, 0.10),
            m["black_plastic"], bevel=0.02)
    # Mudguards as segmented arcs.
    for cy, r, a0, a1 in ((-0.72, 0.40, 15, 150), (0.72, 0.40, 35, 165)):
        for i in range(8):
            ang = math.radians(a0 + (a1 - a0) * i / 7)
            box("bike_mudguard", (0, cy - math.cos(ang) * r, 0.33 + math.sin(ang) * r),
                (0.17, 0.17, 0.03), paint, rot=(ang - math.pi / 2, 0, 0))
    # Rear carrier rack.
    merged_boxes("bike_carrier",
                 [((dx, 0.86, 0.97), (0.03, 0.34, 0.025)) for dx in (-0.12, 0, 0.12)]
                 + [((0, 0.72 + i * 0.11, 0.97), (0.28, 0.03, 0.025)) for i in range(3)],
                 m["steel"])


def build_vehicle_bus():
    m = M()
    L, W, H = 10.5, 2.55, 3.15
    hl, hw = L / 2, W / 2
    paint = mat("paint_bus_white", (0.90, 0.90, 0.88), 0.35, 0.3, textured=False)
    stripe = mat("paint_bus_teal", (0.02, 0.45, 0.50), 0.4, 0.3, textured=False)
    profile = [(-hl + 0.25, 0.35), (-hl, 0.75), (-hl, 2.55), (-hl + 0.35, H),
               (hl - 0.3, H), (hl, 2.7), (hl, 0.6), (hl - 0.3, 0.35)]
    extrude_profile("bus_body", profile, W, paint, bevel=0.10)
    # Livery stripe + skirt.
    for sx in (-1, 1):
        box("bus_stripe", (sx * (hw + 0.01), 0, 1.05), (0.04, L - 0.7, 0.55), stripe)
        box("bus_skirt", (sx * (hw - 0.02), 0, 0.45), (0.06, L - 1.2, 0.5),
            m["black_plastic"])
    box("bus_front_stripe", (0, -hl - 0.02, 1.05), (W - 0.3, 0.05, 0.55), stripe)
    # Window band both sides + pillars.
    for sx in (-1, 1):
        window_grid("bus_windows", (-hl + 1.5, 1.78), 8, 1, 0.92, 0.95, 0.14, 0,
                    0.07, m["glass_dark"], axis="side", fixed=sx * (hw + 0.02))
    # Windscreen (split), destination box, grille, lights, mirrors, wipers.
    box("bus_windscreen", (0, -hl - 0.03, 2.18), (W - 0.45, 0.08, 1.25), m["glass_dark"])
    box("bus_windscreen_divider", (0, -hl - 0.07, 2.18), (0.07, 0.05, 1.25), paint)
    box("bus_destination", (0, -hl - 0.05, 2.98), (1.7, 0.07, 0.34),
        mat("screen_destination", (0.05, 0.05, 0.05), 0.4, emission=(0.95, 0.6, 0.1),
            emission_strength=0.9, textured=False))
    sign_text("bus_destination_text", "CITY", (0, -hl - 0.11, 2.98), 0.24,
              mat("sign_amber", (0.95, 0.62, 0.1), 0.4, emission=(0.95, 0.6, 0.1),
                  emission_strength=1.0, textured=False))
    for sx in (-1, 1):
        cyl("bus_headlight", (sx * hw * 0.68, -hl - 0.04, 0.95), 0.16, 0.08,
            m["headlight"], rot=(math.radians(90), 0, 0), vertices=20)
        box("bus_indicator", (sx * hw * 0.68, -hl - 0.04, 0.68), (0.34, 0.06, 0.12),
            mat("indicator_amber", (0.9, 0.5, 0.05), 0.3, textured=False), bevel=0.03)
        box("bus_taillight", (sx * hw * 0.74, hl + 0.02, 1.15), (0.3, 0.06, 0.62),
            m["taillight"], bevel=0.04)
        tube("bus_mirror_arm", (sx * hw, -hl + 0.25, 2.55),
             (sx * (hw + 0.3), -hl - 0.12, 2.5), 0.025, m["black_plastic"], vertices=8)
        box("bus_mirror", (sx * (hw + 0.32), -hl - 0.12, 2.32), (0.09, 0.2, 0.42),
            m["black_plastic"], bevel=0.03)
        tube("bus_wiper", (sx * 0.45, -hl - 0.09, 1.62), (sx * 0.85, -hl - 0.09, 2.25),
             0.016, m["black_plastic"], vertices=6)
    box("bus_grille", (0, -hl - 0.03, 0.82), (1.15, 0.07, 0.42),
        m["black_plastic"], bevel=0.04)
    box("bus_front_plate", (0, -hl - 0.06, 0.5), (0.55, 0.03, 0.16), m["white"])
    box("bus_rear_plate", (0, hl + 0.04, 0.72), (0.55, 0.03, 0.16), m["white"])
    box("bus_rear_window", (0, hl + 0.02, 2.25), (1.7, 0.06, 0.95), m["glass_dark"])
    # Passenger door (left side, front) with glass panels + steps.
    box("bus_door", (hw + 0.02, -hl + 1.05, 1.35), (0.06, 1.15, 2.35), paint, bevel=0.02)
    box("bus_door_glass", (hw + 0.06, -hl + 1.05, 1.95), (0.04, 0.95, 1.05), m["glass_dark"])
    box("bus_door_split", (hw + 0.06, -hl + 1.05, 1.35), (0.04, 0.05, 2.35), m["steel"])
    # Interior hint: rows of seat backs visible through glass + driver area.
    seat_mat = mat("fabric_bus_seat", (0.10, 0.22, 0.45), 0.95)
    seats = []
    for row in range(8):
        for sx in (-0.72, -0.25, 0.25, 0.72):
            seats.append(((sx * 1.45, -hl + 2.3 + row * 0.95, 1.02), (0.52, 0.14, 0.85)))
    merged_boxes("bus_seat_backs", seats, seat_mat, bevel=0.04)
    _seat("bus_driver_seat", (-0.72, -hl + 1.15, 0.98), seat_mat, width=0.58)
    rim = torus("steering_rim", (-0.72, -hl + 0.72, 1.42), 0.26, 0.032,
                m["black_plastic"], rot=(math.radians(62), 0, 0), major_seg=28, minor_seg=8)
    column = tube("steering_column", (-0.72, -hl + 0.45, 1.15),
                  (-0.72, -hl + 0.70, 1.40), 0.04, m["steel"], vertices=10)
    join_objects([rim, column], "steering_wheel")
    box("bus_dash", (0, -hl + 0.55, 1.28), (W - 0.5, 0.5, 0.4),
        mat("plastic_dash", (0.07, 0.07, 0.08), 0.7), bevel=0.08)
    # Roof AC pod + emergency hatch + wheels.
    box("bus_roof_ac", (0, 0.4, H + 0.16), (1.5, 4.6, 0.3), m["alu"], bevel=0.09)
    merged_boxes("bus_roof_ac_vents",
                 [((0, -1.2 + i * 0.8, H + 0.33), (1.2, 0.4, 0.04)) for i in range(5)],
                 m["steel"])
    for name, sx, wy in (("wheel_FL", 1, -3.55), ("wheel_FR", -1, -3.55),
                         ("wheel_RL", 1, 3.35), ("wheel_RR", -1, 3.35)):
        cyl(name + "_arch", (sx * (hw - 0.02), wy, 0.52), 0.62, 0.06,
            m["black_plastic"], rot=(0, math.radians(90), 0), vertices=28)
        _wheel(name, (sx * (hw - 0.16), wy, 0.52), 0.52, 0.34)


# --------------------------------------------------------------------------
# People 15-20. A-pose, 1.70 m, front faces -Y. Named nodes:
# head, torso, arm_L, arm_R, leg_L, leg_R (L = character's left = +X).
# Clothing/accessories are joined into the part they belong to, materials
# preserved, so a simple bone-less part animation or Mixamo-style retarget
# by name both work.
# --------------------------------------------------------------------------
def _person(spec):
    m = M()
    skin = mat(spec.get("skin_name", "skin_tone"), spec.get("skin", (0.55, 0.36, 0.24)),
               0.65, textured=False)
    top = spec["top_mat"]
    bottom = spec["bottom_mat"]
    sleeve = spec.get("sleeve_mat", top)
    shoe = spec.get("shoe_mat", mat("leather_shoe_black", (0.04, 0.035, 0.03), 0.45))
    H = 1.70
    shoulder_z, hip_z = 1.42, 0.90

    # --- head (joined: skull, face features, hair/headwear) ---
    head_parts = [
        sphere("head_skull", (0, 0, H - 0.135), (0.096, 0.106, 0.126), skin,
               segments=28, rings=20),
        cyl("neck", (0, 0.005, 1.455), 0.052, 0.13, skin, vertices=16),
        sphere("nose", (0, -0.105, H - 0.155), (0.020, 0.028, 0.034), skin,
               segments=12, rings=8),
    ]
    for sx in (-1, 1):
        head_parts.append(sphere("ear", (sx * 0.096, 0.005, H - 0.145),
                                 (0.016, 0.026, 0.034), skin, segments=10, rings=8))
        head_parts.append(sphere("eye", (sx * 0.036, -0.097, H - 0.125),
                                 (0.0135, 0.010, 0.009),
                                 mat("eye_dark", (0.02, 0.015, 0.01), 0.25, textured=False),
                                 segments=10, rings=8))
        head_parts.append(box("brow", (sx * 0.037, -0.100, H - 0.098),
                              (0.034, 0.010, 0.008), m["hair"]))
    head_parts.append(box("mouth", (0, -0.100, H - 0.215), (0.038, 0.010, 0.009),
                          mat("lips", (0.45, 0.22, 0.18), 0.6, textured=False)))
    if spec.get("beard"):
        head_parts.append(sphere("beard", (0, -0.045, H - 0.225),
                                 (0.082, 0.075, 0.085), m["hair"], segments=20, rings=14))
    headwear = spec.get("headwear", "hair")
    if headwear == "hair":
        head_parts.append(sphere("hair", (0, 0.022, H - 0.105), (0.100, 0.108, 0.122),
                                 m["hair"], segments=28, rings=20))
        # Re-expose the face: a skin-tone face plate slightly proud of hair.
        head_parts.append(sphere("face", (0, -0.030, H - 0.150), (0.088, 0.082, 0.112),
                                 skin, segments=24, rings=18))
    elif headwear == "cap_prayer":
        head_parts.append(cyl("prayer_cap", (0, 0.008, H - 0.055), 0.098, 0.085,
                              mat("fabric_cap_white", (0.93, 0.92, 0.88), 0.9),
                              vertices=24))
        head_parts.append(torus("prayer_cap_band", (0, 0.008, H - 0.095), 0.098, 0.012,
                                mat("fabric_cap_band", (0.75, 0.72, 0.62), 0.9),
                                major_seg=24, minor_seg=6))
    elif headwear == "hijab":
        hijab = spec["hijab_mat"]
        head_parts.append(sphere("hijab_head", (0, 0.018, H - 0.125),
                                 (0.112, 0.120, 0.140), hijab, segments=28, rings=20))
        head_parts.append(sphere("face", (0, -0.038, H - 0.150), (0.080, 0.078, 0.108),
                                 skin, segments=24, rings=18))
        # Drape over neck/shoulders/chest.
        head_parts.append(cyl("hijab_drape", (0, 0.01, 1.36), 0.185, 0.34, hijab,
                              vertices=24, radius2=0.125))
    elif headwear == "cap_peak":
        cap_mat = spec["cap_mat"]
        head_parts.append(sphere("cap_crown", (0, 0.012, H - 0.075),
                                 (0.102, 0.110, 0.085), cap_mat, segments=24, rings=16))
        head_parts.append(box("cap_peak", (0, -0.145, H - 0.105), (0.15, 0.13, 0.018),
                              cap_mat, bevel=0.008, rot=(math.radians(8), 0, 0)))
        head_parts.append(sphere("hair_back", (0, 0.045, H - 0.135),
                                 (0.098, 0.085, 0.105), m["hair"], segments=20, rings=14))
        head_parts.append(sphere("face", (0, -0.032, H - 0.155), (0.088, 0.080, 0.110),
                                 skin, segments=24, rings=18))
    join_objects(head_parts, "head")

    # --- torso (joined: body form + top clothing + extras) ---
    torso_parts = [
        sphere("hips", (0, 0, hip_z + 0.02), (0.165, 0.115, 0.14), bottom,
               segments=24, rings=16),
        cyl("torso_core", (0, 0, (hip_z + shoulder_z) / 2 + 0.04), 0.175,
            shoulder_z - hip_z + 0.12, top, vertices=24, radius2=0.195),
        sphere("chest", (0, -0.01, shoulder_z - 0.10), (0.195, 0.125, 0.17), top,
               segments=24, rings=16),
        sphere("shoulders", (0, 0, shoulder_z), (0.215, 0.115, 0.095), top,
               segments=24, rings=16),
    ]
    # Flatten torso front-to-back.
    for part in torso_parts[1:2]:
        part.scale.y = 0.72
        bpy.ops.object.select_all(action="DESELECT")
        part.select_set(True)
        bpy.context.view_layer.objects.active = part
        bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    style = spec.get("top_style", "shirt")
    if style == "kameez":
        # Long tunic skirt to mid-thigh, side slits suggested by panels,
        # button placket, collar band, chest pocket.
        torso_parts.append(cyl("kameez_skirt", (0, 0, 0.82), 0.205, 0.42, top,
                               vertices=24, radius2=0.175))
        torso_parts[-1].scale.y = 0.74
        bpy.ops.object.select_all(action="DESELECT")
        torso_parts[-1].select_set(True)
        bpy.context.view_layer.objects.active = torso_parts[-1]
        bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
        torso_parts.append(box("kameez_placket", (0, -0.132, 1.30), (0.055, 0.02, 0.34),
                               spec.get("trim_mat", top)))
        for i in range(4):
            torso_parts.append(sphere("kameez_button", (0, -0.148, 1.42 - i * 0.09),
                                      (0.011, 0.008, 0.011), m["white"],
                                      segments=8, rings=6))
        torso_parts.append(torus("kameez_collar", (0, 0, 1.485), 0.068, 0.018,
                                 spec.get("trim_mat", top), major_seg=20, minor_seg=6))
        torso_parts.append(box("kameez_pocket", (0.10, -0.125, 1.28),
                               (0.09, 0.018, 0.11), spec.get("trim_mat", top)))
        if spec.get("waistcoat_mat"):
            wc = spec["waistcoat_mat"]
            for sx in (-1, 1):  # open-front waistcoat panels
                torso_parts.append(box("waistcoat_panel", (sx * 0.115, -0.085, 1.17),
                                       (0.15, 0.10, 0.52), wc, bevel=0.03,
                                       rot=(0, sx * math.radians(10), 0)))
            torso_parts.append(box("waistcoat_back", (0, 0.105, 1.17),
                                   (0.34, 0.07, 0.52), wc, bevel=0.03))
            for i in range(3):
                torso_parts.append(sphere("waistcoat_button",
                                          (-0.045, -0.145, 1.32 - i * 0.13),
                                          (0.012, 0.009, 0.012), m["chrome"],
                                          segments=8, rings=6))
    elif style == "abaya":
        # Full-length loose robe over the whole body (legs exist beneath).
        robe = cyl("abaya_robe", (0, 0, 0.78), 0.30, 1.42, top, vertices=28, radius2=0.20)
        robe.scale.y = 0.78
        bpy.ops.object.select_all(action="DESELECT")
        robe.select_set(True)
        bpy.context.view_layer.objects.active = robe
        bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
        torso_parts.append(robe)
        torso_parts.append(box("abaya_front_trim", (0, -0.205, 0.95),
                               (0.035, 0.02, 1.15), spec.get("trim_mat", top)))
        for i in range(5):  # discreet front buttons
            torso_parts.append(sphere("abaya_button", (0, -0.222, 1.38 - i * 0.16),
                                      (0.010, 0.008, 0.010),
                                      spec.get("trim_mat", top), segments=8, rings=6))
    elif style in ("shirt", "uniform", "coat"):
        # Collar, button line, chest pocket(s).
        torso_parts.append(torus("shirt_collar", (0, 0, 1.485), 0.070, 0.020,
                                 spec.get("trim_mat", top), major_seg=20, minor_seg=6))
        torso_parts.append(box("shirt_placket", (0, -0.140, 1.16), (0.05, 0.018, 0.52),
                               spec.get("trim_mat", top)))
        for i in range(5):
            torso_parts.append(sphere("shirt_button", (0, -0.155, 1.38 - i * 0.11),
                                      (0.010, 0.008, 0.010), m["white"],
                                      segments=8, rings=6))
        torso_parts.append(box("chest_pocket", (0.105, -0.128, 1.30),
                               (0.095, 0.018, 0.11), spec.get("trim_mat", top)))
        if spec.get("tie_mat"):
            torso_parts.append(box("tie_knot", (0, -0.145, 1.455), (0.045, 0.03, 0.06),
                                   spec["tie_mat"], bevel=0.01))
            torso_parts.append(box("tie_blade", (0, -0.152, 1.22), (0.065, 0.018, 0.42),
                                   spec["tie_mat"], bevel=0.008))
            torso_parts.append(box("tie_tip", (0, -0.152, 0.985), (0.05, 0.018, 0.07),
                                   spec["tie_mat"], rot=(0, 0, math.radians(45))))
        if style == "coat":  # doctor's white coat: open panels, lapels, pockets
            for sx in (-1, 1):
                torso_parts.append(box("coat_panel", (sx * 0.125, -0.088, 1.02),
                                       (0.16, 0.10, 0.86), top, bevel=0.03,
                                       rot=(0, sx * math.radians(9), 0)))
                torso_parts.append(box("coat_lapel", (sx * 0.075, -0.135, 1.40),
                                       (0.085, 0.025, 0.22), top,
                                       rot=(0, 0, sx * math.radians(18))))
                torso_parts.append(box("coat_pocket", (sx * 0.135, -0.135, 0.82),
                                       (0.11, 0.02, 0.13), spec.get("trim_mat", top)))
            torso_parts.append(box("coat_back", (0, 0.11, 1.02), (0.36, 0.07, 0.86),
                                   top, bevel=0.03))
        if spec.get("belt_mat"):
            torso_parts.append(cyl("belt", (0, 0, 0.965), 0.185, 0.055,
                                   spec["belt_mat"], vertices=24))
            torso_parts[-1].scale.y = 0.74
            bpy.ops.object.select_all(action="DESELECT")
            torso_parts[-1].select_set(True)
            bpy.context.view_layer.objects.active = torso_parts[-1]
            bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
            torso_parts.append(box("belt_buckle", (0, -0.145, 0.965),
                                   (0.075, 0.02, 0.045), m["chrome"]))
        if spec.get("badge_mat"):  # police chest badge + shoulder epaulettes
            torso_parts.append(cyl("chest_badge", (-0.105, -0.145, 1.33), 0.032, 0.015,
                                   spec["badge_mat"], rot=(math.radians(90), 0, 0),
                                   vertices=16))
            for sx in (-1, 1):
                torso_parts.append(box("epaulette", (sx * 0.185, 0, 1.475),
                                       (0.13, 0.09, 0.025), spec["badge_mat"], bevel=0.01))
        if spec.get("name_tag"):
            torso_parts.append(box("name_tag", (-0.105, -0.142, 1.36),
                                   (0.10, 0.015, 0.035), m["white"]))
    if spec.get("stethoscope"):
        tube_mat = mat("rubber_stethoscope", (0.05, 0.05, 0.07), 0.6, textured=False)
        for sx in (-1, 1):
            torso_parts.append(tube("stethoscope_tube", (sx * 0.055, -0.06, 1.50),
                                    (sx * 0.13, -0.13, 1.28), 0.011, tube_mat, vertices=8))
            torso_parts.append(tube("stethoscope_tube", (sx * 0.13, -0.13, 1.28),
                                    (0.02, -0.16, 1.12), 0.011, tube_mat, vertices=8))
        torso_parts.append(cyl("stethoscope_chestpiece", (0.02, -0.17, 1.09), 0.032,
                               0.02, m["chrome"], rot=(math.radians(90), 0, 0), vertices=16))
    join_objects(torso_parts, "torso")

    # --- arms (A-pose) and legs, joined per limb ---
    for side, sx in (("L", 1), ("R", -1)):
        shoulder = (sx * 0.205, 0, shoulder_z - 0.02)
        elbow = (sx * 0.415, -0.01, 1.175)
        wrist = (sx * 0.575, -0.02, 0.975)
        arm_parts = [
            sphere("shoulder_ball", shoulder, (0.082, 0.082, 0.082), sleeve,
                   segments=18, rings=12),
            tube("upper_arm", shoulder, elbow, 0.062, sleeve, vertices=16, radius2=0.052),
            sphere("elbow_ball", elbow, (0.052, 0.052, 0.052),
                   sleeve if spec.get("long_sleeves", True) else skin,
                   segments=14, rings=10),
            tube("forearm", elbow, wrist, 0.050,
                 sleeve if spec.get("long_sleeves", True) else skin,
                 vertices=16, radius2=0.040),
            sphere("hand", (sx * 0.615, -0.025, 0.925), (0.038, 0.020, 0.075), skin,
                   segments=16, rings=12),
            sphere("thumb", (sx * 0.585, -0.055, 0.945), (0.014, 0.014, 0.032), skin,
                   segments=10, rings=8),
        ]
        if spec.get("cuff_mat"):
            arm_parts.append(tube("cuff", (sx * 0.545, -0.018, 1.015), wrist,
                                  0.052, spec["cuff_mat"], vertices=14))
        join_objects(arm_parts, "arm_" + side)

        hip = (sx * 0.098, 0, hip_z)
        knee = (sx * 0.108, -0.005, 0.485)
        ankle = (sx * 0.108, 0.0, 0.115)
        leg_r = spec.get("leg_radius", 0.082)
        leg_parts = [
            tube("thigh", hip, knee, leg_r, bottom, vertices=18,
                 radius2=leg_r * 0.82),
            sphere("knee_ball", knee, (leg_r * 0.82,) * 3, bottom, segments=14, rings=10),
            tube("shin", knee, ankle, leg_r * 0.78, bottom, vertices=18,
                 radius2=leg_r * 0.55),
        ]
        if spec.get("shalwar_cuff"):
            leg_parts.append(cyl("shalwar_cuff", (sx * 0.108, 0, 0.14), 0.062, 0.09,
                                 spec.get("trim_mat", bottom), vertices=16))
        # Shoe/sandal pointing forward (-Y).
        leg_parts.append(box("shoe", (sx * 0.108, -0.055, 0.045), (0.095, 0.27, 0.09),
                             shoe, bevel=0.035))
        leg_parts.append(box("shoe_sole", (sx * 0.108, -0.055, 0.012),
                             (0.10, 0.285, 0.025), m["rubber"], bevel=0.01))
        if spec.get("shoe_laces"):
            for i in range(3):
                leg_parts.append(box("shoe_lace", (sx * 0.108, -0.10 + i * 0.045, 0.095),
                                     (0.06, 0.018, 0.012), m["white"]))
        join_objects(leg_parts, "leg_" + side)


def build_person_man_shalwar_kameez():
    _person(dict(
        top_mat=mat("fabric_kameez_cream", (0.88, 0.84, 0.74), 0.95),
        trim_mat=mat("fabric_kameez_trim", (0.78, 0.72, 0.60), 0.95),
        bottom_mat=mat("fabric_shalwar_cream", (0.85, 0.81, 0.71), 0.95),
        waistcoat_mat=mat("fabric_waistcoat_navy", (0.06, 0.09, 0.22), 0.9),
        top_style="kameez", headwear="cap_prayer", beard=True,
        leg_radius=0.098, shalwar_cuff=True,
        shoe_mat=mat("leather_peshawari_brown", (0.35, 0.20, 0.10), 0.6)))


def build_person_woman_abaya():
    abaya = mat("fabric_abaya_black", (0.035, 0.035, 0.04), 0.95)
    _person(dict(
        skin=(0.62, 0.43, 0.30), skin_name="skin_tone_light",
        top_mat=abaya, sleeve_mat=abaya,
        trim_mat=mat("fabric_abaya_trim", (0.45, 0.36, 0.18), 0.8),
        bottom_mat=abaya, top_style="abaya", headwear="hijab", hijab_mat=abaya,
        leg_radius=0.085,
        shoe_mat=mat("leather_shoe_black", (0.04, 0.035, 0.03), 0.45)))


def build_person_office_man():
    _person(dict(
        top_mat=mat("fabric_shirt_white", (0.93, 0.93, 0.92), 0.9),
        trim_mat=mat("fabric_shirt_trim", (0.85, 0.86, 0.88), 0.9),
        bottom_mat=mat("fabric_trouser_charcoal", (0.14, 0.14, 0.16), 0.92),
        tie_mat=mat("fabric_tie_navy", (0.05, 0.10, 0.35), 0.7),
        belt_mat=mat("leather_belt_black", (0.04, 0.03, 0.03), 0.5),
        top_style="shirt", headwear="hair", beard=False,
        cuff_mat=mat("fabric_shirt_trim", (0.85, 0.86, 0.88), 0.9),
        shoe_laces=True))


def build_person_cashier():
    uniform = mat("fabric_uniform_teal", (0.03, 0.42, 0.40), 0.9)
    _person(dict(
        top_mat=uniform, sleeve_mat=uniform,
        trim_mat=mat("fabric_uniform_trim", (0.02, 0.30, 0.29), 0.9),
        bottom_mat=mat("fabric_trouser_black", (0.06, 0.06, 0.07), 0.92),
        belt_mat=mat("leather_belt_black", (0.04, 0.03, 0.03), 0.5),
        top_style="uniform", headwear="cap_peak", cap_mat=uniform,
        name_tag=True, shoe_laces=True))


def build_person_police():
    uniform = mat("fabric_police_navy", (0.05, 0.08, 0.20), 0.9)
    _person(dict(
        top_mat=uniform, sleeve_mat=uniform,
        trim_mat=mat("fabric_police_trim", (0.04, 0.06, 0.15), 0.9),
        bottom_mat=mat("fabric_police_trouser", (0.05, 0.07, 0.18), 0.92),
        belt_mat=mat("leather_belt_black", (0.04, 0.03, 0.03), 0.5),
        badge_mat=mat("metal_badge_gold", (0.80, 0.62, 0.20), 0.3, 0.9, textured=False),
        top_style="uniform", headwear="cap_peak", cap_mat=uniform,
        beard=True, shoe_laces=True))


def build_person_doctor():
    coat = mat("fabric_coat_white", (0.94, 0.94, 0.93), 0.9)
    _person(dict(
        skin=(0.58, 0.39, 0.26),
        top_mat=coat, sleeve_mat=coat,
        trim_mat=mat("fabric_coat_trim", (0.86, 0.87, 0.88), 0.9),
        bottom_mat=mat("fabric_trouser_grey", (0.30, 0.31, 0.34), 0.92),
        belt_mat=mat("leather_belt_brown", (0.30, 0.18, 0.09), 0.5),
        top_style="coat", headwear="hair", stethoscope=True, name_tag=True,
        shoe_laces=True))


# --------------------------------------------------------------------------
# Props 21-30
# --------------------------------------------------------------------------
def build_prop_tree():
    """Branched street tree: tapered trunk, recursive branches, leaf cards
    plus soft canopy blobs so it reads full from every angle."""
    import random
    rng = random.Random(42)  # deterministic CI builds
    m = M()
    # Trunk with root flare.
    cyl("tree_trunk", (0, 0, 1.35), 0.30, 2.7, m["bark"], vertices=14, radius2=0.17)
    for i in range(6):
        ang = i * math.tau / 6
        tube("tree_root", (0, 0, 0.35),
             (math.cos(ang) * 0.55, math.sin(ang) * 0.55, 0.02), 0.09, m["bark"],
             vertices=8, radius2=0.03)
    leaf_points = []

    def branch(start, direction, length, radius, depth):
        end = Vector(start) + Vector(direction) * length
        tube("tree_branch", tuple(start), tuple(end), radius, m["bark"],
             vertices=8, radius2=radius * 0.62)
        if depth == 0:
            leaf_points.append(tuple(end))
            return
        for _ in range(3 if depth > 1 else 2):
            d = Vector(direction)
            d.x += rng.uniform(-0.55, 0.55)
            d.y += rng.uniform(-0.55, 0.55)
            d.z += rng.uniform(0.05, 0.5)
            d.normalize()
            branch(tuple(end), tuple(d), length * rng.uniform(0.62, 0.78),
                   radius * 0.6, depth - 1)
        leaf_points.append(tuple(end))

    for i in range(5):
        ang = i * math.tau / 5 + 0.4
        branch((0, 0, 2.45), (math.cos(ang) * 0.62, math.sin(ang) * 0.62, 0.85),
               1.55, 0.115, 3)
    branch((0, 0, 2.6), (0.08, -0.05, 1.0), 1.7, 0.13, 3)
    # Leaf cards: crossed planes at branch tips, two greens.
    for mat_key, subset in (("leaf", leaf_points[::2]), ("leaf_light", leaf_points[1::2])):
        bm = bmesh.new()
        for (x, y, z) in subset:
            for _ in range(7):
                cx = x + rng.uniform(-0.55, 0.55)
                cy = y + rng.uniform(-0.55, 0.55)
                cz = z + rng.uniform(-0.35, 0.45)
                s = rng.uniform(0.34, 0.55)
                rot = Matrix.Rotation(rng.uniform(0, math.tau), 4, "Z") @ \
                    Matrix.Rotation(rng.uniform(-0.7, 0.7), 4, "X")
                for plane_rot in (rot, rot @ Matrix.Rotation(math.pi / 2, 4, "Y")):
                    ret = bmesh.ops.create_grid(bm, x_segments=1, y_segments=1, size=s)
                    mtx = Matrix.Translation((cx, cy, cz)) @ plane_rot
                    bmesh.ops.transform(bm, matrix=mtx, verts=ret["verts"])
        mesh = bpy.data.meshes.new("tree_leaf_cards")
        bm.to_mesh(mesh)
        bm.free()
        obj = bpy.data.objects.new("tree_leaf_cards", mesh)
        _link(obj)
        leaf_mat = m[mat_key]
        # Double-sided foliage.
        try:
            leaf_mat.use_backface_culling = False
        except Exception:
            pass
        obj.data.materials.append(leaf_mat)
    # A few low-poly canopy masses inside the cards for volume/shadow.
    for (x, y, z, s) in ((0, 0, 4.6, 1.55), (1.15, 0.4, 4.0, 1.05),
                         (-1.15, -0.3, 4.1, 1.1), (0.3, -1.1, 4.2, 1.0),
                         (-0.4, 1.1, 4.3, 1.0), (0, 0, 5.5, 1.05)):
        sphere("tree_canopy_mass", (x, y, z), (s, s * 0.92, s * 0.78),
               m["leaf"], segments=14, rings=10)
    # Planter ring + mulch so it can sit on pavement.
    cyl("tree_planter_ring", (0, 0, 0.16), 0.95, 0.32, m["concrete"], vertices=24)
    cyl("tree_mulch", (0, 0, 0.30), 0.82, 0.06,
        mat("soil_dark", (0.16, 0.10, 0.06), 1.0), vertices=24)


def build_prop_street_lamp():
    m = M()
    cyl("lamp_base", (0, 0, 0.35), 0.24, 0.7, m["steel"], vertices=20, radius2=0.17)
    cyl("lamp_pole", (0, 0, 3.1), 0.085, 5.6, m["steel"], vertices=16, radius2=0.06)
    # Curved outreach arm (segmented arc) over the road (-Y).
    pts = [(0, 0, 5.85), (0, -0.45, 6.08), (0, -0.95, 6.22), (0, -1.45, 6.26)]
    for a, b in zip(pts, pts[1:]):
        tube("lamp_arm", a, b, 0.05, m["steel"], vertices=12)
    # LED head: housing, lens, photocell nub.
    box("lamp_head", (0, -1.72, 6.24), (0.34, 0.85, 0.13), m["steel"], bevel=0.05)
    box("lamp_lens", (0, -1.74, 6.16), (0.27, 0.72, 0.045), m["lamp_on"], bevel=0.02)
    cyl("lamp_photocell", (0, -1.45, 6.35), 0.045, 0.07, m["black_plastic"], vertices=10)
    # Access door + base bolts.
    box("lamp_access_door", (0, -0.20, 0.42), (0.22, 0.04, 0.5), m["steel"], bevel=0.02)
    merged_cones("lamp_base_bolts",
                 [((math.cos(i * math.tau / 4 + 0.4) * 0.20,
                    math.sin(i * math.tau / 4 + 0.4) * 0.20, 0.05), 0.028, 0.1)
                  for i in range(4)], m["chrome"], segments=8)


def build_prop_traffic_light():
    m = M()
    cyl("traffic_base", (0, 0, 0.3), 0.26, 0.6, m["steel"], vertices=18, radius2=0.18)
    cyl("traffic_pole", (0, 0, 2.2), 0.09, 4.4, m["steel"], vertices=16, radius2=0.07)
    # Horizontal mast arm with a second head over the lane.
    tube("traffic_mast", (0, 0, 4.32), (0, -2.6, 4.32), 0.055, m["steel"], vertices=12)
    tube("traffic_mast_brace", (0, 0, 3.55), (0, -1.7, 4.30), 0.03, m["steel"], vertices=8)

    def head(prefix, loc, lit):
        x, y, z = loc
        box(prefix + "_housing", loc, (0.38, 0.30, 1.05), m["black_plastic"], bevel=0.05)
        box(prefix + "_backplate", (x, y + 0.13, z), (0.52, 0.04, 1.2),
            mat("paint_signal_yellow", (0.85, 0.65, 0.05), 0.5), bevel=0.02)
        colours = [("red", (0.75, 0.03, 0.03)), ("amber", (0.9, 0.55, 0.04)),
                   ("green", (0.03, 0.65, 0.15))]
        for i, (cname, col) in enumerate(colours):
            lz = z + 0.34 - i * 0.34
            is_lit = (cname == lit)
            lens = mat("signal_" + cname + ("_lit" if is_lit else "_dim"),
                       col if is_lit else tuple(c * 0.25 for c in col), 0.25,
                       emission=col if is_lit else None,
                       emission_strength=2.2 if is_lit else 0.0, textured=False)
            cyl(prefix + "_lens_" + cname, (x, y - 0.16, lz), 0.115, 0.05, lens,
                rot=(math.radians(90), 0, 0), vertices=20)
            # Visor hood over each lens.
            box(prefix + "_visor", (x, y - 0.24, lz + 0.10), (0.30, 0.26, 0.03),
                m["black_plastic"], rot=(math.radians(24), 0, 0))
    head("traffic_head_pole", (0, -0.28, 3.55), "green")
    tube("traffic_head_drop", (0, -2.6, 4.32), (0, -2.6, 4.05), 0.035, m["steel"],
         vertices=8)
    head("traffic_head_mast", (0, -2.6, 3.45), "green")
    # Pedestrian signal + push button box.
    box("ped_signal", (0.30, -0.10, 2.45), (0.34, 0.22, 0.62), m["black_plastic"],
        bevel=0.04)
    box("ped_signal_hand", (0.30, -0.22, 2.60), (0.20, 0.03, 0.20),
        mat("signal_ped_red", (0.8, 0.15, 0.05), 0.3, emission=(0.9, 0.2, 0.05),
            emission_strength=1.4, textured=False))
    box("ped_signal_walk", (0.30, -0.22, 2.32), (0.20, 0.03, 0.20),
        mat("signal_ped_dim", (0.06, 0.10, 0.08), 0.4, textured=False))
    box("ped_button_box", (0, -0.16, 1.15), (0.20, 0.10, 0.30), m["alu"], bevel=0.03)
    cyl("ped_button", (0, -0.22, 1.18), 0.035, 0.03, m["chrome"],
        rot=(math.radians(90), 0, 0), vertices=12)


def build_prop_bus_stop():
    m = M()
    frame = mat("metal_frame_teal", (0.04, 0.32, 0.34), 0.4, 0.7)
    box("busstop_slab", (0, 0, 0.07), (4.6, 2.0, 0.14), m["paving"])
    for sx in (-1.95, 1.95):
        for sy in (-0.72, 0.72):
            cyl("busstop_post", (sx, sy, 1.32), 0.055, 2.5, frame, vertices=14)
    # Curved-look roof: three angled panels + fascia with sign.
    box("busstop_roof_mid", (0, 0, 2.72), (4.5, 1.05, 0.07), frame, bevel=0.02)
    box("busstop_roof_front", (0, -0.78, 2.60), (4.5, 0.75, 0.07), frame,
        rot=(math.radians(22), 0, 0), bevel=0.02)
    box("busstop_roof_back", (0, 0.78, 2.60), (4.5, 0.75, 0.07), frame,
        rot=(math.radians(-22), 0, 0), bevel=0.02)
    box("busstop_fascia", (0, -1.08, 2.42), (4.5, 0.06, 0.34), frame)
    sign_text("busstop_sign", "BUS STOP", (0, -1.14, 2.42), 0.24, m["white"])
    # Glass back + one side panel, ad lightbox on the other end.
    box("busstop_back_glass", (0, 0.72, 1.35), (3.9, 0.04, 1.75), m["glass_clear"])
    merged_boxes("busstop_back_frame",
                 [((-1.95 + i * 1.3, 0.72, 1.35), (0.06, 0.06, 1.85)) for i in range(4)]
                 + [((0, 0.72, 2.28), (3.95, 0.06, 0.07)),
                    ((0, 0.72, 0.45), (3.95, 0.06, 0.07))], frame)
    box("busstop_side_glass", (-1.95, 0, 1.35), (0.04, 1.4, 1.75), m["glass_clear"])
    box("busstop_ad_box", (2.28, 0, 1.35), (0.16, 1.25, 1.95), frame, bevel=0.03)
    box("busstop_ad_poster", (2.18, 0, 1.35), (0.03, 1.05, 1.7),
        mat("poster_ad", (0.85, 0.55, 0.10), 0.5, emission=(0.6, 0.38, 0.08),
            emission_strength=0.35))
    # Bench: slatted seat + back, steel legs, armrest dividers.
    slats = [((0, -0.28 + i * 0.16, 0.62), (3.7, 0.13, 0.045)) for i in range(4)]
    slats += [((0, 0.42, 0.92 + i * 0.18), (3.7, 0.04, 0.13)) for i in range(3)]
    merged_boxes("busstop_bench_slats", slats, m["wood"])
    for sx in (-1.7, 0, 1.7):
        box("busstop_bench_leg", (sx, 0.02, 0.32), (0.07, 0.62, 0.58), frame)
        tube("busstop_armrest", (sx, -0.32, 0.88), (sx, 0.34, 0.88), 0.028, frame,
             vertices=10)
    # Route flag pole beside the shelter.
    cyl("busstop_flag_pole", (-2.75, -0.6, 1.6), 0.04, 3.2, m["steel"], vertices=12)
    box("busstop_flag", (-2.75, -0.6, 2.95), (0.62, 0.05, 0.5), m["blue"], bevel=0.02)
    sign_text("busstop_flag_text", "BUS", (-2.75, -0.65, 2.95), 0.26, m["white"])
    cyl("busstop_bin", (2.85, -0.55, 0.42), 0.26, 0.84,
        mat("metal_bin_green", (0.05, 0.35, 0.18), 0.5, 0.6), vertices=18, radius2=0.22)


def build_prop_bench_planter():
    m = M()
    # Two planters flanking a slatted bench.
    for sx in (-1.55, 1.55):
        box("planter_box", (sx, 0, 0.32), (1.05, 0.85, 0.64), m["concrete"], bevel=0.04)
        box("planter_rim", (sx, 0, 0.66), (1.14, 0.94, 0.09), m["concrete_dark"], bevel=0.02)
        box("planter_soil", (sx, 0, 0.68), (0.95, 0.75, 0.05),
            mat("soil_dark", (0.16, 0.10, 0.06), 1.0))
        # Shrub: clustered spheres + flower dots.
        for (dx, dy, dz, s) in ((0, 0, 1.02, 0.42), (-0.28, 0.12, 0.9, 0.3),
                                (0.28, -0.1, 0.92, 0.32), (0.05, 0.22, 1.18, 0.3)):
            sphere("planter_shrub", (sx + dx, dy, dz), (s, s * 0.9, s * 0.8),
                   m["leaf"], segments=14, rings=10)
        import random
        rng = random.Random(int(sx * 100) + 7)
        flowers = []
        for _ in range(26):
            ang, rr = rng.uniform(0, math.tau), rng.uniform(0.15, 0.48)
            flowers.append(((sx + math.cos(ang) * rr, math.sin(ang) * rr * 0.8,
                             rng.uniform(0.95, 1.32)), (0.055, 0.055, 0.055)))
        merged_boxes("planter_flowers", flowers,
                     mat("flower_pink", (0.85, 0.35, 0.55), 0.8, textured=False))
    # Bench between planters.
    seat_slats = [((0, -0.26 + i * 0.145, 0.47), (2.0, 0.115, 0.045)) for i in range(4)]
    back_slats = [((0, 0.30 + i * 0.035, 0.72 + i * 0.19), (2.0, 0.04, 0.13))
                  for i in range(3)]
    merged_boxes("bench_seat_slats", seat_slats, m["wood"])
    merged_boxes("bench_back_slats", back_slats, m["wood_dark"])
    for sx in (-0.88, 0.88):  # cast-iron style side frames
        box("bench_side_leg_front", (sx, -0.24, 0.24), (0.07, 0.09, 0.48), m["steel"])
        box("bench_side_leg_back", (sx, 0.34, 0.55), (0.07, 0.09, 1.1), m["steel"],
            rot=(math.radians(-8), 0, 0))
        tube("bench_armrest", (sx, -0.30, 0.68), (sx, 0.30, 0.72), 0.032, m["wood_dark"],
             vertices=10)
        tube("bench_armrest_support", (sx, -0.26, 0.47), (sx, -0.28, 0.68), 0.026,
             m["steel"], vertices=8)
    box("bench_ground_slab", (0, 0, 0.035), (4.5, 1.5, 0.07), m["paving"])


_PRODUCT_COLOURS = [(0.75, 0.15, 0.10), (0.10, 0.45, 0.75), (0.15, 0.60, 0.25),
                    (0.90, 0.65, 0.10), (0.55, 0.25, 0.65), (0.90, 0.45, 0.10),
                    (0.85, 0.85, 0.82), (0.20, 0.20, 0.22)]


def _product_mats():
    return [mat("product_pack_%d" % i, c, 0.55) for i, c in enumerate(_PRODUCT_COLOURS)]


def build_prop_mart_shelf():
    """Double-sided gondola shelving stocked with colourful product packs."""
    import random
    rng = random.Random(11)
    m = M()
    frame = mat("metal_shelf_cream", (0.88, 0.86, 0.80), 0.45, 0.4)
    L, D, H = 3.6, 0.95, 1.85
    box("shelf_base", (0, 0, 0.14), (L, D, 0.28), frame, bevel=0.02)
    box("shelf_kick_plate", (0, -D / 2 - 0.01, 0.09), (L, 0.03, 0.18), m["steel"])
    box("shelf_kick_plate", (0, D / 2 + 0.01, 0.09), (L, 0.03, 0.18), m["steel"])
    for sx in (-L / 2 + 0.05, 0, L / 2 - 0.05):
        box("shelf_upright", (sx, 0, H / 2), (0.09, 0.14, H), frame)
    box("shelf_back_panel", (0, 0, H / 2 + 0.1), (L, 0.05, H - 0.25),
        mat("pegboard_panel", (0.80, 0.78, 0.72), 0.7))
    box("shelf_top_sign", (0, 0, H + 0.16), (2.2, 0.08, 0.34), m["green"], bevel=0.02)
    sign_text("shelf_sign_text", "GROCERY", (0, -0.06, H + 0.16), 0.22, m["white"])
    sign_text("shelf_sign_text_back", "GROCERY", (0, 0.06, H + 0.16), 0.22, m["white"],
              rot=(math.radians(90), 0, math.radians(180)))
    packs = _product_mats()
    shelf_zs = [0.32, 0.72, 1.12, 1.52]
    for side in (-1, 1):
        for zi, z in enumerate(shelf_zs):
            box("shelf_board", (0, side * 0.26, z), (L - 0.08, 0.46, 0.045), frame)
            # Price strip on the shelf edge.
            box("shelf_price_strip", (0, side * 0.50, z + 0.045), (L - 0.1, 0.025, 0.06),
                m["yellow"])
            # Stock: rows of packs/cans/bottles, grouped by colour runs.
            x = -L / 2 + 0.22
            while x < L / 2 - 0.3:
                run = rng.randint(3, 7)
                pm = packs[rng.randrange(len(packs))]
                kind = rng.choice(("box", "box", "can", "bottle"))
                items, cans = [], []
                for _ in range(run):
                    if x >= L / 2 - 0.25:
                        break
                    if kind == "box":
                        w, h = rng.uniform(0.13, 0.2), rng.uniform(0.2, 0.3)
                        items.append(((x + w / 2, side * rng.uniform(0.18, 0.34),
                                       z + 0.025 + h / 2), (w, 0.16, h)))
                        x += w + 0.015
                    elif kind == "can":
                        cans.append(((x + 0.055, side * 0.30, z + 0.09), 0.05, 0.13))
                        cans.append(((x + 0.055, side * 0.17, z + 0.09), 0.05, 0.13))
                        x += 0.125
                    else:
                        cans.append(((x + 0.05, side * 0.30, z + 0.13), 0.042, 0.21))
                        x += 0.115
                if items:
                    merged_boxes("shelf_products", items, pm)
                if cans:
                    merged_cones("shelf_cans", cans, pm, segments=12)
                x += rng.uniform(0.02, 0.12)
    # End cap: hanging snack strips.
    for i in range(4):
        box("shelf_hanging_strip", (L / 2 + 0.06, -0.3 + i * 0.2, 1.25),
            (0.03, 0.15, 0.85), packs[i % len(packs)])


def build_prop_fridge_wall():
    """Supermarket chiller wall: glass doors, lit interior, bottle rows."""
    import random
    rng = random.Random(23)
    m = M()
    W, D, H = 4.8, 0.85, 2.15
    body = mat("metal_fridge_white", (0.90, 0.91, 0.92), 0.35, 0.5)
    box("fridge_body", (0, 0, H / 2), (W, D, H), body, bevel=0.03)
    box("fridge_top_sign", (0, -D / 2 - 0.03, H - 0.17), (W, 0.09, 0.36),
        mat("cladding_drinks_blue", (0.04, 0.30, 0.70), 0.4, 0.3), bevel=0.02)
    sign_text("fridge_sign_text", "COLD DRINKS", (0, -D / 2 - 0.10, H - 0.17), 0.24,
              m["white"])
    box("fridge_kick", (0, -D / 2 - 0.01, 0.09), (W, 0.04, 0.18), m["steel"])
    # Interior cavity glow panel behind the bottles.
    box("fridge_interior", (0, -D / 2 + 0.30, 1.02), (W - 0.25, 0.04, 1.62),
        mat("fridge_light_panel", (0.92, 0.96, 1.0), 0.5, emission=(0.85, 0.92, 1.0),
            emission_strength=0.55, textured=False))
    bottle_mats = [mat("bottle_cola", (0.10, 0.04, 0.03), 0.15, alpha=0.9, textured=False),
                   mat("bottle_lemon", (0.75, 0.80, 0.15), 0.15, alpha=0.85, textured=False),
                   mat("bottle_orange", (0.90, 0.45, 0.05), 0.15, alpha=0.9, textured=False),
                   mat("bottle_water", (0.65, 0.80, 0.90), 0.1, alpha=0.55, textured=False),
                   mat("bottle_milk", (0.94, 0.94, 0.92), 0.4, textured=False)]
    label_mats = _product_mats()
    for zi, z in enumerate((0.28, 0.72, 1.16, 1.58)):
        box("fridge_shelf", (0, -D / 2 + 0.24, z), (W - 0.3, 0.42, 0.035), m["alu"])
        # Two depth rows of bottles with coloured labels, grouped by type.
        x = -W / 2 + 0.32
        while x < W / 2 - 0.35:
            bm_ = bottle_mats[rng.randrange(len(bottle_mats))]
            lm = label_mats[rng.randrange(len(label_mats))]
            run = rng.randint(4, 8)
            bodies, labels, caps = [], [], []
            for _ in range(run):
                if x >= W / 2 - 0.3:
                    break
                for dy in (0.13, 0.30):
                    by = -D / 2 + dy
                    bodies.append(((x, by, z + 0.135), 0.042, 0.23))
                    labels.append(((x, by, z + 0.115), (0.088, 0.088, 0.09)))
                    caps.append(((x, by, z + 0.27), 0.018, 0.035))
                x += 0.105
            if bodies:
                merged_cones("fridge_bottles", bodies, bm_, segments=12)
                merged_boxes("fridge_bottle_labels", labels, lm)
                merged_cones("fridge_bottle_caps", caps, m["red"], segments=8)
            x += 0.05
    # Four glass doors with frames + vertical handles.
    for i in range(4):
        cx = -W / 2 + 0.62 + i * 1.19
        box("fridge_door_glass", (cx, -D / 2 - 0.015, 1.02), (1.08, 0.035, 1.66),
            m["glass_clear"])
        merged_boxes("fridge_door_frame",
                     [((cx - 0.56, -D / 2 - 0.02, 1.02), (0.055, 0.05, 1.72)),
                      ((cx + 0.56, -D / 2 - 0.02, 1.02), (0.055, 0.05, 1.72)),
                      ((cx, -D / 2 - 0.02, 1.88), (1.17, 0.05, 0.06)),
                      ((cx, -D / 2 - 0.02, 0.16), (1.17, 0.05, 0.06))], body)
        cyl("fridge_door_handle", (cx + 0.47, -D / 2 - 0.09, 1.05), 0.018, 0.85,
            m["chrome"], vertices=10)


def build_prop_checkout_counter():
    m = M()
    body = mat("metal_counter_teal", (0.04, 0.38, 0.40), 0.45, 0.4)
    # Main counter with conveyor belt, scanner plate, bagging area.
    box("checkout_body", (0, 0, 0.45), (2.9, 0.85, 0.9), body, bevel=0.03)
    box("checkout_kick", (0, -0.44, 0.08), (2.9, 0.03, 0.16), m["steel"])
    box("checkout_top", (0, 0, 0.93), (3.0, 0.95, 0.06),
        mat("counter_top_steel", (0.72, 0.74, 0.76), 0.3, 0.85), bevel=0.02)
    box("checkout_belt", (-0.75, 0, 0.975), (1.55, 0.62, 0.03),
        mat("rubber_belt", (0.05, 0.05, 0.055), 0.9))
    merged_boxes("checkout_belt_ribs",
                 [((-1.45 + i * 0.14, 0, 0.992), (0.035, 0.6, 0.008)) for i in range(11)],
                 m["steel"])
    box("checkout_scanner_plate", (0.28, 0, 0.972), (0.42, 0.5, 0.025),
        mat("glass_scanner", (0.10, 0.12, 0.14), 0.15, 0.4, textured=False))
    box("checkout_scanner_glow", (0.28, 0, 0.988), (0.3, 0.05, 0.006),
        mat("scanner_red", (0.8, 0.05, 0.05), 0.3, emission=(1, 0.08, 0.08),
            emission_strength=1.6, textured=False))
    # Groceries on the belt + bagged items at the end.
    packs = _product_mats()
    merged_boxes("checkout_groceries",
                 [((-1.25, -0.15, 1.10), (0.2, 0.16, 0.24)),
                  ((-0.95, 0.12, 1.07), (0.16, 0.14, 0.18)),
                  ((-0.62, -0.1, 1.12), (0.18, 0.18, 0.28))], packs[0])
    merged_cones("checkout_bottles",
                 [((-0.35, 0.15, 1.11), 0.045, 0.24), ((-0.22, -0.12, 1.11), 0.045, 0.24)],
                 packs[1], segments=12)
    box("checkout_bag", (1.08, 0.05, 1.12), (0.42, 0.34, 0.34),
        mat("plastic_bag_white", (0.92, 0.92, 0.90), 0.7, alpha=0.92), bevel=0.08)
    # Till: pole display, screen, keyboard, card reader, receipt printer.
    cyl("checkout_pole", (0.78, 0.32, 1.35), 0.028, 0.85, m["steel"], vertices=12)
    box("checkout_customer_display", (0.78, 0.30, 1.86), (0.52, 0.05, 0.20),
        m["black_plastic"], bevel=0.02)
    box("checkout_display_screen", (0.78, 0.27, 1.86), (0.46, 0.02, 0.14),
        mat("screen_till", (0.10, 0.45, 0.25), 0.3, emission=(0.15, 0.7, 0.35),
            emission_strength=1.0, textured=False))
    box("checkout_monitor", (0.72, 0.38, 1.38), (0.56, 0.045, 0.38),
        m["black_plastic"], bevel=0.02, rot=(math.radians(-10), 0, math.radians(180)))
    box("checkout_monitor_screen", (0.72, 0.405, 1.38), (0.50, 0.02, 0.32),
        mat("screen_pos", (0.15, 0.35, 0.65), 0.3, emission=(0.2, 0.45, 0.85),
            emission_strength=0.9, textured=False), rot=(math.radians(-10), 0, 0))
    box("checkout_keyboard", (0.72, 0.10, 0.99), (0.46, 0.18, 0.035),
        m["black_plastic"], bevel=0.01)
    box("checkout_card_reader", (1.28, -0.28, 1.06), (0.13, 0.19, 0.16),
        m["black_plastic"], bevel=0.03, rot=(math.radians(-18), 0, 0))
    box("checkout_printer", (1.22, 0.30, 1.03), (0.20, 0.24, 0.14),
        mat("plastic_printer_grey", (0.55, 0.56, 0.58), 0.6), bevel=0.03)
    box("checkout_receipt", (1.22, 0.30, 1.16), (0.09, 0.015, 0.13), m["white"],
        rot=(math.radians(14), 0, 0))
    # Cashier chair behind + impulse-buy rack at the front + lane sign.
    cyl("checkout_chair_pole", (0.72, 0.95, 0.35), 0.035, 0.7, m["chrome"], vertices=12)
    cyl("checkout_chair_base", (0.72, 0.95, 0.05), 0.30, 0.06, m["black_plastic"],
        vertices=20)
    box("checkout_chair_seat", (0.72, 0.95, 0.74), (0.48, 0.46, 0.09),
        mat("fabric_chair_black", (0.06, 0.06, 0.07), 0.9), bevel=0.04)
    box("checkout_chair_back", (0.72, 1.20, 1.08), (0.46, 0.08, 0.52),
        mat("fabric_chair_black", (0.06, 0.06, 0.07), 0.9), bevel=0.04)
    box("checkout_impulse_rack", (-1.62, 0, 0.75), (0.32, 0.8, 1.5), body, bevel=0.02)
    for zi, z in enumerate((0.45, 0.85, 1.25)):
        box("checkout_impulse_shelf", (-1.62, -0.30, z), (0.30, 0.34, 0.04), m["alu"])
        merged_boxes("checkout_impulse_goods",
                     [((-1.72 + (i % 2) * 0.19, -0.34, z + 0.10), (0.13, 0.1, 0.16))
                      for i in range(4)], packs[zi % len(packs)])
    cyl("checkout_sign_pole", (1.42, 0.38, 1.75), 0.025, 1.7, m["steel"], vertices=10)
    box("checkout_lane_sign", (1.42, 0.38, 2.68), (0.62, 0.06, 0.5), m["green"], bevel=0.03)
    sign_text("checkout_lane_number", "1", (1.42, 0.33, 2.68), 0.36, m["white"])


def build_prop_cafe_set():
    """Cafe table + 2 chairs + parasol, cups and a small vase."""
    m = M()
    # Table: round top, pedestal, disc base.
    cyl("cafe_table_top", (0, 0, 0.74), 0.46, 0.04, m["wood"], vertices=32)
    torus("cafe_table_rim", (0, 0, 0.74), 0.46, 0.018, m["wood_dark"],
          major_seg=36, minor_seg=8)
    cyl("cafe_table_pole", (0, 0, 0.38), 0.035, 0.72, m["steel"], vertices=14)
    cyl("cafe_table_base", (0, 0, 0.03), 0.30, 0.06, m["steel"], vertices=24)
    # Cups with saucers + teapot + vase with flowers.
    for (x, y) in ((-0.2, -0.14), (0.22, 0.16)):
        cyl("cafe_saucer", (x, y, 0.775), 0.075, 0.015, m["white"], vertices=20)
        cyl("cafe_cup", (x, y, 0.825), 0.045, 0.075, m["white"], vertices=20,
            radius2=0.036)
        cyl("cafe_tea", (x, y, 0.86), 0.040, 0.008,
            mat("tea_surface", (0.35, 0.18, 0.06), 0.25, textured=False), vertices=18)
        torus("cafe_cup_handle", (x + 0.055, y, 0.825), 0.026, 0.007, m["white"],
              rot=(0, math.radians(90), 0), major_seg=16, minor_seg=6)
    sphere("cafe_teapot", (0.05, -0.24, 0.83), (0.085, 0.085, 0.075), m["chrome"],
           segments=20, rings=14)
    tube("cafe_teapot_spout", (0.11, -0.28, 0.85), (0.19, -0.33, 0.90), 0.016,
         m["chrome"], vertices=8, radius2=0.010)
    cyl("cafe_vase", (-0.05, 0.22, 0.84), 0.035, 0.16,
        mat("ceramic_vase_teal", (0.05, 0.45, 0.48), 0.3), vertices=16, radius2=0.024)
    for i in range(5):
        ang = i * math.tau / 5
        tip = (-0.05 + math.cos(ang) * 0.07, 0.22 + math.sin(ang) * 0.07, 1.06)
        tube("cafe_flower_stem", (-0.05, 0.22, 0.90), tip, 0.006, m["leaf"], vertices=6)
        sphere("cafe_flower", tip, (0.032, 0.032, 0.032),
               mat("flower_rose", (0.80, 0.20, 0.30), 0.8, textured=False),
               segments=10, rings=8)
    # Two chairs facing each other.
    def chair(prefix, loc, facing):
        x, y = loc
        rot_z = 0 if facing < 0 else math.pi  # backrest on the far side
        seat = box(prefix + "_seat", (x, y, 0.46), (0.46, 0.44, 0.05), m["wood"],
                   bevel=0.02)
        parts = [seat]
        for dx in (-0.19, 0.19):
            for dy in (-0.18, 0.18):
                parts.append(cyl(prefix + "_leg", (x + dx, y + dy, 0.23), 0.022, 0.46,
                                 m["wood_dark"], vertices=10))
        back_y = y - facing * 0.21
        for dx in (-0.19, 0.19):
            parts.append(tube(prefix + "_back_post", (x + dx, back_y, 0.46),
                              (x + dx, back_y - facing * 0.05, 0.98), 0.022,
                              m["wood_dark"], vertices=10))
        for i, z in enumerate((0.68, 0.84, 0.98)):
            parts.append(box(prefix + "_back_slat",
                             (x, back_y - facing * (0.02 + i * 0.015), z),
                             (0.42, 0.035, 0.09), m["wood"], bevel=0.015))
        parts.append(box(prefix + "_cushion", (x, y, 0.505), (0.40, 0.38, 0.045),
                         mat("fabric_cushion_rust", (0.65, 0.28, 0.12), 0.95), bevel=0.02))
        return parts
    chair("cafe_chair_a", (0, -0.85), facing=1)   # sits south, faces table (+Y)
    chair("cafe_chair_b", (0, 0.85), facing=-1)
    # Parasol: pole through table, 8-panel canopy (cone), finial, ribs.
    cyl("cafe_parasol_pole", (0, 0, 1.35), 0.026, 2.7, m["wood_dark"], vertices=12)
    cyl("cafe_parasol_canopy", (0, 0, 2.28), 1.45, 0.42,
        mat("fabric_parasol_cream", (0.90, 0.82, 0.66), 0.95), vertices=8, radius2=0.06)
    cyl("cafe_parasol_valance", (0, 0, 2.05), 1.45, 0.16,
        mat("fabric_parasol_stripe", (0.70, 0.25, 0.15), 0.95), vertices=8, radius2=1.45)
    sphere("cafe_parasol_finial", (0, 0, 2.56), (0.045, 0.045, 0.07), m["wood_dark"],
           segments=12, rings=8)
    for i in range(8):
        ang = i * math.tau / 8
        tube("cafe_parasol_rib", (0, 0, 2.46),
             (math.cos(ang) * 1.42, math.sin(ang) * 1.42, 2.10), 0.012,
             m["wood_dark"], vertices=6)


def build_prop_office_desk():
    """Office desk with monitor, keyboard, chair, drawers, lamp, papers."""
    m = M()
    top_mat = mat("wood_desk_oak", (0.55, 0.40, 0.24), 0.6)
    box("desk_top", (0, 0, 0.74), (1.7, 0.8, 0.05), top_mat, bevel=0.015)
    # Drawer pedestal (left) + modesty panel + slab leg (right).
    box("desk_pedestal", (-0.58, 0, 0.36), (0.48, 0.72, 0.72),
        mat("metal_desk_grey", (0.62, 0.64, 0.66), 0.45, 0.6), bevel=0.02)
    for i in range(3):
        z = 0.58 - i * 0.21
        box("desk_drawer_front", (-0.58, -0.375, z), (0.42, 0.025, 0.17),
            mat("metal_desk_drawer", (0.70, 0.72, 0.74), 0.4, 0.6), bevel=0.01)
        box("desk_drawer_handle", (-0.58, -0.40, z + 0.04), (0.18, 0.025, 0.025),
            m["chrome"])
    box("desk_modesty_panel", (0.15, 0.30, 0.45), (1.15, 0.04, 0.5),
        mat("metal_desk_grey", (0.62, 0.64, 0.66), 0.45, 0.6))
    box("desk_leg_panel", (0.78, 0, 0.36), (0.05, 0.72, 0.72),
        mat("metal_desk_grey", (0.62, 0.64, 0.66), 0.45, 0.6))
    # Monitor on stand, keyboard, mouse, laptop closed beside.
    box("desk_monitor", (-0.12, 0.22, 1.13), (0.64, 0.04, 0.40), m["black_plastic"],
        bevel=0.015)
    box("desk_monitor_screen", (-0.12, 0.195, 1.13), (0.59, 0.015, 0.35),
        mat("screen_desktop", (0.12, 0.30, 0.55), 0.3, emission=(0.18, 0.42, 0.80),
            emission_strength=0.85, textured=False))
    box("desk_monitor_stand_neck", (-0.12, 0.27, 0.90), (0.09, 0.05, 0.30),
        m["black_plastic"])
    box("desk_monitor_foot", (-0.12, 0.22, 0.775), (0.30, 0.22, 0.025), m["black_plastic"],
        bevel=0.01)
    box("desk_keyboard", (-0.12, -0.14, 0.78), (0.46, 0.17, 0.028),
        mat("plastic_keyboard", (0.10, 0.10, 0.11), 0.6), bevel=0.01,
        rot=(math.radians(4), 0, 0))
    merged_boxes("desk_keys",
                 [((-0.32 + c * 0.033, -0.19 + r * 0.033, 0.798), (0.027, 0.027, 0.008))
                  for r in range(4) for c in range(13)],
                 mat("plastic_keycap", (0.22, 0.22, 0.24), 0.6))
    sphere("desk_mouse", (0.30, -0.14, 0.79), (0.035, 0.055, 0.026),
           m["black_plastic"], segments=16, rings=12)
    box("desk_mousepad", (0.30, -0.14, 0.767), (0.22, 0.20, 0.006),
        mat("fabric_mousepad", (0.08, 0.10, 0.22), 0.95))
    # Desk lamp (articulated), mug, papers, pen pot, phone, plant.
    cyl("desk_lamp_base", (0.68, 0.24, 0.78), 0.09, 0.03, m["steel"], vertices=18)
    tube("desk_lamp_arm_a", (0.68, 0.24, 0.80), (0.60, 0.18, 1.18), 0.014, m["steel"],
         vertices=8)
    tube("desk_lamp_arm_b", (0.60, 0.18, 1.18), (0.42, 0.05, 1.28), 0.014, m["steel"],
         vertices=8)
    cyl("desk_lamp_shade", (0.38, 0.02, 1.26), 0.085, 0.14,
        mat("metal_lamp_teal", (0.04, 0.40, 0.42), 0.4, 0.6), vertices=18, radius2=0.05,
        rot=(math.radians(38), 0, math.radians(20)))
    sphere("desk_lamp_bulb", (0.36, -0.015, 1.21), (0.03, 0.03, 0.03), m["lamp_on"],
           segments=12, rings=8)
    cyl("desk_mug", (0.48, -0.22, 0.815), 0.042, 0.10, m["red"], vertices=18,
        radius2=0.038)
    torus("desk_mug_handle", (0.53, -0.22, 0.815), 0.028, 0.008, m["red"],
          rot=(0, math.radians(90), 0), major_seg=16, minor_seg=6)
    for i in range(3):
        box("desk_paper", (-0.62 + i * 0.012, -0.12 + i * 0.01, 0.77 + i * 0.004),
            (0.30, 0.42, 0.003), m["white"], rot=(0, 0, math.radians(i * 7 - 6)))
    cyl("desk_pen_pot", (-0.72, 0.24, 0.82), 0.045, 0.11, m["blue"], vertices=14)
    for i, col in enumerate(((0.8, 0.1, 0.1), (0.1, 0.2, 0.8), (0.1, 0.1, 0.1))):
        tube("desk_pen", (-0.72, 0.24, 0.86),
             (-0.75 + i * 0.03, 0.22 + i * 0.015, 1.0), 0.006,
             mat("pen_%d" % i, col, 0.5, textured=False), vertices=6)
    box("desk_phone", (0.62, -0.18, 0.775), (0.085, 0.17, 0.014), m["black_plastic"],
        bevel=0.008, rot=(0, 0, math.radians(-14)))
    cyl("desk_plant_pot", (-0.78, -0.28, 0.82), 0.055, 0.11,
        mat("ceramic_pot_terracotta", (0.65, 0.32, 0.18), 0.8), vertices=14, radius2=0.045)
    for i in range(6):
        ang = i * math.tau / 6
        sphere("desk_plant_leaf",
               (-0.78 + math.cos(ang) * 0.055, -0.28 + math.sin(ang) * 0.055, 0.95),
               (0.045, 0.02, 0.07), m["leaf_light"], segments=10, rings=8,
               rot=(math.radians(30), 0, ang))
    # Office chair in front of the desk (facing +Y toward desk).
    chair_mat = mat("fabric_office_chair", (0.09, 0.09, 0.11), 0.95)
    cyl("office_chair_pole", (0.05, -0.95, 0.30), 0.032, 0.52, m["chrome"], vertices=12)
    for i in range(5):
        ang = i * math.tau / 5 + 0.3
        tube("office_chair_spoke", (0.05, -0.95, 0.09),
             (0.05 + math.cos(ang) * 0.32, -0.95 + math.sin(ang) * 0.32, 0.07),
             0.022, m["black_plastic"], vertices=8)
        sphere("office_chair_caster",
               (0.05 + math.cos(ang) * 0.34, -0.95 + math.sin(ang) * 0.34, 0.045),
               (0.04, 0.04, 0.045), m["rubber"], segments=10, rings=8)
    box("office_chair_seat", (0.05, -0.95, 0.52), (0.52, 0.50, 0.10), chair_mat, bevel=0.05)
    box("office_chair_back", (0.05, -1.24, 0.98), (0.50, 0.09, 0.68), chair_mat,
        bevel=0.06, rot=(math.radians(-8), 0, 0))
    box("office_chair_headrest", (0.05, -1.30, 1.40), (0.28, 0.07, 0.14), chair_mat,
        bevel=0.04)
    for sx in (-1, 1):
        tube("office_chair_arm_post", (0.05 + sx * 0.29, -0.95, 0.55),
             (0.05 + sx * 0.29, -0.95, 0.72), 0.02, m["black_plastic"], vertices=8)
        box("office_chair_arm_pad", (0.05 + sx * 0.29, -0.95, 0.74), (0.08, 0.34, 0.04),
            chair_mat, bevel=0.02)


_BUILDERS = {
    "building_glass_tower": build_building_glass_tower,
    "building_plaza": build_building_plaza,
    "building_supermarket": build_building_supermarket,
    "building_bank": build_building_bank,
    "building_apartments": build_building_apartments,
    "building_hospital": build_building_hospital,
    "building_petrol_pump": build_building_petrol_pump,
    "vehicle_sedan": build_vehicle_sedan,
    "vehicle_hatchback": build_vehicle_hatchback,
    "vehicle_suv": build_vehicle_suv,
    "vehicle_rickshaw": build_vehicle_rickshaw,
    "vehicle_motorcycle_125": build_vehicle_motorcycle_125,
    "vehicle_pickup": build_vehicle_pickup,
    "vehicle_bus": build_vehicle_bus,
    "person_man_shalwar_kameez": build_person_man_shalwar_kameez,
    "person_woman_abaya": build_person_woman_abaya,
    "person_office_man": build_person_office_man,
    "person_cashier": build_person_cashier,
    "person_police": build_person_police,
    "person_doctor": build_person_doctor,
    "prop_tree": build_prop_tree,
    "prop_street_lamp": build_prop_street_lamp,
    "prop_traffic_light": build_prop_traffic_light,
    "prop_bus_stop": build_prop_bus_stop,
    "prop_bench_planter": build_prop_bench_planter,
    "prop_mart_shelf": build_prop_mart_shelf,
    "prop_fridge_wall": build_prop_fridge_wall,
    "prop_checkout_counter": build_prop_checkout_counter,
    "prop_cafe_set": build_prop_cafe_set,
    "prop_office_desk": build_prop_office_desk,
}
assert set(_BUILDERS) == set(_CATEGORY), "builder registry must cover all 30 assets"


def build_asset(asset_id):
    """Build one procedural asset into a fresh collection; return it.

    The caller (blender_process.py) is responsible for clearing the scene
    between assets. Materials are cached across calls within one Blender
    session, so texture images load once.
    """
    global _COL
    cid = resolve_asset_id(asset_id)
    if cid is None:
        raise ValueError("unknown LIFEVERSE asset id: %r (known: %s)"
                         % (asset_id, ", ".join(sorted(_BUILDERS))))
    col = bpy.data.collections.new(cid)
    bpy.context.scene.collection.children.link(col)
    previous = _COL
    _COL = col
    try:
        _BUILDERS[cid]()
    finally:
        _COL = previous
    print("[procedural] built %s: %d objects" % (cid, len(col.objects)))
    return col


def _cli(argv):
    import argparse
    parser = argparse.ArgumentParser(description="Build one LIFEVERSE procedural asset")
    parser.add_argument("--asset", required=True, help="asset id, number or slug")
    parser.add_argument("--save", help="optional .blend output path")
    parser.add_argument("--export", help="optional .glb output path (Y-up, +Z front)")
    args = parser.parse_args(argv)
    # Start from an empty scene.
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete()
    col = build_asset(args.asset)
    if args.export:
        bpy.ops.object.select_all(action="DESELECT")
        for obj in col.objects:
            obj.select_set(True)
        bpy.ops.export_scene.gltf(filepath=os.path.abspath(args.export),
                                  export_format="GLB", use_selection=True,
                                  export_apply=True, export_yup=True)
        print("[procedural] exported", args.export)
    if args.save:
        bpy.ops.wm.save_as_mainfile(filepath=os.path.abspath(args.save))
        print("[procedural] saved", args.save)
    return 0


if __name__ == "__main__":
    _argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    sys.exit(_cli(_argv))
