// Record the viewer's print simulation from a job's page, frame by frame.
// Needs Node 22+, Google Chrome and ffmpeg (with .venv for the WebP).
//
//   print3d make "a 150 mm twisted six-lobed vase" --script examples/twisted_vase.py
//   node scripts/print_media.mjs jobs/a_150_mm_twisted_six_lobed_vas/view.html   # writes docs/print.webp and .mp4
import { execFileSync, spawn } from 'node:child_process';
import { mkdtemp, readFile, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';

const FPS = 24, SECONDS = 14, W = 1280, H = 720;
const root = resolve(import.meta.dirname, '..'), work = await mkdtemp(join(tmpdir(), 'print3d-'));

// The same page, but the clock is ours and the print takes 11 seconds.
const LOOP = 'let last = performance.now();\nrenderer.setAnimationLoop(now => {\n  step(Math.min((now - last) / 1000, 0.1));\n  last = now;\n';
const html = await readFile(resolve(process.argv[2]), 'utf8');
if (!html.includes(LOOP)) throw Error('the viewer changed: update LOOP');
const page = join(work, 'view.html');
await writeFile(page, html.replace(LOOP, 'window.frame = (dt => {\n  if (sim) sim.rate = sim.path.total / 11;\n  step(dt);\n')
  .replace('prefers-color-scheme: dark', 'min-width: 1px'));

const chrome = spawn(process.env.CHROME ?? '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  ['--headless=new', '--use-angle=metal', '--hide-scrollbars', '--no-first-run', '--remote-debugging-port=0', `--user-data-dir=${join(work, 'profile')}`, 'about:blank']);
const port = await new Promise(done => chrome.stderr.on('data', d => { const m = /127\.0\.0\.1:(\d+)\/dev/.exec(d); if (m) done(m[1]); }));
const target = (await (await fetch(`http://127.0.0.1:${port}/json`)).json()).find(t => t.type === 'page');
const socket = new WebSocket(target.webSocketDebuggerUrl);
await new Promise(done => { socket.onopen = done; });
const waiting = new Map();
let id = 0;
socket.onmessage = e => { const m = JSON.parse(e.data); waiting.get(m.id)?.(m.result); };
const cdp = (method, params = {}) => new Promise(done => { waiting.set(++id, done); socket.send(JSON.stringify({ id, method, params })); });
const js = async expression => (await cdp('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true })).result?.value;
const until = async test => { for (let i = 0; !(await js(test)); i++) { if (i > 200) throw Error(`never: ${test}`); await new Promise(r => setTimeout(r, 100)); } };

try {
  await cdp('Emulation.setDeviceMetricsOverride', { width: W, height: H, deviceScaleFactor: 1, mobile: false });
  await cdp('Page.navigate', { url: pathToFileURL(page).href });
  await until('!!window.frame');
  await js('document.getElementById("simulate").click()');
  await until('!document.getElementById("sim").hidden');
  for (let f = 0; f < FPS * SECONDS; f++) {
    await js(`frame(${1 / FPS})`);
    const { data } = await cdp('Page.captureScreenshot', { format: 'png' });
    await writeFile(join(work, `${String(f).padStart(4, '0')}.png`), Buffer.from(data, 'base64'));
  }
} finally {
  chrome.kill();
}
execFileSync('ffmpeg', ['-v', 'error', '-y', '-framerate', FPS, '-i', join(work, '%04d.png'), '-c:v', 'libx264', '-crf', '20', '-preset', 'slow',
  '-pix_fmt', 'yuv420p', '-movflags', '+faststart', join(root, 'docs/print.mp4')]);
execFileSync(join(root, '.venv/bin/python'), ['-c', `
import sys, glob
from PIL import Image
frames = [Image.open(p).convert("RGB").resize((960, 540), Image.LANCZOS) for p in sorted(glob.glob(sys.argv[1] + "/*.png"))[::2]]
frames[0].save(sys.argv[2], save_all=True, append_images=frames[1:], duration=[round(2000 / ${FPS})] * (len(frames) - 1) + [1500], loop=0, quality=62, method=4)
`, work, join(root, 'docs/print.webp')]);
