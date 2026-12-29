"""A meshing pair of herringbone gears, 24 and 12 teeth, module 2.

True involute flanks (20° pressure angle), a ±25° herringbone helix, a 5 mm
bore with a D flat. Each gear is a polar solid: the section is r(φ), so the
faces, the bore and the twist are all quad strips. The pair is laid out at the
working centre distance plus SPREAD, so the gears print apart and can be
dropped onto two 5 mm pins to mesh.

The flanks lean 25° from vertical, inside the 45° rule, so nothing overhangs.
"""

import math

import bmesh
import bpy

MODULE = 2.0
PRESSURE = math.radians(20)
HELIX = math.radians(25)
WIDTH = 12.0
BACKLASH = 0.15          # mm off each flank at the pitch circle
BORE, FLAT = 5.2, 0.5    # D bore: 5 mm shaft + clearance, flat 0.5 deep
SPREAD = 6.0
PER_TOOTH, NZ = 40, 24


def inv(a: float) -> float:
    return math.tan(a) - a


def gear(teeth: int, cx: float, name: str, handed: float) -> None:
    rp = MODULE * teeth / 2
    rb = rp * math.cos(PRESSURE)
    ra = rp + MODULE
    rf = rp - 1.25 * MODULE
    half = math.pi / (2 * teeth) - BACKLASH / rp

    def psi(r: float) -> float:
        # Half the tooth's angular thickness at radius r.
        a = math.acos(min(1.0, rb / r))
        return half + inv(PRESSURE) - inv(a)

    def boundary(phi: float) -> float:
        period = 2 * math.pi / teeth
        p = abs((phi + period / 2) % period - period / 2)
        lo = max(rb, rf)
        if p <= psi(ra):
            return ra
        if p >= psi(lo):
            return rf
        hi = ra
        for _ in range(40):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if psi(mid) > p else (lo, mid)
        return (lo + hi) / 2

    def bore(phi: float) -> float:
        # A circle with a flat: the flat is the chord FLAT in from the rim.
        r = BORE / 2
        d = r - FLAT
        c = math.cos(phi)
        return min(r, d / c) if c > 1e-6 else r

    n = teeth * PER_TOOTH
    angles = [2 * math.pi * i / n for i in range(n)]
    profile = [boundary(a) for a in angles]
    holes = [bore(a) for a in angles]
    bm = bmesh.new()

    def ring(z: float, radii: list, helical: bool) -> list:
        # The teeth twist; the bore stays straight so the shaft slides in.
        twist = handed * math.tan(HELIX) * (WIDTH / 2 - abs(z - WIDTH / 2)) / rp if helical else 0.0
        return [bm.verts.new((cx + r * math.cos(a + twist), r * math.sin(a + twist), z))
                for a, r in zip(angles, radii)]

    def strip(a: list, b: list) -> None:
        for i in range(n):
            j = (i + 1) % n
            bm.faces.new((a[i], a[j], b[j], b[i]))

    zs = [WIDTH * k / NZ for k in range(NZ + 1)]
    outer = [ring(z, profile, True) for z in zs]
    inner = [ring(z, holes, False) for z in zs]
    strip(inner[0], outer[0])
    for a, b in zip(outer, outer[1:]):
        strip(a, b)
    strip(outer[-1], inner[-1])
    for a, b in zip(reversed(inner), list(reversed(inner))[1:]):
        strip(a, b)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    bpy.context.collection.objects.link(bpy.data.objects.new(name, mesh))


BIG, SMALL = 24, 12
centre = MODULE * (BIG + SMALL) / 2 + SPREAD
gear(BIG, 0.0, "wheel", 1.0)
gear(SMALL, centre, "pinion", -1.0)
