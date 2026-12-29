"""Render the README's hero animation from a real run: prompt, mesh, g-code, gears.

Runs the pipeline on examples/herringbone_gears.py, animates the sliced g-code
in Blender (hero_scene.py), captions the frames with the run's own numbers and
encodes them. Needs Blender, Bambu Studio and ffmpeg.

    .venv/bin/python scripts/hero_media.py        # writes docs/hero.webp and .mp4
    .venv/bin/python scripts/hero_media.py DIR    # keeps its work in DIR, to resume
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from hero_timeline import FPS, FRAMES, MESH, PRINT, SPIN, printed, smooth

from print3d.blender import find_blender
from print3d.pipeline import run_job

ROOT = Path(__file__).resolve().parents[1]
PROMPT = "a pair of herringbone gears, 24 and 12 teeth, module 2"
W, H, X = 1280, 720, 56
WORKERS = 2
WHITE, GREY, GREEN, HOT = (240, 244, 242), (142, 154, 150), (46, 214, 110), (255, 140, 60)


def font(size: int, mono: bool = False) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(f"/System/Library/Fonts/{'Menlo' if mono else 'HelveticaNeue'}.ttc", size, index=0 if mono else 1)


def fade(f: float, start: float, end: float, ramp: float = 8) -> float:
    return smooth((f - start) / ramp) * (1 - smooth((f - end) / ramp))


def text(frame: Image.Image, at: tuple, words: str, face, color: tuple, alpha: float = 1) -> None:
    if alpha <= 0:
        return
    layer = Image.new("RGBA", frame.size, (*color, 0))
    ImageDraw.Draw(layer).text(at, words, font=face, fill=(*color, round(255 * alpha)))
    frame.alpha_composite(layer)


def caption(path: Path, f: int, report: dict) -> Image.Image:
    frame = Image.open(path).convert("RGBA")
    slice_, mesh = report["slice_metrics"], report["mesh_metrics"]

    # The prompt is typed large, then docks as the title of everything after it.
    dock = smooth((f - MESH + 8) / 14)
    typed = PROMPT[:max(0, round((f - 5) / (MESH - 20) * len(PROMPT)))]
    gone = 1 - smooth((f - SPIN - 18) / 10)
    size = round(33 - 13 * dock)
    y = round(H / 2 - 24 + (52 - H / 2 + 24) * dock)
    text(frame, (X, y), "> ", font(size, True), GREEN, gone)
    face = font(size, True)
    left = X + round(face.getlength("> "))
    text(frame, (left, y), typed + ("▌" if f < MESH - 8 and f // 8 % 2 == 0 else ""), face, WHITE, gone)

    checks = [
        f"{mesh['triangles']:,} triangles, watertight",
        f"{mesh['overhang_area_mm2']:.0f} mm² of overhang past 45°",
        f"{mesh['bed_contact_area_mm2'] / 100:.0f} cm² on the bed",
    ]
    text(frame, (X, H - 172), "Model checked", font(28), WHITE, fade(f, MESH + 8, PRINT - 6))
    for i, line in enumerate(checks):
        alpha = fade(f, MESH + 14 + 8 * i, PRINT - 6)
        text(frame, (X, H - 126 + 28 * i), "✓", font(17, True), GREEN, alpha)
        text(frame, (X + 26, H - 126 + 28 * i), line, font(17, True), GREY, alpha)

    alpha = fade(f, PRINT + 2, SPIN + 14)
    share = printed(f)
    laid, layer = share * slice_["total_extruded_mm"], 0
    for step in report["layers"]:
        layer += laid > 0
        laid -= step["extruded_mm"]
    text(frame, (X, H - 172), "Sliced: this is the actual g-code", font(28), WHITE, alpha)
    text(frame, (X, H - 126), f"layer {max(layer, 1):2d}/{slice_['layer_count']}", font(17, True), HOT if share < 1 else GREEN, alpha)
    text(frame, (X, H - 98), f"{slice_['estimated_time']}  {slice_['filament_g']} g PLA  {report['printer']['name']}", font(17, True), GREY, alpha)
    if alpha > 0:
        bar = Image.new("RGBA", frame.size)
        draw = ImageDraw.Draw(bar)
        draw.rectangle((X, H - 62, X + 380, H - 59), fill=(255, 255, 255, round(40 * alpha)))
        draw.rectangle((X, H - 62, X + 380 * share, H - 59), fill=(*GREEN, round(255 * alpha)))
        frame.alpha_composite(bar)

    end = fade(f, SPIN + 34, FRAMES, 12)
    text(frame, (X, 44), "print3d", font(58), WHITE, end)
    text(frame, (X, 116), "Say it. Check it. Print it.", font(25), GREEN, end)

    # Dip to black at both ends so it loops.
    dark = max(1 - smooth(f / 8), smooth((f - FRAMES + 11) / 10))
    return Image.blend(frame.convert("RGB"), Image.new("RGB", frame.size), dark)


def render(work: Path) -> dict:
    report = run_job(PROMPT, script=ROOT / "examples" / "herringbone_gears.py", jobs_dir=work / "jobs", execute=True)
    if report["status"] != "ready_for_review":
        raise SystemExit(f"the run failed: {report['advice']}")
    with zipfile.ZipFile(report["slice_result"]["output_3mf"]) as archive:
        (work / "plate.gcode").write_bytes(archive.read("Metadata/plate_1.gcode"))
    raw = work / "raw"
    raw.mkdir(exist_ok=True)
    jobs = [subprocess.Popen(
        [find_blender(), "-b", "--python-exit-code", "1", "-P", str(ROOT / "scripts" / "hero_scene.py"), "--",
         str(work / "plate.gcode"), report["model"]["mesh"], str(raw), str(i), str(FRAMES), str(WORKERS)],
        stdout=subprocess.DEVNULL) for i in range(WORKERS)]
    if any([job.wait() for job in jobs]):
        raise SystemExit("Blender failed")
    return report


def encode(work: Path, report: dict) -> None:
    done = work / "done"
    done.mkdir(exist_ok=True)
    frames = [caption(work / "raw" / f"{f:04d}.png", f, report) for f in range(FRAMES)]
    for f, frame in enumerate(frames):
        frame.save(done / f"{f:04d}.png", compress_level=1)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-framerate", str(FPS), "-i", str(done / "%04d.png"), "-c:v", "libx264",
                    "-crf", "19", "-preset", "slow", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                    str(ROOT / "docs" / "hero.mp4")], check=True)
    # The README's copy: every other frame, since GitHub will not play a repo's MP4 inline.
    small = [frame.resize((960, 540), Image.LANCZOS) for frame in frames[::2]]
    small[0].save(ROOT / "docs" / "hero.webp", save_all=True, append_images=small[1:],
                  duration=round(2000 / FPS), loop=0, quality=68, method=4)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(sys.argv[1] if len(sys.argv) > 1 else temporary).resolve()
        folder.mkdir(parents=True, exist_ok=True)
        encode(folder, render(folder))
