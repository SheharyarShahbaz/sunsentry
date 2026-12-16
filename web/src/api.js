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

export const api = {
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
