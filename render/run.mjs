// Render the isometric map tile by tile in headless Chromium (hardware WebGL via Vulkan).
//
//   node render/run.mjs crop <x> <y> <w> <h> [--scale 3] [--out file.png]   one region, for iterating
//   node render/run.mjs all [--scale 3] [--tile 2048]                       every tile into out/tiles/
//   --kuwahara N   painterly smoothing radius in pixels (0 = off)
//   --pass objects a mask instead: white where buildings and trees stand above the ground (into out/tiles-<scale>-objects/)
//   --look 135     the compass direction the camera looks in; 45 (north-east) is the default, other views get -v<look>
import { createServer } from 'node:http';
import { readFile, realpath, mkdir, writeFile } from 'node:fs/promises';
import { extname, join, resolve, sep } from 'node:path';
import { chromium } from 'playwright';

const ROOT = resolve(import.meta.dirname, '..');
const TYPES = { '.html': 'text/html', '.js': 'text/javascript', '.mjs': 'text/javascript', '.json': 'application/json', '.png': 'image/png', '.bin': 'application/octet-stream' };

function arg(name, fallback) {
  const i = process.argv.indexOf(`--${name}`);
  return i > 0 ? process.argv[i + 1] : fallback;
}

const ALLOWED_DIRS = ['render', 'data/build', 'node_modules'].map((d) => join(ROOT, d));

async function serve() {
  const allowedReal = (await Promise.all(ALLOWED_DIRS.map((d) => realpath(d).catch(() => null)))).filter(Boolean).map((d) => d + sep);
  let expectedHost = null;
  const server = createServer(async (req, res) => {
    if (expectedHost && req.headers.host !== expectedHost) return res.writeHead(403).end();
    let pathname;
    try {
      pathname = decodeURIComponent(new URL(req.url, 'http://x').pathname);
    } catch {
      return res.writeHead(400).end();
    }
    if (pathname.includes('\0')) return res.writeHead(400).end();
    const path = resolve(ROOT, '.' + pathname);
    if (!ALLOWED_DIRS.some((dir) => path.startsWith(dir + sep))) return res.writeHead(403).end();
    try {
      const real = await realpath(path);
      if (!allowedReal.some((dir) => real.startsWith(dir))) return res.writeHead(403).end();
      const body = await readFile(real);
      res.writeHead(200, {
        'content-type': TYPES[extname(real)] || 'application/octet-stream',
        'x-content-type-options': 'nosniff',
      }).end(body);
    } catch {
      res.writeHead(404).end();
    }
  });
  return new Promise((ok) => server.listen(0, '127.0.0.1', () => {
    expectedHost = `127.0.0.1:${server.address().port}`;
    ok(server);
  }));
}

async function openScene(scale, kuwahara, pass, look) {
  const server = await serve();
  let browser = null;
  try {
    browser = await chromium.launch({
      headless: true,
      // Hardware WebGL via Vulkan by default; CHROMIUM_ARGS overrides it (the container uses software SwiftShader).
      args: process.env.CHROMIUM_ARGS?.split(' ').filter(Boolean) ?? ['--use-angle=vulkan', '--ignore-gpu-blocklist', '--enable-gpu-rasterization'],
    });
    const page = await browser.newPage();
    page.on('console', (m) => m.type() === 'error' && console.error('page:', m.text()));
    page.on('pageerror', (e) => console.error('page error:', e.message));
    const qs = new URLSearchParams({ scale, kuwahara, pass, look });
    await page.goto(`http://127.0.0.1:${server.address().port}/render/index.html?${qs}`);
    await page.waitForFunction(() => window.ready || window.loadError, null, { timeout: 300_000 });
    const err = await page.evaluate(() => window.loadError);
    if (err) throw new Error(err);
    const info = await page.evaluate(() => window.sceneInfo);
    return { page, info, close: async () => { await browser.close(); server.close(); } };
  } catch (err) {
    if (browser) await browser.close().catch(() => {});
    server.close();
    throw err;
  }
}

async function renderTo(page, file, x, y, w, h) {
  const url = await page.evaluate(([x, y, w, h]) => window.renderTile(x, y, w, h), [x, y, w, h]);
  if (typeof url !== 'string' || !url.startsWith('data:image/png;base64,')) {
    throw new Error('Unexpected render output format');
  }
  await writeFile(file, Buffer.from(url.slice('data:image/png;base64,'.length), 'base64'));
}

const mode = process.argv[2];
const scale = parseFloat(arg('scale', '3'));
const kuwahara = parseInt(arg('kuwahara', '0'));
const pass = arg('pass', 'color');
const look = parseFloat(arg('look', '45'));
const t0 = Date.now();
const { page, info, close } = await openScene(scale, kuwahara, pass, look);
try {
  console.log(`scene ready in ${((Date.now() - t0) / 1000).toFixed(1)}s, full image ${info.width} x ${info.height}`);

  if (mode === 'crop') {
    const [x, y, w, h] = process.argv.slice(3, 7).map(Number);
    const out = arg('out', join(ROOT, 'out', 'crop.png'));
    await mkdir(join(out, '..'), { recursive: true });
    await renderTo(page, out, x, y, w, h);
    console.log(`wrote ${out}`);
  } else if (mode === 'all') {
    const tile = parseInt(arg('tile', '2048'));
    const dir = join(ROOT, 'out', `tiles-${scale}${pass === 'color' ? '' : `-${pass}`}${look === 45 ? '' : `-v${look}`}`);
    await mkdir(dir, { recursive: true });
    const cols = Math.ceil(info.width / tile), rows = Math.ceil(info.height / tile);
    for (let r = 0; r < rows; r++) {
      for (let c = 0; c < cols; c++) {
        const w = Math.min(tile, info.width - c * tile), h = Math.min(tile, info.height - r * tile);
        await renderTo(page, join(dir, `${String(r).padStart(2, '0')}_${String(c).padStart(2, '0')}.png`), c * tile, r * tile, w, h);
      }
      console.log(`row ${r + 1}/${rows}`);
    }
    await writeFile(join(dir, 'layout.json'), JSON.stringify({ ...info, tile, cols, rows }));
    console.log(`done in ${((Date.now() - t0) / 1000).toFixed(1)}s`);
  } else {
    console.error('usage: node render/run.mjs crop x y w h | all');
  }
} finally {
  await close();
}
