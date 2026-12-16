import { useEffect, useRef, useState } from 'react';
import { api, STATIC } from '../api.js';

const STEP_LABEL = { starting: 'Starting', load: 'Reading files', check: 'Quality checks', daily: 'Daily totals', train: 'Training model', alerts: 'Finding alerts', report: 'Writing report' };
const RUN_STEPS = ['load', 'check', 'daily', 'train', 'alerts', 'report'];

function Stepper({ step }) {
  const items = ['Upload', 'Site details', 'Check', 'Run'];
  return (
    <ol className="stepper">
      {items.map((label, i) => (
        <li key={label} className={i < step ? 'done' : i === step ? 'now' : ''}>
          <span>{i < step ? '✓' : i + 1}</span>{label}
        </li>
      ))}
    </ol>
  );
}

function Upload({ onUploaded }) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState(null);
  const [drag, setDrag] = useState(false);
  const [progress, setProgress] = useState(null);
  const input = useRef(null);
  const [offlineMode, setOfflineMode] = useState(STATIC);
  useEffect(() => { api.mode().then((m) => setOfflineMode(m === 'static')); }, []);

  const send = async (fileList) => {
    const files = [...fileList];
    if (!files.length) return;
    setBusy(true); setErr(null);
    setProgress(null);
    try {
      const u = await api.upload(files, (done, total) => setProgress({ done, total }));
      onUploaded(u, u.uploadFiles ?? files);
    } catch (e) { setErr(e.message); } finally { setBusy(false); }
  };

  return (
    <div className="panel">
      <div className="panel-head">
        <h2>Upload your plant's data</h2>
        <p className="muted">CSV files or a ZIP of CSVs. One long file or one file per day both work, and meter and weather files can be uploaded together. About one year of 1–15 minute data is ideal.</p>
        {offlineMode && <p className="error">This online demo has no server, so uploads are switched off here. The live upload runs on the full version on a PC.</p>}
      </div>
      <div
        className={`drop ${drag ? 'drag' : ''}`}
        onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
        onDragLeave={() => setDrag(false)}
        onDrop={(e) => { e.preventDefault(); setDrag(false); send(e.dataTransfer.files); }}
        onClick={() => input.current?.click()}
        role="button"
        tabIndex={0}
        onKeyDown={(e) => e.key === 'Enter' && input.current?.click()}
      >
        <input ref={input} type="file" multiple accept=".csv,.zip" hidden onChange={(e) => send(e.target.files)} />
        {busy ? (<><div className="spinner" /><p>{progress && progress.total > 1 && progress.done < progress.total ? `Preparing files in your browser: ${progress.done} of ${progress.total}…` : 'Uploading and reading columns…'}</p></>) : (
          <>
            <div className="drop-icon">⇪</div>
            <p><b>Drop files here</b> or click to choose</p>
            <p className="muted small">.csv or .zip: one or many files, e.g. a year of daily files</p>
          </>
        )}
      </div>
      {err && <p className="error">{err}</p>}
      <div className="need">
        <p className="side-title">What the data needs</p>
        <ul>
          <li><b>Required:</b> timestamp, AC power, plane-of-array irradiance (sunlight on the panels)</li>
          <li><b>Optional:</b> ambient temperature, module temperature, wind speed</li>
        </ul>
      </div>
    </div>
  );
}

function Details({ up, files, onChecked, onBack }) {
  const [mapping, setMapping] = useState(up.guess);
  const [form, setForm] = useState({ name: '', latitude: '', longitude: '', capacity_kw: '', tilt_deg: '', azimuth_deg: '180', timezone: '', power_unit: 'auto' });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState(null);
  const set = (k) => (e) => setForm({ ...form, [k]: e.target.value });

  const submit = async (e) => {
    e.preventDefault();
    setBusy(true); setErr(null);
    try {
      const body = {
        upload_id: up.upload_id, name: form.name, latitude: Number(form.latitude), longitude: Number(form.longitude),
        capacity_kw: Number(form.capacity_kw), tilt_deg: form.tilt_deg === '' ? null : Number(form.tilt_deg),
        azimuth_deg: form.azimuth_deg === '' ? null : Number(form.azimuth_deg), timezone: form.timezone || null,
        power_unit: form.power_unit, mapping,
      };
      onChecked(await api.createSite(body, files));
    } catch (e2) { setErr(e2.message); } finally { setBusy(false); }
  };

  return (
    <form className="panel" onSubmit={submit}>
      <div className="panel-head">
        <h2>Site details</h2>
        <p className="muted">{up.shrink ? `${up.shrink.files} file(s), ${up.shrink.rawMb} MB, averaged to 15-minute readings in your browser and sent as ${up.shrink.sendMb} MB.` : `${up.files} file(s), ${up.size_mb} MB uploaded.`} We guessed the columns; check them.</p>
      </div>
      <div className="form-grid">
        <label className="span-2">Site name<input required value={form.name} onChange={set('name')} placeholder="e.g. Arbuckle orchard plant" /></label>
        <label>Latitude<input required type="number" step="any" value={form.latitude} onChange={set('latitude')} placeholder="38.99" /></label>
        <label>Longitude<input required type="number" step="any" value={form.longitude} onChange={set('longitude')} placeholder="-122.06" /></label>
        <label>DC capacity (kW)<input required type="number" step="any" min="0" value={form.capacity_kw} onChange={set('capacity_kw')} placeholder="400" /></label>
        <label>Power unit
          <select value={form.power_unit} onChange={set('power_unit')}>
            <option value="auto">Detect automatically</option><option value="kW">kW</option><option value="W">W</option><option value="MW">MW</option>
          </select>
        </label>
        <label>Panel tilt (°)<input type="number" step="any" value={form.tilt_deg} onChange={set('tilt_deg')} placeholder="optional" /></label>
        <label>Panel azimuth (°, 180 = south)<input type="number" step="any" value={form.azimuth_deg} onChange={set('azimuth_deg')} /></label>
      </div>

      <h3 className="sub-h">Columns</h3>
      <div className="form-grid">
        {Object.entries(up.roles).map(([role, meta]) => (
          <label key={role}>
            {meta.label}{meta.required ? ' *' : ''}
            <select value={mapping[role] ?? ''} onChange={(e) => setMapping({ ...mapping, [role]: e.target.value || null })}>
              <option value="">— not in my data —</option>
              {up.columns.map((c) => <option key={c} value={c}>{c}</option>)}
            </select>
          </label>
        ))}
      </div>

      {up.preview?.length > 0 && (
        <details className="preview">
          <summary>Preview the first rows</summary>
          <div className="table-wrap">
            <table>
              <thead><tr>{Object.keys(up.preview[0]).map((k) => <th key={k}>{k}</th>)}</tr></thead>
              <tbody>{up.preview.map((r, i) => <tr key={i}>{Object.values(r).map((v, j) => <td key={j}>{v ?? ''}</td>)}</tr>)}</tbody>
            </table>
          </div>
        </details>
      )}

      {err && <p className="error">{err}</p>}
      <div className="actions">
        <button type="button" className="btn btn-ghost" onClick={onBack}>Back</button>
        <button className="btn" disabled={busy}>{busy ? (up.serverless ? 'Analysing your plant… (1–3 min)' : 'Checking…') : (up.serverless ? 'Check and analyse →' : 'Check my data →')}</button>
      </div>
    </form>
  );
}

function Check({ check, onRun, onBack }) {
  const s = check.summary;
  return (
    <div className="panel">
      <div className="panel-head">
        <h2>{check.ok ? 'Your data passed the check' : 'Something required is missing'}</h2>
        <p className="muted">{s.days} days, {s.first} → {s.last}, one reading every {s.interval_min} min.</p>
      </div>
      <ul className="checks">
        {check.checks.map((c) => (
          <li key={c.role} className={`check-${c.status}`}>
            <span className="check-icon">{c.status === 'ok' ? '✓' : c.status === 'weak' ? '!' : '✕'}</span>
            <span className="check-label">{c.label}{c.required ? ' (required)' : ''}</span>
            <span className="muted">{c.note ?? (c.column ? `${c.column} · ${c.filled_pct}% filled` : 'not provided')}</span>
          </li>
        ))}
      </ul>
      {check.notes?.length > 0 && (
        <div className="need">
          <p className="side-title">Cleaned automatically</p>
          <ul>{check.notes.map((n) => <li key={n}>{n}</li>)}</ul>
        </div>
      )}
      <p className={check.ok ? 'ok-msg' : 'error'}>{check.message}</p>
      <div className="actions">
        <button className="btn btn-ghost" onClick={onBack}>Back</button>
        {check.ok && <button className="btn" onClick={onRun}>Run SunSentry →</button>}
      </div>
    </div>
  );
}

function Run({ siteId, onDone }) {
  const [job, setJob] = useState(null);
  const [err, setErr] = useState(null);
  const started = useRef(false);

  useEffect(() => {
    if (started.current) return undefined;
    started.current = true;
    let timer;
    api.run(siteId).then(({ job_id }) => {
      const poll = async () => {
        try {
          const j = await api.job(job_id);
          setJob(j);
          if (j.status === 'running') timer = setTimeout(poll, 1000);
        } catch (e) { setErr(e.message); }
      };
      poll();
    }).catch((e) => setErr(e.message));
    return () => clearTimeout(timer);
  }, [siteId]);

  const idx = job ? RUN_STEPS.indexOf(job.step) : -1;
  const finished = job && job.status !== 'running';
  return (
    <div className="panel">
      <div className="panel-head">
        <h2>{finished ? (job.status === 'done' ? 'Analysis complete' : 'The pipeline stopped early') : 'Analysing your plant…'}</h2>
        <p className="muted">{job ? `${job.elapsed_s}s elapsed` : 'Starting'}</p>
      </div>
      <ol className="run-steps">
        {RUN_STEPS.map((s, i) => {
          const state = finished && job.status === 'done' ? 'done' : i < idx ? 'done' : i === idx ? 'now' : '';
          return <li key={s} className={state}><span>{state === 'done' ? '✓' : i + 1}</span>{STEP_LABEL[s]}</li>;
        })}
      </ol>
      {job?.message && <p className="error">{job.message}</p>}
      {err && <p className="error">{err}</p>}
      <details className="preview" open={job?.status === 'stopped'}>
        <summary>Pipeline log</summary>
        <pre className="log">{(job?.log ?? []).join('\n')}</pre>
      </details>
      {finished && (
        <div className="actions">
          <button className="btn" onClick={() => onDone(siteId)}>Open the dashboard →</button>
        </div>
      )}
    </div>
  );
}

export default function NewSite({ onDone }) {
  const [step, setStep] = useState(0);
  const [up, setUp] = useState(null);
  const [check, setCheck] = useState(null);
  const [files, setFiles] = useState(null);
  return (
    <div className="site-view">
      <div className="site-head">
        <div>
          <p className="eyebrow">New site</p>
          <h1>Connect a new plant</h1>
          <p className="muted">Upload, describe the site, check the data, then run the full pipeline.</p>
        </div>
      </div>
      <Stepper step={step} />
      {step === 0 && <Upload onUploaded={(u, f) => { setUp(u); setFiles(f); setStep(1); }} />}
      {step === 1 && up && <Details up={up} files={files} onBack={() => setStep(0)} onChecked={(c) => { if (c.session_id) { onDone(c.session_id, 'session'); return; } setCheck(c); setStep(2); }} />}
      {step === 2 && check && <Check check={check} onBack={() => setStep(1)} onRun={() => setStep(3)} />}
      {step === 3 && check && <Run siteId={check.site_id} onDone={onDone} />}
    </div>
  );
}
