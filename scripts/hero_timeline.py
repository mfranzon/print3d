"""When things happen in the hero video, in frames. Shared by the scene and its captions."""

FPS = 24
MESH = 52     # the model scans in
PRINT = 104   # the first bead
SPIN = 254    # the last bead; the gears close up and turn
FRAMES = 360


def smooth(u: float) -> float:
    u = min(max(u, 0.0), 1.0)
    return u * u * (3 - 2 * u)


def printed(f: float) -> float:
    """Share of the toolpath laid down by frame f: slow on the first layer, then a time lapse."""
    u = min(max((f - PRINT) / (SPIN - PRINT), 0.0), 1.0)
    return 0.012 * u + 0.988 * u ** 2.2
