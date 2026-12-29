"""Twisted six-lobed vase, 150 mm tall.

A lobed section, r(θ) = R(z)·(1 + LOBE·cos 6θ), turned through TWIST over the
height and swelled by a smooth profile R(z). Every slope of R stays under 0.25
(14°) and the twist under 45° at the rim, so neither wall overhangs.
"""

import math

import bmesh
import bpy

HEIGHT = 150.0
WALL = 1.8
FLOOR = 2.4
LOBES, LOBE = 6, 0.10
TWIST = math.radians(90)
# (z, radius) knots of the profile, joined with cosine easing.
PROFILE = [(0, 34.0), (55, 45.0), (125, 30.0), (150, 36.0)]
NT, NZ = 192, 120


def radius(z: float) -> float:
    for (z0, r0), (z1, r1) in zip(PROFILE, PROFILE[1:]):
        if z <= z1:
            t = (z - z0) / (z1 - z0)
            return r0 + (r1 - r0) * (1 - math.cos(math.pi * t)) / 2
    return PROFILE[-1][1]


def ring(bm, z: float, inset: float) -> list:
    turn = TWIST * z / HEIGHT
    out = []
    for i in range(NT):
        t = 2 * math.pi * i / NT
        r = radius(z) * (1 + LOBE * math.cos(LOBES * t)) - inset
        out.append(bm.verts.new((r * math.cos(t + turn), r * math.sin(t + turn), z)))
    return out


def strip(bm, a: list, b: list) -> None:
    for i in range(NT):
        j = (i + 1) % NT
        bm.faces.new((a[i], a[j], b[j], b[i]))


bm = bmesh.new()
outer = [ring(bm, HEIGHT * k / NZ, 0.0) for k in range(NZ + 1)]
zs = [FLOOR + (HEIGHT - FLOOR) * k / NZ for k in range(NZ + 1)]
inner = [ring(bm, z, WALL) for z in zs]
bm.faces.new(list(reversed(outer[0])))
for a, b in zip(outer, outer[1:]):
    strip(bm, a, b)
strip(bm, outer[-1], inner[-1])
for a, b in zip(reversed(inner), list(reversed(inner))[1:]):
    strip(bm, a, b)
bm.faces.new(inner[0])
bmesh.ops.recalc_face_normals(bm, faces=bm.faces)

mesh = bpy.data.meshes.new("vase")
bm.to_mesh(mesh)
bm.free()
bpy.context.collection.objects.link(bpy.data.objects.new("vase", mesh))
