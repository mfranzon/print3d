"""A page to turn the part around in: jobs/<slug>/view.html.

One self-contained file, so it opens from disk in a browser or in an agent's
preview pane (Hermes desktop's `open_preview`). The STLs travel inside it as
base64; three.js comes from a CDN. A sliced job also carries its g-code path,
which "Simulate print" replays on a simulated printer.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

from print3d.filaments import colour_hex
from print3d.handoff import _parts
from print3d.printers import DEFAULT_PRINTER, PRESETS
from print3d.project import ProjectError
from print3d.toolpath import pack_plate

THREE = "https://cdn.jsdelivr.net/npm/three@0.160.0"


def _stl(job_dir: Path, part: dict[str, Any], single: bool) -> Path | None:
    if single:
        stl = job_dir / "mesh" / f"{job_dir.name}.stl"
    else:
        stl = job_dir / "mesh" / "assembly" / f"{part['name']}.stl"
    return stl if stl.is_file() else None


def _plates(report: dict[str, Any]) -> list[dict[str, Any]]:
    """Each sliced plate's toolpath. Empty for a job that was not sliced, or whose g-code is gone."""
    project = (report.get("inspection") or {}).get("path")
    if not project:
        return []
    packed = []
    for plate in report.get("plates") or [{"plate": 1}]:
        # PrusaSlicer writes a file per plate; the others keep every plate in one project.
        own = plate.get("gcode")
        try:
            path = pack_plate(Path(own or project), 1 if own else plate["plate"])
        except (OSError, ProjectError, ValueError):
            continue
        if path:
            packed.append({**path, "plate": plate["plate"]})
    return packed


def _printer(report: dict[str, Any]) -> dict[str, Any]:
    printer = report.get("printer") or {}
    presets = PRESETS.get(printer.get("key", DEFAULT_PRINTER))
    return {
        "name": printer.get("name"),
        "bed": printer.get("bed_mm") or [256, 256, 256],
        "motion": presets.motion if presets else "corexy",
    }


def build_viewer(job_dir: Path, report: dict[str, Any]) -> Path | None:
    """Write view.html for the job's mesh, every part where it sits assembled. None without meshes."""
    parts = _parts(report, job_dir.name)
    single = not report.get("parts")
    items = []
    for part in parts:
        stl = _stl(job_dir, part, single)
        if stl is None:
            return None
        items.append({
            "name": part["name"],
            "group": part["object"],
            "color": part["color"],
            "hex": colour_hex(part["color"]),
            "stl": base64.b64encode(stl.read_bytes()).decode("ascii"),
        })
    metrics = report.get("slice_metrics") or {}
    data = {
        "title": report["brief"]["prompt"],
        "status": report.get("status"),
        "minutes": metrics.get("estimated_minutes"),
        "grams": metrics.get("filament_g"),
        "parts": items,
        "printer": _printer(report),
        "plates": _plates(report),
    }
    payload = json.dumps(data).replace("</", "<\\/")
    out = job_dir / "view.html"
    out.write_text(PAGE.replace("__THREE__", THREE).replace("__DATA__", payload), encoding="utf-8")
    return out


PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>print3d viewer</title>
<style>
:root { --bg: #f4f4f2; --panel: rgba(255,255,255,.88); --ink: #1d1d1b; --sub: #6b6b66; --line: #d9d9d4; --grid: #c9c9c3; --mark: #e0482b; }
@media (prefers-color-scheme: dark) {
  :root { --bg: #18181a; --panel: rgba(32,32,35,.88); --ink: #ececea; --sub: #9a9a96; --line: #3a3a3e; --grid: #3a3a3e; --mark: #ff6a4d; }
}
* { box-sizing: border-box; }
[hidden] { display: none !important; }
html, body { margin: 0; height: 100%; background: var(--bg); color: var(--ink);
  font: 13px/1.4 -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; overflow: hidden; }
canvas { display: block; }
#panel { position: absolute; top: 12px; left: 12px; max-width: min(320px, calc(100% - 24px));
  background: var(--panel); border: 1px solid var(--line); border-radius: 10px; padding: 12px 14px;
  backdrop-filter: blur(8px); }
#panel:not([open]) { padding: 8px 12px; }
summary { display: flex; align-items: flex-start; gap: 8px; list-style: none; cursor: pointer; }
summary::-webkit-details-marker { display: none; }
.head { flex: 1; min-width: 0; }
.chev { flex: none; width: 16px; height: 16px; margin-top: 1px; color: var(--sub); transition: transform .15s; }
#panel[open] .chev { transform: rotate(180deg); }
#panel:not([open]) :is(h1, .sub) { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
h1 { font-size: 14px; margin: 0 0 4px; font-weight: 600; }
.sub { color: var(--sub); }
.parts { margin: 10px 0 0; padding: 0; list-style: none; }
.parts label { display: flex; align-items: center; gap: 8px; padding: 2px 0; cursor: pointer; }
.swatch { width: 12px; height: 12px; border-radius: 3px; border: 1px solid var(--line); flex: none; }
.row { display: flex; align-items: center; gap: 8px; margin-top: 10px; flex-wrap: wrap; }
input[type=range] { flex: 1; min-width: 100px; }
button { font: inherit; color: var(--ink); background: transparent; border: 1px solid var(--line);
  border-radius: 6px; padding: 3px 9px; cursor: pointer; }
button[aria-pressed=true] { background: var(--line); }
#hint { position: absolute; bottom: 10px; left: 0; right: 0; text-align: center; color: var(--sub); pointer-events: none; }
#readout { position: absolute; transform: translate(-50%, calc(-100% - 10px)); background: var(--panel);
  border: 1px solid var(--line); border-radius: 6px; padding: 3px 9px; white-space: nowrap;
  pointer-events: none; font-variant-numeric: tabular-nums; }
body.measuring canvas { cursor: crosshair; }
#sim { position: absolute; bottom: 14px; left: 50%; transform: translateX(-50%); width: min(720px, calc(100% - 24px));
  display: flex; align-items: center; gap: 10px; background: var(--panel); border: 1px solid var(--line);
  border-radius: 10px; padding: 8px 12px; backdrop-filter: blur(8px); font-variant-numeric: tabular-nums; }
#sim input { min-width: 60px; accent-color: #00ae42; }
#sim select { font: inherit; color: var(--ink); background: transparent; border: 1px solid var(--line); border-radius: 6px; padding: 3px; }
#play { width: 32px; flex: none; }
#sim-text { white-space: nowrap; }
body.simulating :is(#hint, #wire, #grid-btn, #measure, .model-only) { display: none !important; }
@media (max-width: 560px) { #sim-time { display: none; } }
#error { position: absolute; inset: 0; display: none; align-items: center; justify-content: center; padding: 24px; text-align: center; }
</style>
<script type="importmap">
{ "imports": { "three": "__THREE__/build/three.module.js", "three/addons/": "__THREE__/examples/jsm/" } }
</script>
</head>
<body>
<details id="panel" open>
  <summary>
    <div class="head"><h1 id="title"></h1><div class="sub" id="stats"></div></div>
    <svg class="chev" viewBox="0 0 16 16" aria-hidden="true"><path d="M4 6l4 4 4-4" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>
  </summary>
  <ul class="parts model-only" id="parts"></ul>
  <div class="row model-only" id="explode-row" hidden>
    <span>Explode</span><input type="range" id="explode" min="0" max="1.5" step="0.01" value="0">
  </div>
  <div class="row">
    <button id="reset">Reset view</button>
    <button id="wire" aria-pressed="false">Wireframe</button>
    <button id="grid-btn" aria-pressed="true">Grid</button>
    <button id="measure" aria-pressed="false">Measure</button>
    <button id="simulate" aria-pressed="false" hidden>Simulate print</button>
  </div>
</details>
<script>
// The panel folds to its title, and starts folded in a narrow pane such as the
// Hermes desktop preview. Set before the first paint, so it does not animate;
// only a click is saved, so rebuilds of the page keep the user's own choice.
(() => {
  const panel = document.getElementById('panel');
  let saved = null;
  try { saved = localStorage.getItem('print3d.panel'); } catch {}
  panel.open = saved ? saved === 'open' : window.innerWidth >= 700;
  panel.querySelector('summary').addEventListener('click', () => {
    try { localStorage.setItem('print3d.panel', panel.open ? 'closed' : 'open'); } catch {}
  });
})();
</script>
<div id="hint">Drag to rotate · scroll to zoom · right-drag to pan</div>
<div id="readout" hidden></div>
<div id="sim" hidden>
  <button id="play" aria-label="Play">▶</button>
  <input type="range" id="scrub" min="0" max="1" step="any" value="0" aria-label="Print progress">
  <span id="sim-text"><span id="sim-layer"></span> <span class="sub" id="sim-time"></span></span>
  <select id="sim-plate" aria-label="Plate" hidden></select>
  <select id="speed" aria-label="Speed">
    <option value="1">1×</option><option value="10">10×</option><option value="60">60×</option>
    <option value="fit" selected>Time lapse</option>
  </select>
</div>
<div id="error">Could not load three.js from the CDN. The viewer needs an internet connection the first time.</div>
<script type="application/json" id="data">__DATA__</script>
<script type="module">
import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { STLLoader } from 'three/addons/loaders/STLLoader.js';
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js';

const DATA = JSON.parse(document.getElementById('data').textContent);
const fmt = (n, d = 1) => Number(n).toFixed(d);

const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
renderer.setPixelRatio(window.devicePixelRatio);
document.body.prepend(renderer.domElement);

const scene = new THREE.Scene();
const camera = new THREE.PerspectiveCamera(35, 1, 0.1, 10000);
camera.up.set(0, 0, 1);  // Blender and the bed are Z-up
scene.add(camera);
const sky = new THREE.HemisphereLight(0xffffff, 0x8a8a80, 1.6);
scene.add(sky);
const key = new THREE.DirectionalLight(0xffffff, 1.8);
key.position.set(1, 1, 2);
camera.add(key);  // the light turns with the view, so no face goes black

// Every part where it sits assembled; the whole is centred and stood on the bed.
const loader = new STLLoader();
const meshes = DATA.parts.map(part => {
  const bytes = Uint8Array.from(atob(part.stl), c => c.charCodeAt(0));
  const geometry = loader.parse(bytes.buffer);
  const material = new THREE.MeshStandardMaterial({ color: part.hex, roughness: 0.55, metalness: 0.05 });
  const mesh = new THREE.Mesh(geometry, material);
  mesh.userData = part;
  scene.add(mesh);
  return mesh;
});
const box = new THREE.Box3();
meshes.forEach(m => box.expandByObject(m));
const shift = new THREE.Vector3(-(box.min.x + box.max.x) / 2, -(box.min.y + box.max.y) / 2, -box.min.z);
meshes.forEach(m => { m.geometry.translate(shift.x, shift.y, shift.z); m.geometry.computeBoundingBox(); });
box.translate(shift);
const size = box.getSize(new THREE.Vector3());
const centre = box.getCenter(new THREE.Vector3());
const span = Math.max(size.length(), 1);

// Each fused group moves away from the middle along the line through its own centre.
const groups = {};
meshes.forEach(m => (groups[m.userData.group] ??= []).push(m));
const away = {};
for (const [name, members] of Object.entries(groups)) {
  const g = new THREE.Box3();
  members.forEach(m => g.union(m.geometry.boundingBox));
  away[name] = g.getCenter(new THREE.Vector3()).sub(centre);
}
const lowest = Math.min(...Object.values(away).map(v => v.z));
Object.values(away).forEach(v => { v.z -= lowest; });  // nothing sinks through the bed
function explode(k) {
  meshes.forEach(m => m.position.copy(away[m.userData.group]).multiplyScalar(k));
}

const cell = size.x > 150 || size.y > 150 ? 20 : 10;
const gridSize = Math.ceil(Math.max(size.x, size.y) * 1.6 / cell) * cell;
const grid = new THREE.GridHelper(gridSize, gridSize / cell,
  getComputedStyle(document.documentElement).getPropertyValue('--grid').trim(),
  getComputedStyle(document.documentElement).getPropertyValue('--grid').trim());
grid.rotation.x = Math.PI / 2;
scene.add(grid);

let sim = null;  // the running print simulation, below
const controls = new OrbitControls(camera, renderer.domElement);
controls.enableDamping = true;
function reset() {
  if (sim) return frameSim();
  const dir = new THREE.Vector3(1, -1.2, 0.9).normalize();
  camera.position.copy(centre).addScaledVector(dir, span * 1.9);
  controls.target.copy(centre);
  controls.update();
}

document.getElementById('title').textContent = DATA.title;
document.getElementById('title').title = DATA.title;  // the whole of it while folded to one line
const stats = [`${fmt(size.x)} × ${fmt(size.y)} × ${fmt(size.z)} mm`];
if (DATA.minutes != null) stats.push(`${Math.round(DATA.minutes)} min`);
if (DATA.grams != null) stats.push(`${fmt(DATA.grams)} g`);
document.getElementById('stats').textContent = stats.join(' · ');

if (meshes.length > 1) {
  const list = document.getElementById('parts');
  meshes.forEach(m => {
    const li = document.createElement('li');
    li.innerHTML = `<label><input type="checkbox" checked><span class="swatch"></span><span></span></label>`;
    li.querySelector('.swatch').style.background = m.userData.hex;
    li.querySelector('span:last-child').textContent = `${m.userData.name} (${m.userData.color})`;
    li.querySelector('input').onchange = e => { m.visible = e.target.checked; };
    list.append(li);
  });
}
if (Object.keys(groups).length > 1) {
  document.getElementById('explode-row').hidden = false;
  document.getElementById('explode').oninput = e => explode(Number(e.target.value));
}
document.getElementById('reset').onclick = reset;
const toggle = (id, apply) => {
  const btn = document.getElementById(id);
  btn.onclick = () => { const on = btn.getAttribute('aria-pressed') !== 'true'; btn.setAttribute('aria-pressed', on); apply(on); };
};
toggle('wire', on => meshes.forEach(m => { m.material.wireframe = on; }));
toggle('grid-btn', on => { grid.visible = on; });

// Measure: two clicks on the mesh, and the distance between them. A click within
// a few pixels of a corner of the face under it lands on that corner, so edge to
// edge reads exactly; anywhere else it takes the point on the surface.
const markColour = getComputedStyle(document.documentElement).getPropertyValue('--mark').trim();
const picks = [];
const dots = new THREE.Points(new THREE.BufferGeometry(),
  new THREE.PointsMaterial({ color: markColour, size: 9, sizeAttenuation: false, depthTest: false }));
const rule = new THREE.Line(new THREE.BufferGeometry(), new THREE.LineBasicMaterial({ color: markColour, depthTest: false }));
[dots, rule].forEach(o => { o.renderOrder = 1; o.frustumCulled = false; scene.add(o); });
const readout = document.getElementById('readout');
const hint = document.getElementById('hint');
const hintText = hint.textContent;
let measuring = false;

function drawPicks() {
  dots.geometry.setFromPoints(picks);
  rule.geometry.setFromPoints(picks.length === 2 ? picks : []);
  readout.hidden = picks.length < 2;
  if (picks.length < 2) return;
  const d = picks[1].clone().sub(picks[0]);
  readout.innerHTML = `<b>${fmt(d.length(), 2)} mm</b> <span class="sub">` +
    `Δx ${fmt(Math.abs(d.x))} · Δy ${fmt(Math.abs(d.y))} · Δz ${fmt(Math.abs(d.z))}</span>`;
}
function clearPicks() { picks.length = 0; drawPicks(); }

const ray = new THREE.Raycaster();
function pick(x, y) {
  const r = renderer.domElement.getBoundingClientRect();
  const ndc = new THREE.Vector2((x - r.left) / r.width * 2 - 1, -(y - r.top) / r.height * 2 + 1);
  ray.setFromCamera(ndc, camera);
  const [hit] = ray.intersectObjects(meshes.filter(m => m.visible), false);  // the raycaster ignores .visible
  if (!hit) return null;
  const position = hit.object.geometry.attributes.position;
  let best = hit.point, bestPx = 8;
  for (const i of [hit.face.a, hit.face.b, hit.face.c]) {
    const corner = new THREE.Vector3().fromBufferAttribute(position, i).applyMatrix4(hit.object.matrixWorld);
    const s = corner.clone().project(camera);
    const px = Math.hypot((s.x - ndc.x) * r.width / 2, (s.y - ndc.y) * r.height / 2);
    if (px < bestPx) { best = corner; bestPx = px; }
  }
  return best.clone();
}

// A click, not the end of a drag that turned the view.
let down = null;
renderer.domElement.addEventListener('pointerdown', e => { down = e.button === 0 ? [e.clientX, e.clientY] : null; });
renderer.domElement.addEventListener('pointerup', e => {
  if (!measuring || !down || Math.hypot(e.clientX - down[0], e.clientY - down[1]) > 4) return;
  const p = pick(e.clientX, e.clientY);
  if (!p) return;
  if (picks.length === 2) picks.length = 0;
  picks.push(p);
  drawPicks();
});
toggle('measure', on => {
  measuring = on;
  document.body.classList.toggle('measuring', on);
  hint.textContent = on ? 'Click two points to measure · Esc to clear' : hintText;
  clearPicks();
});
window.addEventListener('keydown', e => { if (e.key === 'Escape') clearPicks(); });
document.getElementById('explode').addEventListener('input', clearPicks);  // the points would stay behind

function placeReadout() {
  if (picks.length < 2) return;
  const mid = picks[0].clone().add(picks[1]).multiplyScalar(0.5).project(camera);
  readout.style.left = `${(mid.x + 1) / 2 * window.innerWidth}px`;
  readout.style.top = `${(1 - mid.y) / 2 * window.innerHeight}px`;
}

function resize() {
  renderer.setSize(window.innerWidth, window.innerHeight);
  camera.aspect = window.innerWidth / window.innerHeight;
  camera.updateProjectionMatrix();
}
window.addEventListener('resize', resize);
resize();
reset();

// Simulate print: the sliced g-code, replayed on a printer that moves like the
// real one. A CoreXY keeps its nozzle at one height while the bed drops; a
// bedslinger slides the bed for Y and lifts the arm. The world stands still at
// the nozzle's height for the first and at the bed's for the second.
const [BX, BY, BZ] = DATA.printer.bed;
const SLINGER = DATA.printer.motion !== 'corexy';
const HOT = new THREE.Color(1, 0.3, 0.04);

async function unpack(plate) {
  const bytes = Uint8Array.from(atob(plate.data), c => c.charCodeAt(0));
  const buffer = await new Response(new Blob([bytes]).stream().pipeThrough(new DecompressionStream('deflate'))).arrayBuffer();
  const n = plate.count;
  const view = (Type, at) => new Type(buffer, at, n);
  const x = view(Int16Array, 0), y = view(Int16Array, 2 * n), z = view(Int16Array, 4 * n), ms = view(Uint16Array, 6 * n);
  const w = view(Uint8Array, 8 * n), h = view(Uint8Array, 9 * n), tool = view(Uint8Array, 10 * n);
  // The g-code knows distance over speed; stretched so the total is the slicer's estimate.
  const end = new Float32Array(n);
  let sum = 0;
  for (let i = 0; i < n; i++) end[i] = sum += ms[i] / 1000;
  const total = plate.minutes ? plate.minutes * 60 : sum;
  for (let i = 0; i < n; i++) end[i] *= total / sum;
  return { n, x, y, z, w, h, tool, end, total, layers: plate.layers };
}

// Every bead is one instance of a five-sided prism, stretched in the vertex
// shader between its two ends. Drawing the first k instances is the print so far.
function beadMesh(path, colors) {
  const { n, x, y, z, w, h, tool, end } = path;
  const palette = colors.map(c => new THREE.Color(c));
  const first = new Uint32Array(n + 1);  // beads laid before move i
  for (let i = 0; i < n; i++) first[i + 1] = first[i] + (i > 0 && w[i] > 0 ? 1 : 0);
  const count = first[n];
  const from = new Float32Array(count * 3), to = new Float32Array(count * 2), shape = new Float32Array(count * 2);
  const when = new Float32Array(count * 2), tint = new Float32Array(count * 3);
  for (let i = 1, k = 0; i < n; i++) {
    if (!w[i]) continue;
    from.set([x[i - 1] / 100 - BX / 2, y[i - 1] / 100 - BY / 2, z[i] / 100], k * 3);
    to.set([x[i] / 100 - BX / 2, y[i] / 100 - BY / 2], k * 2);
    shape.set([w[i] / 100, h[i] / 100], k * 2);
    when.set([end[i - 1], end[i]], k * 2);
    (palette[tool[i]] ?? palette[0]).toArray(tint, k * 3);
    k++;
  }
  const geometry = new THREE.InstancedBufferGeometry();
  const ring = [[-0.5, -0.5], [-0.32, 0], [0.32, 0], [0.5, -0.5], [0.32, -1], [-0.32, -1]];
  const out = [[-1, 0], [-0.5, 0.86], [0.5, 0.86], [1, 0], [0.5, -0.86], [-0.5, -0.86]];
  const position = [], normal = [], index = [];
  for (const u of [0, 1]) ring.forEach(([a, b], i) => { position.push(u, a, b); normal.push(0, ...out[i]); });
  for (let i = 0; i < 6; i++) { const j = (i + 1) % 6; if (i !== 4) index.push(i, i + 6, j, j, i + 6, j + 6); }
  index.push(0, 1, 2, 0, 2, 3, 6, 8, 7, 6, 9, 8);
  geometry.setIndex(index);
  geometry.setAttribute('position', new THREE.Float32BufferAttribute(position, 3));
  geometry.setAttribute('normal', new THREE.Float32BufferAttribute(normal, 3));
  const put = (name, array, size) => geometry.setAttribute(name, new THREE.InstancedBufferAttribute(array, size));
  put('aFrom', from, 3); put('aTo', to, 2); put('aShape', shape, 2); put('aWhen', when, 2); put('aTint', tint, 3);
  geometry.instanceCount = 0;
  const uniforms = { uNow: { value: 0 }, uCool: { value: 1 }, uHot: { value: HOT } };
  const material = new THREE.MeshStandardMaterial({ roughness: 0.42, metalness: 0, side: THREE.DoubleSide });
  material.onBeforeCompile = shader => {
    Object.assign(shader.uniforms, uniforms);
    shader.vertexShader = `attribute vec3 aFrom; attribute vec2 aTo, aShape, aWhen; attribute vec3 aTint;
      uniform float uNow, uCool; varying vec3 vTint; varying float vHeat;
      vec2 along() { vec2 d = aTo - aFrom.xy; float l = length(d); return l > 1e-5 ? d / l : vec2(1.0, 0.0); }
      ` + shader.vertexShader
      .replace('#include <beginnormal_vertex>', `vec2 dir = along();
        vec3 objectNormal = vec3(-dir.y * normal.y, dir.x * normal.y, normal.z);`)
      .replace('#include <begin_vertex>', `
        float laid = clamp((uNow - aWhen.x) / max(aWhen.y - aWhen.x, 1e-6), 0.0, 1.0);
        vec2 stop = mix(aFrom.xy, aTo, laid);
        // Ends overlap a little, so corners close.
        vec2 at = mix(aFrom.xy - dir * aShape.x * 0.3, stop + dir * aShape.x * 0.3, position.x)
          + vec2(-dir.y, dir.x) * position.y * aShape.x;
        vec3 transformed = vec3(at, aFrom.z + position.z * aShape.y);
        vTint = aTint; vHeat = exp(-max(uNow - aWhen.y, 0.0) / uCool);`);
    shader.fragmentShader = 'uniform vec3 uHot; varying vec3 vTint; varying float vHeat;\n' + shader.fragmentShader
      .replace('#include <color_fragment>', 'diffuseColor.rgb = mix(vTint, uHot, vHeat * 0.75);')
      .replace('#include <emissivemap_fragment>', 'totalEmissiveRadiance += uHot * vHeat * 0.55;');
  };
  const mesh = new THREE.Mesh(geometry, material);
  mesh.frustumCulled = false;
  return { mesh, first, uniforms };
}

function buildPrinter() {
  const env = new THREE.PMREMGenerator(renderer).fromScene(new RoomEnvironment(), 0.04).texture;
  const mat = (color, roughness, metalness) => new THREE.MeshStandardMaterial({ color, roughness, metalness, envMap: env, envMapIntensity: 0.7 });
  const shell = mat(0x2b2e33, 0.5, 0.3), dark = mat(0x15171a, 0.6, 0.2), steel = mat(0xb9bec6, 0.25, 0.9), brass = mat(0xd9a441, 0.3, 0.9);
  const green = mat(0x00ae42, 0.45, 0.1);
  // Light from one side, so layer lines and walls read.
  const lamp = new THREE.DirectionalLight(0xfff4e6, 2.6), back = new THREE.DirectionalLight(0xbfd8ff, 1.2);
  lamp.position.set(-1.2, -0.5, 1); back.position.set(1, 1, 0.5);
  const root = new THREE.Group(), bed = new THREE.Group(), arm = new THREE.Group(), head = new THREE.Group();
  const block = (parent, material, sx, sy, sz, px, py, pz) => {
    const m = new THREE.Mesh(new THREE.BoxGeometry(sx, sy, sz), material);
    m.position.set(px, py, pz); parent.add(m); return m;
  };
  const rod = (parent, material, r1, r2, length, px, py, pz, axis = 'z') => {
    const m = new THREE.Mesh(new THREE.CylinderGeometry(r2, r1, length, 32), material);
    if (axis === 'z') m.rotation.x = Math.PI / 2; if (axis === 'x') m.rotation.z = Math.PI / 2;
    m.position.set(px, py, pz); parent.add(m); return m;
  };

  const frame = [];  // beams that fade when they stand between a close camera and the part
  const beam = (...args) => frame.push(block(root, Object.assign(shell.clone(), { transparent: true }), ...args));

  // The plate, with a 10 mm grid, on its carriage.
  block(bed, mat(0x101214, 0.85, 0), BX + 6, BY + 6, 1.2, 0, 0, -0.7);
  block(bed, steel, BX + 2, BY + 2, 5, 0, 0, -4);
  const lines = [];
  for (let x = -BX / 2; x <= BX / 2 + 0.01; x += 10) lines.push(x, -BY / 2, 0, x, BY / 2, 0);
  for (let y = -BY / 2; y <= BY / 2 + 0.01; y += 10) lines.push(-BX / 2, y, 0, BX / 2, y, 0);
  const ruled = new THREE.LineSegments(new THREE.BufferGeometry(), new THREE.LineBasicMaterial({ color: 0x59616a, transparent: true, opacity: 0.6 }));
  ruled.geometry.setAttribute('position', new THREE.Float32BufferAttribute(lines, 3));
  bed.add(ruled);

  // The toolhead, with the nozzle's tip at its origin.
  const tilt = rod(head, brass, 0.5, 3, 3.5, 0, 0, 1.75);
  tilt.material = brass;
  const nut = new THREE.Mesh(new THREE.CylinderGeometry(3.6, 3.6, 3, 6), brass);
  nut.rotation.x = Math.PI / 2; nut.position.z = 5; head.add(nut);
  block(head, steel, 11, 9, 6, 0, 0, 9.5);
  block(head, shell, 32, 26, 34, 0, 3, 30);
  block(head, dark, 24, 1, 24, 0, -10.4, 30);
  const fan = rod(head, shell, 9.5, 9.5, 1.6, 0, -10.8, 30, 'y'), hub = rod(head, green, 3, 3, 2.4, 0, -11, 30, 'y');
  const blades = new THREE.Group();
  for (let i = 0; i < 7; i++) {
    const blade = block(new THREE.Group(), dark, 5.6, 0.5, 2.4, 5.6, 0, 0);
    const spoke = new THREE.Group(); spoke.rotation.y = i * 2 * Math.PI / 7; spoke.add(blade); blades.add(spoke);
  }
  blades.position.set(0, -11.9, 30); head.add(blades);
  block(head, green, 32.2, 26.2, 1.6, 0, 3, 47.8);
  const glow = new THREE.PointLight(0xff7a30, 900, 60, 2);
  glow.position.set(0, -2, 1.5); head.add(glow);
  // Filament comes down a tube from above.
  const tube = new THREE.CatmullRomCurve3([[0, 3, 47], [0, 6, 75], [14, 26, 104], [40, 60, 118]].map(p => new THREE.Vector3(...p)));
  head.add(new THREE.Mesh(new THREE.TubeGeometry(tube, 40, 2, 10), new THREE.MeshStandardMaterial({ color: 0xe8ecef, roughness: 0.3, transparent: true, opacity: 0.55 })));

  const rail = 26;  // the X rail runs behind the head, this far above the nozzle
  if (SLINGER) {
    const post = BX / 2 + 34, single = DATA.printer.motion === 'cantilever', reach = single ? post + 6 : post;
    block(arm, steel, 2 * reach, 7, 12, single ? 3 - post / 2 + reach / 2 - 3 : 0, 22, rail + 4);
    for (const side of single ? [-1] : [-1, 1]) {
      block(root, shell, 18, 22, BZ + 70, side * post, 26, (BZ + 70) / 2 - 24);
      rod(root, steel, 2.4, 2.4, BZ + 50, side * (post - 13), 20, (BZ + 50) / 2 - 12);
      block(arm, dark, 30, 26, 32, side * (post - 6), 24, rail + 4);
    }
    if (!single) block(root, shell, 2 * post + 18, 22, 14, 0, 26, BZ + 46);
    block(root, shell, 2 * post + 18, 92, 20, 0, 26, -32);
    block(root, dark, 44, BY + 60, 12, 0, 0, -24);
    for (const side of [-1, 1]) rod(root, steel, 3, 3, BY + 60, side * 13, 0, -14, 'y');
    arm.add(head);
  } else {
    const px = BX / 2 + 30, py = BY / 2 + 34, top = 74, floor = -BZ - 40;
    for (const a of [-1, 1]) for (const b of [-1, 1]) beam(12, 12, top - floor, a * px, b * py, (top + floor) / 2);
    for (const z of [top, floor]) {
      for (const b of [-1, 1]) beam(2 * px + 12, 12, 12, 0, b * py, z);
      for (const a of [-1, 1]) beam(12, 2 * py + 12, 12, a * px, 0, z);
    }
    for (const a of [-1, 1]) {
      rod(root, steel, 3.5, 3.5, 2 * py, a * (px - 14), 0, rail + 4, 'y');
      rod(root, steel, 3, 3, -floor + 20, a * (BX / 2 + 12), BY / 2 - 20, (floor + 20) / 2);
      block(arm, dark, 20, 26, 20, a * (px - 14), 0, rail + 4);
      block(bed, dark, 26, 22, 14, a * (BX / 2 + 8), BY / 2 - 20, -10);
    }
    block(arm, steel, 2 * (px - 14), 7, 10, 0, 22, rail + 4);
    for (const x of [-1, 1]) block(arm, dark, 20, 22, 10, x * (px - 14), 14, rail + 4);
    arm.add(head);
  }
  root.add(bed, arm, lamp, back);
  root.updateMatrixWorld(true);
  const boxes = frame.map(m => new THREE.Box3().setFromObject(m));
  return {
    root, bed,
    move(x, y, z, spin) {
      head.position.x = x;
      if (SLINGER) { bed.position.y = -y; arm.position.z = z; } else { arm.position.y = y; bed.position.z = -z; }
      blades.rotation.y = spin;
    },
    clear(dt) {
      const reach = camera.position.distanceTo(controls.target), close = reach < Math.hypot(BX, BY, BZ) * 1.3;
      frame.forEach((m, i) => {
        const hide = close && boxes[i].distanceToPoint(camera.position) < reach * 0.9;
        const o = m.material.opacity = Math.min(1, Math.max(0, m.material.opacity + (hide ? -4 : 4) * dt));
        m.visible = o > 0; m.material.depthWrite = o === 1;
      });
    },
    warm(on) { glow.intensity = on ? 900 : 0; },
  };
}

const ui = Object.fromEntries(['simulate', 'sim', 'play', 'scrub', 'sim-layer', 'sim-time', 'sim-plate', 'speed'].map(id => [id, document.getElementById(id)]));
const clock = s => { s = Math.round(s); const h = Math.floor(s / 3600), m = String(Math.floor(s / 60) % 60);
  return (h ? h + ':' + m.padStart(2, '0') : m) + ':' + String(s % 60).padStart(2, '0'); };
const loaded = {};
let printer = null;

async function loadPlate(i) {
  if (!loaded[i]) {
    const plate = DATA.plates[i], path = await unpack(plate);
    // One part takes the colour it was asked for; several take the slicer's filaments.
    const colors = DATA.parts.length === 1 || !plate.colors.length ? [DATA.parts[0].hex] : plate.colors;
    const beads = beadMesh(path, colors);
    const reach = new THREE.Box2();
    for (let k = 1; k < path.n; k++) if (path.w[k]) reach.expandByPoint(new THREE.Vector2(path.x[k] / 100 - BX / 2, path.y[k] / 100 - BY / 2));
    loaded[i] = { path, beads, reach, height: Math.max(...path.layers.map(k => path.z[k] / 100)) };
  }
  return loaded[i];
}

// Where the print is at `t` seconds, for both the beads and the machine.
function seek(t) {
  const { path, beads } = sim;
  sim.t = t = Math.min(Math.max(t, 0), path.total);
  let lo = 0, hi = path.n - 1;
  while (lo < hi) { const mid = (lo + hi) >> 1; if (path.end[mid] < t) lo = mid + 1; else hi = mid; }
  const i = Math.max(lo, 1), done = t >= path.total;
  const u = Math.min(1, Math.max(0, (t - path.end[i - 1]) / Math.max(path.end[i] - path.end[i - 1], 1e-6)));
  const at = a => (a[i - 1] + (a[i] - a[i - 1]) * u) / 100;
  beads.mesh.geometry.instanceCount = beads.first[t > 0 ? i + 1 : 0];
  beads.uniforms.uNow.value = t;
  beads.uniforms.uCool.value = done ? 1e-3 : Math.max(sim.rate * 0.35, 1.5);
  if (!done) sim.park = 0;
  const p = sim.park * sim.park * (3 - 2 * sim.park), px = at(path.x) - BX / 2, py = at(path.y) - BY / 2;
  printer.move(px + (-BX / 2 + 20 - px) * p, py + ((SLINGER ? (sim.reach.min.y + sim.reach.max.y) / 2 : BY / 2 - 20) - py) * p, at(path.z) + 12 * p, sim.spin);
  printer.warm(!done);
  let layer = 0;
  while (layer < path.layers.length && path.layers[layer] <= i) layer++;
  ui['sim-layer'].textContent = `Layer ${Math.max(layer, 1)}/${path.layers.length}`;
  ui['sim-time'].textContent = `${clock(t)} / ${clock(path.total)}`;
  ui.scrub.value = t / path.total;
}

function setRate() { sim.rate = ui.speed.value === 'fit' ? Math.max(1, sim.path.total / 40) : Number(ui.speed.value); }
function setPlaying(on) {
  sim.playing = on;
  ui.play.textContent = on ? '❚❚' : '▶';
  ui.play.setAttribute('aria-label', on ? 'Pause' : 'Play');
}

// Start on the whole machine, then move in on the part.
function frameSim(from = 0) {
  const { reach, height } = sim, mid = reach.getCenter(new THREE.Vector2()), wide = reach.getSize(new THREE.Vector2()).length();
  const close = new THREE.Vector3(mid.x, SLINGER ? 0 : mid.y, SLINGER ? height / 2 : 4 - height * 0.5);
  const far = new THREE.Vector3(0, 0, SLINGER ? BZ / 3 : -BZ / 3);
  const near = Math.max(wide * 1.75, height * 2.8, 135) * Math.max(1, 1.3 / camera.aspect), whole = Math.hypot(BX, BY, BZ) * 2 * Math.max(1, 1.3 / camera.aspect);
  sim.dolly = { u: from, close, far, near, whole };
  if (matchMedia('(prefers-reduced-motion: reduce)').matches) sim.dolly.u = 1;
  dolly(0);
}
function dolly(dt) {
  const d = sim.dolly;
  if (!d) return;
  d.u = Math.min(1, d.u + dt / 3.5);
  const e = d.u * d.u * (3 - 2 * d.u), angle = -1.02 - 0.35 * (1 - e), rise = 0.42 + 0.12 * e;
  const distance = d.whole * (d.near / d.whole) ** e;
  controls.target.lerpVectors(d.far, d.close, e);
  camera.position.set(Math.cos(angle) * Math.cos(rise), Math.sin(angle) * Math.cos(rise), Math.sin(rise)).multiplyScalar(distance).add(controls.target);
  if (d.u >= 1) sim.dolly = null;
}
for (const type of ['pointerdown', 'wheel']) renderer.domElement.addEventListener(type, () => { if (sim) sim.dolly = null; });

async function startSim(i) {
  const plate = await loadPlate(i);
  printer ??= buildPrinter();
  if (sim) printer.bed.remove(sim.beads.mesh);
  sim = { ...plate, t: 0, rate: 1, spin: 0, park: 0, playing: false, dolly: null };
  printer.bed.add(plate.beads.mesh);
  scene.add(printer.root);
  sky.intensity = 0.55; key.intensity = 0.7;
  setRate();
  seek(0);
  frameSim();
  setPlaying(true);
}
function stopSim() {
  printer.bed.remove(sim.beads.mesh);
  scene.remove(printer.root);
  sky.intensity = 1.6; key.intensity = 1.8;
  sim = null;
  reset();
}
const shown = new Map();
if (DATA.plates.length && 'DecompressionStream' in window) {
  ui.simulate.hidden = false;
  DATA.plates.forEach((p, i) => ui['sim-plate'].add(new Option(`Plate ${p.plate}`, i)));
  ui['sim-plate'].hidden = DATA.plates.length < 2;
  ui['sim-plate'].onchange = e => startSim(Number(e.target.value));
  toggle('simulate', async on => {
    if (on) {
      if (measuring) document.getElementById('measure').click();
      [...meshes, grid].forEach(o => { shown.set(o, o.visible); o.visible = false; });
      await startSim(Number(ui['sim-plate'].value));
    } else {
      stopSim();
      shown.forEach((visible, o) => { o.visible = visible; });
    }
    document.body.classList.toggle('simulating', on);
    ui.sim.hidden = !on;
    ui.simulate.textContent = on ? 'Back to model' : 'Simulate print';
  });
  const play = () => { if (!sim.playing && sim.t >= sim.path.total) seek(0); setPlaying(!sim.playing); };
  ui.play.onclick = play;
  ui.scrub.oninput = e => seek(Number(e.target.value) * sim.path.total);
  ui.speed.onchange = setRate;
  window.addEventListener('keydown', e => {
    if (sim && e.code === 'Space' && !e.target.closest('button, select')) { e.preventDefault(); play(); }
  });
}

function step(dt) {
  if (!sim) return;
  dolly(dt);
  printer.clear(dt);
  if (sim.t >= sim.path.total && sim.park < 1) {  // finished: the head clears the part
    sim.park = Math.min(1, sim.park + dt / 1.2);
    seek(sim.t);
  }
  if (!sim.playing) return;
  sim.spin += dt * 25;
  seek(sim.t + dt * sim.rate);
  if (sim.t >= sim.path.total) setPlaying(false);
}
let last = performance.now();
renderer.setAnimationLoop(now => {
  step(Math.min((now - last) / 1000, 0.1));
  last = now;
  controls.update(); placeReadout(); renderer.render(scene, camera);
});
</script>
<script>
// A module that never ran means the CDN import failed.
window.addEventListener('load', () => setTimeout(() => {
  if (!document.querySelector('canvas')) document.getElementById('error').style.display = 'flex';
}, 1500));
</script>
</body>
</html>
"""
