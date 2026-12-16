// The site works in two modes:
//  - server: the FastAPI back-end is reachable at /api (PC version, full features)
//  - static: no back-end (GitHub Pages, Vercel, Claude artifact); demo results come from bundled JSON in /data
// VITE_STATIC=1 forces static; otherwise the mode is detected once by calling /api/health.
export const STATIC = import.meta.env.VITE_STATIC === '1';
const BASE = import.meta.env.BASE_URL || '/';

async function handle(res) {
  if (!res.ok) {
    let msg = `${res.status} ${res.statusText}`;
    try {
      const body = await res.json();
      if (body.detail) msg = typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail);
    } catch { /* not JSON */ }
    throw new Error(msg);
  }
  return res.json();
}

let modePromise = null;
function mode() {
  if (STATIC) return Promise.resolve('static');
  if (!modePromise) {
    modePromise = fetch('/api/health')
      .then(async (r) => {
        if (!r.ok || !(r.headers.get('content-type') || '').includes('json')) return 'static';
        const body = await r.json();
        return body.mode === 'serverless' ? 'serverless' : 'server';
      })
      .catch(() => 'static');
  }
  return modePromise;
}

const OFFLINE_MSG = 'Uploading and running new sites needs the full version with its Python server. This online demo shows the two tested sites.';
const offline = () => Promise.reject(new Error(OFFLINE_MSG));
const staticJson = (name) => fetch(`${BASE}data/${name}`).then(handle);

const server = {
  sites: () => fetch('/api/sites').then(handle),
  results: (kind, id) => fetch(`/api/results/${kind}/${id}`).then(handle),
  upload: (files) => {
    const fd = new FormData();
    for (const f of files) fd.append('files', f);
    return fetch('/api/upload', { method: 'POST', body: fd }).then(handle);
  },
  createSite: (body) =>
    fetch('/api/sites', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }).then(handle),
  run: (siteId) => fetch(`/api/run/${siteId}`, { method: 'POST' }).then(handle),
  job: (jobId) => fetch(`/api/jobs/${jobId}`).then(handle),
};

const offlineApi = {
  sites: () => staticJson('sites.json'),
  results: (kind, id) => (kind === 'demo' ? staticJson(`demo-${id}.json`) : offline()),
  upload: offline,
  createSite: offline,
  run: offline,
  job: offline,
};

// Serverless (Vercel): one request does check + run and returns the results; they live in this browser tab.
const sessionResults = new Map();
let sessionCount = 0;
const formWith = (files, extra) => {
  const fd = new FormData();
  for (const f of files) fd.append('files', f);
  for (const [k, v] of Object.entries(extra ?? {})) fd.append(k, v);
  return fd;
};
const serverless = {
  sites: () => staticJson('sites.json').then((s) => ({
    ...s,
    uploaded: [...sessionResults.entries()].map(([id, r]) => ({
      id, kind: 'session', name: r.site?.name ?? `Site ${id}`, has_results: true, error_pct: r.model?.error_pct ?? null,
    })),
  })),
  results: (kind, id) => {
    if (kind === 'demo') return staticJson(`demo-${id}.json`);
    if (kind === 'session' && sessionResults.has(id)) return Promise.resolve(sessionResults.get(id));
    return Promise.reject(new Error('This uploaded site was analysed in an earlier visit and is not kept online. Upload it again.'));
  },
  upload: async (files, onProgress) => {
    // shrink in the browser first (the online request limit is ~4 MB)
    const { shrinkFiles } = await import('./shrink.js');
    const rawMb = [...files].reduce((t, f) => t + f.size, 0) / 1e6;
    const shrunk = await shrinkFiles(files, onProgress);
    const sendMb = shrunk.file.size / 1e6;
    if (sendMb > 4.3) throw new Error(`Even after averaging to 15-minute readings the upload is ${sendMb.toFixed(1)} MB; the online limit is about 4 MB. Upload a shorter period (about one year).`);
    const u = await fetch('/api/inspect', { method: 'POST', body: formWith([shrunk.file]) }).then(handle);
    return { ...u, serverless: true, uploadFiles: [shrunk.file], shrink: { rawMb: +rawMb.toFixed(1), sendMb: +sendMb.toFixed(2), files: shrunk.files, averaged: shrunk.averaged } };
  },
  createSite: (body, files) =>
    fetch('/api/analyze', { method: 'POST', body: formWith(files, { site: JSON.stringify(body) }) })
      .then(handle)
      .then((res) => {
        if (!res.results) return res.check;
        const id = String(++sessionCount);
        sessionResults.set(id, { ...res.results, kind: 'session', id });
        return { ...res.check, session_id: id };
      }),
  run: offline,
  job: offline,
};

const route = (name) => (...args) =>
  mode().then((m) => (m === 'server' ? server : m === 'serverless' ? serverless : offlineApi)[name](...args));

export const api = {
  sites: route('sites'),
  results: route('results'),
  upload: route('upload'),
  createSite: route('createSite'),
  run: route('run'),
  job: route('job'),
  mode,
};
