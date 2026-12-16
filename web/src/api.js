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
      .then((r) => (r.ok && (r.headers.get('content-type') || '').includes('json') ? 'server' : 'static'))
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

const route = (name) => (...args) => mode().then((m) => (m === 'server' ? server : offlineApi)[name](...args));

export const api = {
  sites: route('sites'),
  results: route('results'),
  upload: route('upload'),
  createSite: route('createSite'),
  run: route('run'),
  job: route('job'),
  mode,
};
