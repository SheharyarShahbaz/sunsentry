// Shrinks uploads in the browser before they go to the online (serverless) version, whose request limit is ~4 MB.
// Every CSV (also those inside a ZIP) whose readings are closer together than 15 minutes is averaged onto
// 15-minute steps; each file keeps its own time column (so UTC columns stay UTC for the server to convert).
// The result is one new ZIP. Nothing here changes the numbers beyond averaging within each 15-minute step.
import { unzipSync, zipSync, strToU8, strFromU8 } from 'fflate';

const STEP_MIN = 15;
const TIME_PATTERNS = [/utc_measured_on/, /measured_on/, /timestamp/, /date_?time/, /utc/, /^time/, /^date/];
const RE_TIME = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})(?::(\d{2}))?/;
const pad = (n) => String(n).padStart(2, '0');

function timeColumn(header) {
  const low = header.map((h) => h.toLowerCase());
  for (const re of TIME_PATTERNS) {
    const i = low.findIndex((h) => re.test(h));
    if (i >= 0) return i;
  }
  return -1;
}

// minutes since epoch for a naive "YYYY-MM-DD HH:MM:SS" (no time zone shift)
function minutes(s) {
  const m = RE_TIME.exec(s);
  if (!m) return null;
  return Date.UTC(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +(m[6] || 0)) / 60000;
}
function format(mins) {
  const d = new Date(mins * 60000);
  return `${d.getUTCFullYear()}-${pad(d.getUTCMonth() + 1)}-${pad(d.getUTCDate())} ${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}:00`;
}

// Average one CSV text onto 15-minute steps (labelled by the start of the step). Returns null if already coarse.
export function averageCsv(text) {
  const lines = text.split(/\r?\n/);
  const header = lines[0].split(',').map((h) => h.trim().replace(/^"|"$/g, ''));
  const ti = timeColumn(header);
  if (ti < 0 || lines.length < 3) return null;
  // sample the reading interval
  const sample = [];
  for (let i = 1; i < Math.min(lines.length, 60); i++) {
    const t = minutes(lines[i].split(',', ti + 1)[ti] || '');
    if (t != null) sample.push(t);
  }
  const diffs = sample.slice(1).map((t, i) => t - sample[i]).filter((d) => d > 0).sort((a, b) => a - b);
  const step = diffs.length ? diffs[Math.floor(diffs.length / 2)] : STEP_MIN;
  if (step >= STEP_MIN) return null;

  const n = header.length;
  const buckets = new Map(); // bucket end (minutes) -> {sum: Float64Array, cnt: Uint32Array}
  for (let i = 1; i < lines.length; i++) {
    const line = lines[i];
    if (!line) continue;
    const cells = line.split(',');
    const t = minutes(cells[ti] || '');
    if (t == null) continue;
    const end = Math.floor(t / STEP_MIN) * STEP_MIN; // label by the step's start, so no reading spills into the next day
    let b = buckets.get(end);
    if (!b) { b = { sum: new Float64Array(n), cnt: new Uint32Array(n) }; buckets.set(end, b); }
    for (let c = 0; c < n; c++) {
      if (c === ti) continue;
      const v = cells[c];
      if (v === undefined || v === '') continue;
      const x = Number(v);
      if (Number.isFinite(x)) { b.sum[c] += x; b.cnt[c] += 1; }
    }
  }
  const keys = [...buckets.keys()].sort((a, b) => a - b);
  const out = [header.join(',')];
  for (const k of keys) {
    const b = buckets.get(k);
    const row = new Array(n);
    for (let c = 0; c < n; c++) {
      if (c === ti) row[c] = format(k);
      else row[c] = b.cnt[c] ? String(Math.round((b.sum[c] / b.cnt[c]) * 1000) / 1000) : '';
    }
    out.push(row.join(','));
  }
  return out.join('\n');
}

const isCsv = (name) => name.toLowerCase().endsWith('.csv') && !name.split('/').pop().startsWith('.');
const baseName = (name) => name.split('/').pop();

/** Shrink the selected files into one ZIP File. onProgress(done, total, label). */
export async function shrinkFiles(files, onProgress = () => {}) {
  // collect CSV entries: { name, getText }
  const entries = [];
  for (const f of files) {
    if (f.name.toLowerCase().endsWith('.zip')) {
      const unzipped = unzipSync(new Uint8Array(await f.arrayBuffer()), { filter: (e) => isCsv(e.name) });
      for (const [name, data] of Object.entries(unzipped)) entries.push({ name: baseName(name), getText: async () => strFromU8(data) });
    } else if (isCsv(f.name)) {
      entries.push({ name: f.name, getText: () => f.text() });
    }
  }
  if (!entries.length) throw new Error('No CSV files found in the selection.');
  const out = {};
  let averaged = 0;
  for (let i = 0; i < entries.length; i++) {
    const e = entries[i];
    const text = await e.getText();
    const small = averageCsv(text);
    if (small != null) averaged += 1;
    let name = e.name;
    while (out[name]) name = name.replace(/(\.csv)$/i, '_1$1');
    out[name] = strToU8(small ?? text);
    if (i % 10 === 0 || i === entries.length - 1) {
      onProgress(i + 1, entries.length, e.name);
      await new Promise((r) => setTimeout(r, 0)); // let the page repaint
    }
  }
  const zipped = zipSync(out, { level: 9 });
  const name = entries.length === 1 ? entries[0].name.replace(/\.csv$/i, '') + '_15min.zip' : 'upload_15min.zip';
  return { file: new File([zipped], name, { type: 'application/zip' }), files: entries.length, averaged };
}
