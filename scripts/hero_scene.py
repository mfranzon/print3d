"""Blender side of hero_media.py: animate a sliced job from its own g-code.

Every extrusion move becomes a bead with the width and height the slicer gave
it, coloured by how long ago it was laid down. Run by hero_media.py as

    blender -b -P hero_scene.py -- plate.gcode mesh.stl out_dir first last step
"""

import math
import re
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).parent))
from hero_timeline import FRAMES, MESH, PRINT, SPIN, printed, smooth  # noqa: E402

GCODE, STL, OUT = sys.argv[sys.argv.index("--") + 1:][:3]
FIRST, LAST, STEP = map(int, sys.argv[sys.argv.index("--") + 4:][:3])
S = 0.1  # scene units per mm
WHEEL, PINION, SPLIT, SPREAD = -15.0, 27.0, 12.0, 6.0  # mm, from herringbone_gears.py
TEETH = 24, 12
GREEN = (0.0, 0.42, 0.075, 1)


def parse(path):
    """Extruded polylines per layer: (layer, width, height, [(x, y, z), ...])."""
    runs, run = [], None
    x = y = z = 0.0
    layer, width, height, feature = -1, 0.45, 0.2, ""
    for line in Path(path).read_text().splitlines():
        if line.startswith("; CHANGE_LAYER"):
            layer, run = layer + 1, None
        elif line.startswith("; LINE_WIDTH:"):
            width, run = float(line.split(":")[1]), None
        elif line.startswith("; LAYER_HEIGHT:"):
            height = float(line.split(":")[1])
        elif line.startswith("; FEATURE:"):
            feature, run = line.split(":")[1].strip(), None
        elif re.match(r"G[0123] ", line):
            a = {w[0]: float(w[1:]) for w in line.split(";")[0].split()[1:]}
            nx, ny, nz = a.get("X", x), a.get("Y", y), a.get("Z", z)
            if a.get("E", 0) > 0 and (nx, ny) != (x, y) and layer >= 0 and feature != "Custom":
                points = [(nx, ny, nz)]
                if line[1] in "23":
                    cx, cy = x + a.get("I", 0), y + a.get("J", 0)
                    r, start = math.hypot(x - cx, y - cy), math.atan2(y - cy, x - cx)
                    sweep = (math.atan2(ny - cy, nx - cx) - start) % (2 * math.pi)
                    if line[1] == "2":
                        sweep -= 2 * math.pi
                    n = max(1, math.ceil(abs(sweep) * max(r, 0.3) / 0.5))
                    points = [(cx + r * math.cos(start + sweep * i / n), cy + r * math.sin(start + sweep * i / n), nz)
                              for i in range(1, n)] + points
                if run is None:
                    run = (layer, width, height, [(x, y, z)])
                    runs.append(run)
                run[3].extend(points)
            else:
                run = None
            x, y, z = nx, ny, nz
    return runs


def beads(runs, name, material, parent, origin):
    """One mesh of beads, each a flattened hexagonal tube with its age on the faces."""
    verts, faces, ages, base = [], [], [], 0
    for (_, w, h, _), p, t in runs:
        d = np.gradient(p[:, :2], axis=0) if len(p) > 2 else np.repeat(p[1:, :2] - p[:1, :2], 2, 0)
        d /= np.maximum(np.linalg.norm(d, axis=1, keepdims=True), 1e-9)
        side = np.stack([-d[:, 1], d[:, 0]], 1)
        w *= 1.02
        ring = [(-w / 2, -h / 2), (-w * .32, 0), (w * .32, 0), (w / 2, -h / 2), (w * .32, -h), (-w * .32, -h)]
        v = np.stack([np.column_stack([p[:, :2] + side * a, p[:, 2] + b]) for a, b in ring], 1)
        n = len(p)
        i = np.arange(n - 1)[:, None] * 6 + np.arange(6)
        j = np.arange(n - 1)[:, None] * 6 + (np.arange(6) + 1) % 6
        faces.append(base + np.stack([i, j, j + 6, i + 6], -1).reshape(-1, 4))
        caps = np.array([[0, 1, 2, 3], [0, 3, 4, 5]])
        faces.append(base + np.concatenate([caps, caps[:, ::-1] + 6 * (n - 1)]))
        ages += [np.repeat(t[1:], 6), np.repeat(t[[0, 0, -1, -1]], 1)]
        verts.append(v.reshape(-1, 3))
        base += 6 * n
    v = (np.concatenate(verts) - (origin, 0, 0)) * S
    f, t = np.concatenate(faces), np.concatenate(ages)
    mesh = bpy.data.meshes.new(name)
    mesh.vertices.add(len(v))
    mesh.vertices.foreach_set("co", v.astype("f").ravel())
    mesh.loops.add(f.size)
    mesh.loops.foreach_set("vertex_index", f.astype("i").ravel())
    mesh.polygons.add(len(f))
    mesh.polygons.foreach_set("loop_start", np.arange(0, f.size, 4, dtype="i"))
    mesh.attributes.new("t", "FLOAT", "FACE").data.foreach_set("value", t.astype("f"))
    mesh.update()
    mesh.shade_smooth()
    mesh.materials.append(material)
    ob = bpy.data.objects.new(name, mesh)
    ob.material_slots[0].link = "OBJECT"
    ob.material_slots[0].material = material
    bpy.context.collection.objects.link(ob)
    ob.parent = parent
    return ob


def nodes(name):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    n = m.node_tree.nodes
    return m, n, m.node_tree.links, n["Principled BSDF"], n["Material Output"]


def math_node(n, l, op, a, b):
    x = n.new("ShaderNodeMath")
    x.operation = op
    for i, value in enumerate((a, b)):
        if isinstance(value, (int, float)):
            x.inputs[i].default_value = value
        else:
            l.new(value, x.inputs[i])
    return x.outputs[0]


def plastic(cut):
    """Green PLA that starts hot. The layer being printed also hides what is not laid yet."""
    m, n, l, bsdf, out = nodes("pla")
    bsdf.inputs["Base Color"].default_value = GREEN
    bsdf.inputs["Roughness"].default_value = 0.36
    now = n.new("ShaderNodeValue")
    t = n.new("ShaderNodeAttribute")
    t.attribute_name = "t"
    age = math_node(n, l, "SUBTRACT", now.outputs[0], t.outputs["Fac"])  # mm of filament path
    scale = n.new("ShaderNodeValue")
    heat = math_node(n, l, "POWER", 2.718, math_node(n, l, "DIVIDE", math_node(n, l, "MULTIPLY", age, -1), scale.outputs[0]))
    bsdf.inputs["Emission Color"].default_value = (1.0, 0.16, 0.01, 1)
    l.new(math_node(n, l, "MULTIPLY", heat, 1.1), bsdf.inputs["Emission Strength"])
    if cut:
        clear, mix = n.new("ShaderNodeBsdfTransparent"), n.new("ShaderNodeMixShader")
        l.new(math_node(n, l, "GREATER_THAN", age, 0), mix.inputs[0])
        l.new(clear.outputs[0], mix.inputs[1])
        l.new(bsdf.outputs[0], mix.inputs[2])
        l.new(mix.outputs[0], out.inputs[0])
    return m, now.outputs[0], scale.outputs[0]


def hologram():
    m, n, l, _, out = nodes("scan")
    geo, xyz = n.new("ShaderNodeNewGeometry"), n.new("ShaderNodeSeparateXYZ")
    l.new(geo.outputs["Position"], xyz.inputs[0])
    level, fade = n.new("ShaderNodeValue"), n.new("ShaderNodeValue")
    below = math_node(n, l, "SUBTRACT", level.outputs[0], xyz.outputs[2])
    edge = math_node(n, l, "POWER", 2.718, math_node(n, l, "MULTIPLY", below, -14))
    rim = n.new("ShaderNodeLayerWeight")
    rim.inputs[0].default_value = 0.35
    glow = math_node(n, l, "ADD", math_node(n, l, "MULTIPLY", rim.outputs["Facing"], 0.13),
                     math_node(n, l, "ADD", math_node(n, l, "MULTIPLY", edge, 1.6), 0.012))
    glow = math_node(n, l, "MULTIPLY", glow, math_node(n, l, "GREATER_THAN", below, 0))
    emit, clear, add = n.new("ShaderNodeEmission"), n.new("ShaderNodeBsdfTransparent"), n.new("ShaderNodeAddShader")
    emit.inputs[0].default_value = (0.01, 1.0, 0.25, 1)
    l.new(math_node(n, l, "MULTIPLY", glow, fade.outputs[0]), emit.inputs[1])
    l.new(emit.outputs[0], add.inputs[0])
    l.new(clear.outputs[0], add.inputs[1])
    l.new(add.outputs[0], out.inputs[0])
    return m, level.outputs[0], fade.outputs[0]


def solid(name, color, rough, metal=0.0):
    m, *_, bsdf, _ = nodes(name)
    bsdf.inputs["Base Color"].default_value = color
    bsdf.inputs["Roughness"].default_value = rough
    bsdf.inputs["Metallic"].default_value = metal
    return m


def light(name, at, size, power, color):
    data = bpy.data.lights.new(name, "AREA")
    data.size, data.energy, data.color = size, power, color
    ob = bpy.data.objects.new(name, data)
    ob.location = at
    ob.rotation_euler = (-Vector(at)).to_track_quat("-Z", "Y").to_euler()
    bpy.context.collection.objects.link(ob)


bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene

# The toolpath, centred like the mesh, with the path length at every point.
runs = parse(GCODE)
paths = [np.array(r[3]) for r in runs]
walls = np.concatenate(paths)
paths = [p - ((walls[:, 0].min() + walls[:, 0].max()) / 2, (walls[:, 1].min() + walls[:, 1].max()) / 2, 0) for p in paths]
lengths, total = [], 0.0
for p in paths:
    t = total + np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(p, axis=0), axis=1))])
    lengths.append(t)
    total = t[-1]
LAYERS = runs[-1][0] + 1
print(f"{len(runs)} runs, {sum(map(len, paths))} points, {total / 1000:.0f} m, {LAYERS} layers, "
      f"{walls.max(0) - walls.min(0)} mm")
(laid, *a), (laying, *b) = plastic(False), plastic(True)
clocks = list(zip(a, b))
hubs = []
for x in WHEEL, PINION:
    hub = bpy.data.objects.new("hub", None)
    hub.location.x = x * S
    scene.collection.objects.link(hub)
    hubs.append(hub)
layers = []
for k in range(LAYERS):
    mine = [(r, p, t) for r, p, t in zip(runs, paths, lengths) if r[0] == k]
    start, end = mine[0][2][0], mine[-1][2][-1]
    obs = [beads(part, f"layer{k}", laid, hub, x) for part, hub, x in (
        ([m for m in mine if m[1][:, 0].mean() < SPLIT], hubs[0], WHEEL),
        ([m for m in mine if m[1][:, 0].mean() >= SPLIT], hubs[1], PINION)) if part]
    layers.append((start, end, obs))
tip_t, tip_p = np.concatenate(lengths), np.concatenate(paths)

bpy.ops.wm.stl_import(filepath=STL)
ghost = bpy.context.selected_objects[0]
ghost.scale = (S, S, S)
scan, level, fade = hologram()
ghost.data.materials.clear()
ghost.data.materials.append(scan)
ghost.visible_shadow = False

# The plate: dark textured PEI with a 10 mm grid.
bpy.ops.mesh.primitive_cube_add(size=1, location=(0, 0, -0.2))
bed = bpy.context.object
bed.scale = (25.6, 25.6, 0.4)
m, n, l, bsdf, _ = nodes("bed")
bsdf.inputs["Roughness"].default_value = 0.42
bsdf.inputs["Metallic"].default_value = 0.35
noise, bump = n.new("ShaderNodeTexNoise"), n.new("ShaderNodeBump")
coord, brick, ramp = n.new("ShaderNodeNewGeometry"), n.new("ShaderNodeTexBrick"), n.new("ShaderNodeMix")
l.new(coord.outputs["Position"], noise.inputs["Vector"])
l.new(coord.outputs["Position"], brick.inputs["Vector"])
noise.inputs["Scale"].default_value = 28
bump.inputs["Strength"].default_value = 0.12
l.new(noise.outputs[0], bump.inputs["Height"])
l.new(bump.outputs[0], bsdf.inputs["Normal"])
brick.offset = 0
for key, value in dict(Scale=1, **{"Mortar Size": 0.012, "Brick Width": 1, "Row Height": 1}).items():
    brick.inputs[key].default_value = value
brick.inputs["Color1"].default_value = brick.inputs["Color2"].default_value = (0.012, 0.014, 0.016, 1)
brick.inputs["Mortar"].default_value = (0.05, 0.06, 0.065, 1)
l.new(brick.outputs[0], bsdf.inputs["Base Color"])
bed.data.materials.append(m)

# A brass nozzle in a steel heater block; origin at the tip.
nozzle = bpy.data.objects.new("nozzle", None)
scene.collection.objects.link(nozzle)
brass, steel = solid("brass", (0.85, 0.52, 0.16, 1), 0.25, 1), solid("steel", (0.35, 0.36, 0.38, 1), 0.3, 1)
for r1, r2, depth, z, sides, mat in (0.05, 0.3, 0.3, 0.15, 48, brass), (0.36, 0.36, 0.3, 0.45, 6, brass), (0.17, 0.17, 0.3, 0.7, 32, steel), (0.75, 0.75, 1.0, 1.3, 4, steel):
    bpy.ops.mesh.primitive_cone_add(vertices=sides, radius1=r1, radius2=r2, depth=depth, location=(0, 0, z))
    part = bpy.context.object
    part.data.materials.append(mat)
    part.parent = nozzle

light("key", (-9, -7, 12), 7, 1500, (1, 0.95, 0.88))
light("rim", (9, 12, 6), 6, 650, (0.45, 0.75, 1))
light("fill", (12, -9, 5), 9, 160, (0.6, 1, 0.8))
world = bpy.data.worlds.new("w")
world.use_nodes = True
world.node_tree.nodes["Background"].inputs[0].default_value = (0.004, 0.006, 0.008, 1)
scene.world = world

cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
scene.collection.objects.link(cam)
scene.camera = cam
cam.data.dof.use_dof = True
cam.data.dof.aperture_fstop = 1.1

# frame, azimuth, elevation, distance, target (mm), lens
SHOTS = np.array([
    (0, -52, 30, 21.0, -4, 0, 2, 50),
    (MESH, -60, 30, 17.5, -6, 0, 2, 50),
    (PRINT, -68, 25, 13.5, -4, 0, 1, 50),
    (PRINT + 34, -74, 24, 13.5, -5, 0, 0, 50),
    ((PRINT + SPIN) // 2, -92, 34, 15.5, -9, -2, -3, 50),
    (SPIN, -112, 35, 17.0, -8, -3, -4, 50),
    (SPIN + 42, -128, 24, 14.0, -3, 0, 7, 50),
    (FRAMES, -150, 28, 14.5, -3, 0, 7, 50)], float)


def camera(f):
    i = min(max(np.searchsorted(SHOTS[:, 0], f, "right") - 1, 0), len(SHOTS) - 2)
    a, b = SHOTS[i], SHOTS[i + 1]
    span = b[0] - a[0]
    # Catmull-Rom over uneven keys, so the move never stops at a shot.
    before, after = SHOTS[max(i - 1, 0)], SHOTS[min(i + 2, len(SHOTS) - 1)]
    m0 = (b - before) / (b[0] - before[0]) * span
    m1 = (after - a) / (after[0] - a[0]) * span
    u = (f - a[0]) / span
    v = ((2 * u**3 - 3 * u**2 + 1) * a + (u**3 - 2 * u**2 + u) * m0 + (3 * u**2 - 2 * u**3) * b + (u**3 - u**2) * m1)
    az, el = math.radians(v[1]), math.radians(v[2])
    target = Vector(v[4:7]) * S
    cam.location = target + float(v[3]) * Vector((math.cos(az) * math.cos(el), math.sin(az) * math.cos(el), math.sin(el)))
    cam.rotation_euler = (target - cam.location).to_track_quat("-Z", "Y").to_euler()
    cam.data.lens = v[7]
    cam.data.dof.focus_distance = v[3]


scene.render.engine = "CYCLES"
prefs = bpy.context.preferences.addons["cycles"].preferences
for kind in "METAL", "OPTIX", "CUDA", "HIP":
    try:
        prefs.compute_device_type = kind
    except TypeError:
        continue
    prefs.get_devices()
    for d in prefs.devices:
        d.use = d.type == kind
    scene.cycles.device = "GPU"
    break
scene.cycles.samples = 24
scene.cycles.use_denoising = True
scene.cycles.max_bounces = 4
scene.cycles.transparent_max_bounces = 128
scene.render.use_persistent_data = True
scene.render.use_motion_blur = False
scene.render.resolution_x, scene.render.resolution_y = 1280, 720
scene.view_settings.view_transform = "AgX"
scene.view_settings.look = "AgX - Medium High Contrast"
scene.view_settings.exposure = 0.35

for f in range(FIRST, LAST, STEP):
    out = Path(OUT) / f"{f:04d}.png"
    if out.exists():
        continue
    camera(f)
    at = printed(f) * total
    cooling = max(12.0, (printed(f + 1) - printed(f)) * total * 0.55) if at < total else 1e-3
    for sockets, value in zip(clocks, (at, cooling)):
        for socket in sockets:
            socket.default_value = value
    for start, end, obs in layers:
        for ob in obs:
            ob.hide_render = bool(start >= at)
            material = laying if start < at < end else laid
            if ob.material_slots[0].material != material:
                ob.material_slots[0].material = material
    rise = smooth((f - MESH) / 36)
    level.default_value = -0.02 + rise * 1.75
    fade.default_value = 1 - smooth((f - PRINT + 12) / 22)
    ghost.hide_render = f < MESH or fade.default_value <= 0
    i = min(np.searchsorted(tip_t, at), len(tip_t) - 1)
    lift = smooth((f - PRINT - 36) / 18) + 1 - smooth((f - PRINT + 18) / 16)
    nozzle.location = Vector(tip_p[i]) * S + Vector((0, 0, lift * 12))
    for part in nozzle.children:
        part.hide_render = lift >= 1
    # Close the gap the pair was printed with, half a tooth out of phase, then turn it.
    close = smooth((f - SPIN) / 26)
    turn = max(0, f - SPIN - 26)
    angle = math.radians(1.9) * turn * smooth(turn / 25)
    hubs[1].location.x = (PINION - SPREAD * close) * S
    hubs[0].rotation_euler.z = angle
    hubs[1].rotation_euler.z = math.pi / TEETH[1] * close - angle * TEETH[0] / TEETH[1]
    scene.render.filepath = str(out)
    bpy.ops.render.render(write_still=True)
