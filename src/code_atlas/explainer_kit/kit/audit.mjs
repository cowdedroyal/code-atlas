#!/usr/bin/env node
// Real-Chrome geometry auditor for packed <ex-scene> explainer cards.
// Usage: node audit.mjs [--json] [--viewport=1600x900] <packed-html-or-dir> [...]
// Checks every frame in normal + Cinema mode (with simulated scale=2.5 host message):
//   text-overflow, text-overlap, node-overlap, edge-label-overlap, elabel-pill-overflow,
//   elabel-node-overlap, edge-crosses-node, cinema-clip, cinema-caption-overlap,
//   cinema-caption-scroll, cinema-scale-leak, cinema-min-font, cinema-stage-fill.
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const rawArgs = process.argv.slice(2);
const jsonOut = rawArgs.includes('--json');
const vpArg = rawArgs.find(a => a.startsWith('--viewport='));
const [vpW, vpH] = vpArg ? vpArg.split('=')[1].split('x').map(Number) : [1600, 900];
const targets = rawArgs.filter(a => !a.startsWith('--'));
if (!targets.length) {
  console.error('Usage: node audit.mjs [--json] [--viewport=1600x900] <packed-html-or-dir> [...]');
  process.exit(2);
}

const files = [];
function collect(dir, depth = 0) {
  if (depth > 3) return;
  const idx = path.join(dir, 'index.html');
  if (fs.existsSync(idx)) { files.push(idx); return; }
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    if (entry.isDirectory()) collect(path.join(dir, entry.name), depth + 1);
  }
}
for (const a of targets) {
  const p = path.resolve(a);
  if (fs.statSync(p).isFile()) files.push(p);
  else collect(p, 0);
}

const candidates = [
  process.env.CHROME_PATH,
  process.env.CHROME,
  'C:/Program Files/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
  '/usr/bin/google-chrome',
  '/usr/bin/chromium',
  '/usr/bin/chromium-browser',
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
];
const chrome = candidates.find(p => p && fs.existsSync(p));
if (!chrome) {
  if (jsonOut) console.log(JSON.stringify({ skipped: true, reason: 'no Chrome/Chromium/Edge found' }));
  else console.error('No Chrome/Chromium/Edge found; set CHROME_PATH');
  process.exit(3);
}

const port = 9300 + Math.floor(Math.random() * 500);
const udd = fs.mkdtempSync(path.join(os.tmpdir(), 'scene-audit-'));
const proc = spawn(chrome, [
  '--headless=new', '--disable-gpu', '--hide-scrollbars', '--no-first-run',
  '--disable-extensions', '--disable-background-networking',
  '--remote-debugging-port=' + port, '--user-data-dir=' + udd,
  `--window-size=${vpW},${vpH}`, 'about:blank',
], { stdio: 'ignore' });

const sleep = ms => new Promise(r => setTimeout(r, ms));
let ws, nextId = 1;
const pending = new Map();
function send(method, params = {}) {
  return new Promise((resolve, reject) => {
    const id = nextId++;
    pending.set(id, { resolve, reject });
    ws.send(JSON.stringify({ id, method, params }));
  });
}

async function connect() {
  for (let i = 0; i < 60; i++) {
    try {
      const r = await fetch(`http://127.0.0.1:${port}/json/list`);
      const list = await r.json();
      const page = list.find(t => t.type === 'page');
      if (page?.webSocketDebuggerUrl) {
        ws = new WebSocket(page.webSocketDebuggerUrl);
        await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
        ws.onmessage = ev => {
          const msg = JSON.parse(ev.data);
          if (msg.id && pending.has(msg.id)) {
            const { resolve, reject } = pending.get(msg.id);
            pending.delete(msg.id);
            msg.error ? reject(new Error(msg.error.message)) : resolve(msg.result);
          }
        };
        await send('Page.enable');
        await send('Runtime.enable');
        await send('Emulation.setDeviceMetricsOverride', { width: vpW, height: vpH, deviceScaleFactor: 1, mobile: false });
        return;
      }
    } catch {}
    await sleep(120);
  }
  throw new Error('Could not connect to headless Chrome');
}

async function waitLoaded(timeout = 12000) {
  const until = Date.now() + timeout;
  while (Date.now() < until) {
    try {
      const r = await send('Runtime.evaluate', {
        awaitPromise: true, returnByValue: true,
        expression: `(async () => {
          if (location.protocol !== 'file:' || document.readyState !== 'complete') return false;
          if (document.fonts && document.fonts.ready) await document.fonts.ready.catch(() => {});
          void document.body.offsetWidth;
          return true;
        })()`
      });
      if (r.result?.value) return true;
    } catch {}
    await sleep(50);
  }
  return false;
}

async function evalJs(expression) {
  const r = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true });
  if (r.exceptionDetails) throw new Error(r.exceptionDetails.text || 'JS error');
  return r.result?.value;
}

const AUDIT_FN = `(() => {
  const issues = [];
  const scenes = [...document.querySelectorAll('ex-scene')].filter(s => s.__scene);
  if (!scenes.length) return { frames: 0, issues: [] };
  const sc = scenes[0];
  const total = sc.__scene.count;
  const ov = (a, b, pad = 2) =>
    Math.min(a.right, b.right) - Math.max(a.left, b.left) > pad &&
    Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > pad;

  const checkFrame = (fi, mode) => {
    const svg = sc.querySelector('svg');
    const svb = svg.getBoundingClientRect();
    const vb = svg.viewBox?.baseVal;
    const svgScale = (vb && vb.width > 0 && vb.height > 0) ? Math.min(svb.width / vb.width, svb.height / vb.height) : 1;
    const ctm = svg.getScreenCTM();

    const nodes = [...svg.querySelectorAll('.ex-node:not(.is-hidden)')];
    const nodeBoxes = [];
    for (const g of nodes) {
      const shape = g.querySelector('.ex-shape');
      if (!shape) continue;
      const sb = shape.getBoundingClientRect();
      if (sb.width < 2 || sb.height < 2) continue;
      const nid = g.getAttribute('data-id') || '';
      const title = g.querySelector('.ex-label')?.textContent || nid;
      nodeBoxes.push({ g, id: nid, sb, title });

      const texts = [...g.querySelectorAll('text')].filter(t => {
        if (t.closest('.ex-node-badge')) return false;
        if (getComputedStyle(t).display === 'none') return false;
        const r = t.getBoundingClientRect();
        return r.width > 0.5 && r.height > 0.5;
      });
      const tBoxes = texts.map(t => ({ t, r: t.getBoundingClientRect(), txt: (t.textContent || '').trim() }));
      for (const tb of tBoxes) {
        if (tb.r.left < sb.left - 3 || tb.r.right > sb.right + 3 || tb.r.top < sb.top - 3 || tb.r.bottom > sb.bottom + 3) {
          issues.push({
            mode, frame: fi + 1, type: 'text-overflow', text: tb.txt.slice(0, 48), node: title,
            hint: \`frame \${fi + 1}: text "\${tb.txt.slice(0, 36)}" overflows node "\${title}" — shorten row/label text\`,
          });
        }
      }
      for (let i = 0; i < tBoxes.length; i++) {
        for (let j = i + 1; j < tBoxes.length; j++) {
          if (ov(tBoxes[i].r, tBoxes[j].r, 2)) {
            issues.push({
              mode, frame: fi + 1, type: 'text-overlap', a: tBoxes[i].txt.slice(0, 32), b: tBoxes[j].txt.slice(0, 32), node: title,
              hint: \`frame \${fi + 1}: texts "\${tBoxes[i].txt.slice(0, 24)}" and "\${tBoxes[j].txt.slice(0, 24)}" overlap inside "\${title}"\`,
            });
          }
        }
      }
    }

    for (let i = 0; i < nodeBoxes.length; i++) {
      for (let j = i + 1; j < nodeBoxes.length; j++) {
        if (ov(nodeBoxes[i].sb, nodeBoxes[j].sb, 3)) {
          issues.push({
            mode, frame: fi + 1, type: 'node-overlap', a: nodeBoxes[i].title, b: nodeBoxes[j].title,
            hint: \`frame \${fi + 1}: nodes "\${nodeBoxes[i].title}" and "\${nodeBoxes[j].title}" overlap\`,
          });
        }
      }
    }

    // Edge labels: both v4 (.ex-elabel-g) and v3 (.ex-edge-label) selectors.
    const v4Pills = [...svg.querySelectorAll('.ex-elabel-g:not(.is-hidden)')];
    const pills = v4Pills.length
      ? v4Pills.map(g => ({
          g,
          r: (g.querySelector('.ex-elabel-bg') || g).getBoundingClientRect(),
          tx: g.querySelector('text')?.getBoundingClientRect(),
          txt: (g.querySelector('text')?.textContent || '').trim(),
        })).filter(p => p.r.width > 1)
      : [...svg.querySelectorAll('text.ex-edge-label')].filter(t => {
          const cs = getComputedStyle(t);
          return cs.display !== 'none' && cs.visibility !== 'hidden' && parseFloat(cs.opacity || '1') > 0.1;
        }).map(t => ({
          g: t, r: t.getBoundingClientRect(), tx: t.getBoundingClientRect(), txt: (t.textContent || '').trim(),
        })).filter(p => p.r.width > 1);

    for (let i = 0; i < pills.length; i++) {
      const p = pills[i];
      if (p.tx && p.r !== p.tx && (p.tx.left < p.r.left - 3 || p.tx.right > p.r.right + 3)) {
        issues.push({
          mode, frame: fi + 1, type: 'elabel-pill-overflow', text: p.txt.slice(0, 40),
          hint: \`frame \${fi + 1}: edge label "\${p.txt.slice(0, 32)}" overflows its pill\`,
        });
      }
      for (let j = i + 1; j < pills.length; j++) {
        if (ov(p.r, pills[j].r, 2)) {
          issues.push({
            mode, frame: fi + 1, type: 'edge-label-overlap', a: p.txt.slice(0, 30), b: pills[j].txt.slice(0, 30),
            hint: \`frame \${fi + 1}: edge labels "\${p.txt.slice(0, 24)}" and "\${pills[j].txt.slice(0, 24)}" overlap\`,
          });
        }
      }
      for (const nb of nodeBoxes) {
        if (ov(p.r, nb.sb, 4)) {
          issues.push({
            mode, frame: fi + 1, type: 'elabel-node-overlap', label: p.txt.slice(0, 32), node: nb.title,
            hint: \`frame \${fi + 1}: edge label "\${p.txt.slice(0, 28)}" overlaps node "\${nb.title}" — shorten edge label\`,
          });
        }
      }
    }

    // Active edge paths must not cut through the interior of an unrelated visible node.
    const activeEdges = [...svg.querySelectorAll('path.ex-edge:not(.is-hidden):not(.is-dim)')];
    if (ctm) {
      for (const ep of activeEdges) {
        const fromId = ep.getAttribute('data-from') || '';
        const toId = ep.getAttribute('data-to') || '';
        let len = 0;
        try { len = ep.getTotalLength(); } catch { continue; }
        if (len < 20) continue;
        const hitNodes = new Set();
        for (let k = 1; k <= 9; k++) {
          const pt = ep.getPointAtLength(len * (0.1 + 0.08 * k));
          const sx = pt.x * ctm.a + pt.y * ctm.c + ctm.e;
          const sy = pt.x * ctm.b + pt.y * ctm.d + ctm.f;
          for (const nb of nodeBoxes) {
            if (nb.id && (nb.id === fromId || nb.id === toId)) continue;
            if (sx > nb.sb.left + 8 && sx < nb.sb.right - 8 && sy > nb.sb.top + 8 && sy < nb.sb.bottom - 8) {
              hitNodes.add(nb.title);
            }
          }
        }
        for (const hn of hitNodes) {
          issues.push({
            mode, frame: fi + 1, type: 'edge-crosses-node', from: fromId, to: toId, node: hn,
            hint: \`frame \${fi + 1}: edge \${fromId}->\${toId} cuts through node "\${hn}"\`,
          });
        }
      }
    }

    if (mode === 'cinema') {
      const stg = document.querySelector('.ex-cinema-stage')?.getBoundingClientRect();
      const capEl = document.querySelector('.ex-cinema-caption');
      const cap = capEl?.getBoundingClientRect();
      if (stg && (svb.top < stg.top - 2 || svb.bottom > stg.bottom + 2 || svb.left < stg.left - 2 || svb.right > stg.right + 2)) {
        issues.push({
          mode, frame: fi + 1, type: 'cinema-clip',
          svg: [Math.round(svb.top), Math.round(svb.bottom)], stage: [Math.round(stg.top), Math.round(stg.bottom)],
          hint: \`frame \${fi + 1}: diagram is clipped inside Cinema stage\`,
        });
      }
      if (cap && ov(svb, cap, 1)) {
        issues.push({ mode, frame: fi + 1, type: 'cinema-caption-overlap', hint: \`frame \${fi + 1}: diagram overlaps Cinema caption\` });
      }
      if (capEl && capEl.scrollHeight > capEl.clientHeight + 2) {
        issues.push({
          mode, frame: fi + 1, type: 'cinema-caption-scroll', sh: capEl.scrollHeight, ch: capEl.clientHeight,
          hint: \`frame \${fi + 1}: Cinema caption overflows and requires scrolling (\${capEl.scrollHeight}px > \${capEl.clientHeight}px)\`,
        });
      }
      const rootFs = parseFloat(getComputedStyle(document.documentElement).fontSize);
      if (rootFs > 17) {
        issues.push({
          mode, frame: fi + 1, type: 'cinema-scale-leak', rootFs,
          hint: \`frame \${fi + 1}: root font-size leaked to \${rootFs}px in Cinema mode\`,
        });
      }
      // Check rendered SVG body font size and stage fill ratio in Cinema mode.
      let minPrimary = Infinity, minAny = Infinity;
      for (const t of svg.querySelectorAll('text')) {
        if (t.closest('.is-hidden') || t.closest('.ex-node-badge') || getComputedStyle(t).display === 'none') continue;
        const r = t.getBoundingClientRect();
        if (r.width < 1 || r.height < 1) continue;
        const px = parseFloat(getComputedStyle(t).fontSize || '12') * svgScale;
        if (px < minAny) minAny = px;
        if ((t.classList.contains('ex-label') || t.classList.contains('ex-row-v')) && px < minPrimary) minPrimary = px;
      }
      if (minPrimary < 8.0 || minAny < 7.2) {
        issues.push({
          mode, frame: fi + 1, type: 'cinema-min-font',
          minPrimary: Number(minPrimary.toFixed(1)), minAny: Number(minAny.toFixed(1)), scale: Number(svgScale.toFixed(2)),
          hint: \`frame \${fi + 1}: rendered Cinema font too small (primary=\${minPrimary.toFixed(1)}px, any=\${minAny.toFixed(1)}px)\`,
        });
      }
      if (stg && vb && vb.width > 0 && vb.height > 0) {
        const renW = vb.width * svgScale, renH = vb.height * svgScale;
        const wFill = renW / stg.width, hFill = renH / stg.height;
        const areaFill = (renW * renH) / (stg.width * stg.height);
        if ((wFill < 0.55 && hFill < 0.55) || areaFill < 0.22) {
          issues.push({
            mode, frame: fi + 1, type: 'cinema-stage-fill',
            wFill: Number(wFill.toFixed(2)), hFill: Number(hFill.toFixed(2)), areaFill: Number(areaFill.toFixed(2)),
            hint: \`frame \${fi + 1}: diagram uses too little Cinema stage area (\${Math.round(areaFill * 100)}%)\`,
          });
        }
      }
    }
  };

  for (let i = 0; i < total; i++) {
    sc.__scene.go(i);
    checkFrame(i, 'normal');
  }
  const btn = document.querySelector('.ex-cinema-launch');
  if (btn) {
    btn.click();
    window.dispatchEvent(new MessageEvent('message', { data: { type: 'atlas:theme', scale: 2.5 } }));
    const stepBtns = [...document.querySelectorAll('.ex-cinema-step')];
    for (let i = 0; i < total; i++) {
      if (stepBtns[i]) stepBtns[i].click();
      else sc.__scene.go(i);
      checkFrame(i, 'cinema');
    }
    document.querySelector('.ex-cinema-exit')?.click();
  }
  return { frames: total, issues };
})()`;

try {
  await connect();
  let totalFrames = 0, totalIssues = 0;
  const cards = [];
  for (const f of files) {
    await send('Page.navigate', { url: pathToFileURL(f).href });
    await waitLoaded();
    await sleep(120);
    const res = await evalJs(AUDIT_FN);
    totalFrames += res.frames;
    totalIssues += res.issues.length;
    const label = path.basename(path.dirname(f));
    cards.push({ card: label, file: f, frames: res.frames, issues: res.issues });
    if (!jsonOut) {
      console.log(`${res.issues.length === 0 ? 'PASS' : 'FAIL'} ${label} (${res.frames} frames, ${res.issues.length} issues)`);
      for (const iss of res.issues.slice(0, 8)) {
        console.log('  -', iss.hint || JSON.stringify(iss));
      }
    }
  }
  if (jsonOut) {
    console.log(JSON.stringify({ ok: totalIssues === 0, cards, totalFrames, totalIssues }));
  } else {
    console.log(`\nSUMMARY: ${files.length} cards, ${totalFrames} frames audited, ${totalIssues} issues`);
  }
  process.exitCode = totalIssues === 0 ? 0 : 1;
} finally {
  try { ws?.close(); } catch {}
  try { proc.kill(); } catch {}
  for (let i = 0; i < 15; i++) {
    try { fs.rmSync(udd, { recursive: true, force: true }); break; } catch { await sleep(80); }
  }
}
