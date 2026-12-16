import { useEffect, useMemo, useState } from 'react';
import {
  Area, Bar, BarChart, Brush, CartesianGrid, ComposedChart, Legend, Line, ResponsiveContainer, Scatter, Tooltip, XAxis, YAxis, Cell,
} from 'recharts';
import { Logo } from '../App.jsx';
import { api } from '../api.js';
import NewSite from './NewSite.jsx';

const SEASONS = { DJF: 'Winter', MAM: 'Spring', JJA: 'Summer', SON: 'Autumn' };
const SEV_LABEL = { critical: 'Critical', warning: 'Warning', data_quality: 'Data quality' };
const TYPE_LABEL = { outage: 'Outage', underperformance: 'Underperformance', data_quality: 'Data problem' };
const REASON_LABEL = {
  outage: 'Outage (near-zero output)',
  low_power_coverage: 'Too few power readings',
  low_poa_coverage: 'Too few sunlight readings',
  no_file: 'No data file for the day',
  frozen_sensor: 'Frozen sensor',
  missing_required_columns: 'Missing required columns',
};
const MODEL_LABEL = { random_forest: 'Random forest', physics_coldstart: 'Physics model (no history yet)', physics: 'Physics model', linear: 'Linear regression' };

function parseRoute(route) {
  const parts = route.replace(/^#\/app\/?/, '').split('/').filter(Boolean);
  if (parts[0] === 'new') return { view: 'new' };
  if (parts[0] === 'demo' || parts[0] === 'uploaded' || parts[0] === 'session') return { view: 'site', kind: parts[0], id: parts[1] };
  return { view: 'site', kind: 'demo', id: '1283' };
}

function Sidebar({ sites, current }) {
  return (
    <aside className="sidebar">
      <Logo />
      <div className="side-group">
        <p className="side-title">Demo sites</p>
        {(sites?.demos ?? []).map((s) => (
          <a key={s.id} href={`#/app/demo/${s.id}`} className={`side-item ${current.kind === 'demo' && current.id === s.id ? 'active' : ''}`}>
            <span className="side-name">Site {s.id}</span>
            <span className="side-meta">{s.title}</span>
          </a>
        ))}
      </div>
      <div className="side-group">
        <p className="side-title">Your sites</p>
        {(sites?.uploaded ?? []).length === 0 && <p className="side-empty">No uploads yet.</p>}
        {(sites?.uploaded ?? []).map((s) => (
          <a key={s.id} href={`#/app/${s.kind}/${s.id}`} className={`side-item ${current.kind === s.kind && current.id === s.id ? 'active' : ''}`}>
            <span className="side-name">{s.name}</span>
            <span className="side-meta">{s.has_results ? `${s.error_pct ?? '–'}% error` : 'not run yet'}</span>
          </a>
        ))}
      </div>
      <a href="#/app/new" className={`btn btn-block ${current.view === 'new' ? 'btn-ghost' : ''}`}>+ Add a site</a>
      <a href="#/" className="side-back">← Back to website</a>
    </aside>
  );
}

function Kpi({ label, value, sub, tone }) {
  return (
    <div className={`kpi ${tone ?? ''}`}>
      <div className="kpi-label">{label}</div>
      <div className="kpi-value">{value ?? '–'}</div>
      {sub && <div className="kpi-sub">{sub}</div>}
    </div>
  );
}

function EnergyChart({ series }) {
  const data = useMemo(
    () =>
      series.map((d) => ({
        ...d,
        alert: d.severity === 'critical' || d.severity === 'warning' ? d.actual ?? 0 : null,
      })),
    [series],
  );
  if (!data.length) return <p className="muted">No daily data yet.</p>;
  return (
    <ResponsiveContainer width="100%" height={340}>
      <ComposedChart data={data} margin={{ top: 10, right: 10, left: 0, bottom: 0 }}>
        <defs>
          <linearGradient id="gExp" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="#2dd4bf" stopOpacity={0.35} />
            <stop offset="100%" stopColor="#2dd4bf" stopOpacity={0} />
          </linearGradient>
        </defs>
        <CartesianGrid stroke="rgba(255,255,255,0.06)" vertical={false} />
        <XAxis dataKey="date" tick={{ fill: '#8b95a7', fontSize: 11 }} minTickGap={40} tickLine={false} axisLine={false} />
        <YAxis tick={{ fill: '#8b95a7', fontSize: 11 }} tickLine={false} axisLine={false} width={56}
          tickFormatter={(v) => (v >= 1000 ? `${(v / 1000).toFixed(1)}k` : v)} label={{ value: 'kWh / day', angle: -90, position: 'insideLeft', fill: '#8b95a7', fontSize: 11 }} />
        <Tooltip
          contentStyle={{ background: '#0f1626', border: '1px solid rgba(255,255,255,0.1)', borderRadius: 10 }}
          labelStyle={{ color: '#e6ebf5' }}
          formatter={(v, name) => [v == null ? '–' : `${Number(v).toLocaleString()} kWh`, name]}
        />
        <Legend wrapperStyle={{ fontSize: 12, color: '#8b95a7' }} />
        <Area type="monotone" dataKey="expected" name="Expected" stroke="#2dd4bf" fill="url(#gExp)" strokeWidth={1.5} dot={false} connectNulls={false} />
        <Line type="monotone" dataKey="actual" name="Actual" stroke="#f5a524" strokeWidth={1.5} dot={false} connectNulls={false} />
        <Scatter dataKey="alert" name="Alert day" fill="#f43f5e" shape="circle" />
        <Brush dataKey="date" height={24} stroke="#3b4660" fill="#0b1120" travellerWidth={8} />
      </ComposedChart>
    </ResponsiveContainer>
  );
}

function SeasonChart({ seasonal }) {
  const data = Object.entries(seasonal ?? {})
    .filter(([, v]) => v != null)
    .map(([k, v]) => ({ season: SEASONS[k] ?? k, error: v }));
  if (!data.length) return null;
  return (
    <ResponsiveContainer width="100%" height={200}>
      <BarChart data={data} margin={{ top: 10, right: 10, left: -10, bottom: 0 }}>
        <CartesianGrid stroke="rgba(255,255,255,0.06)" vertical={false} />
        <XAxis dataKey="season" tick={{ fill: '#8b95a7', fontSize: 12 }} tickLine={false} axisLine={false} />
        <YAxis tick={{ fill: '#8b95a7', fontSize: 11 }} tickLine={false} axisLine={false} unit="%" />
        <Tooltip cursor={{ fill: 'rgba(255,255,255,0.04)' }} contentStyle={{ background: '#0f1626', border: '1px solid rgba(255,255,255,0.1)', borderRadius: 10 }} formatter={(v) => [`${v}%`, 'Error']} />
        <Bar dataKey="error" radius={[6, 6, 0, 0]}>
          {data.map((d) => <Cell key={d.season} fill={d.error > 15 ? '#f5a524' : '#2dd4bf'} />)}
        </Bar>
      </BarChart>
    </ResponsiveContainer>
  );
}

function Quality({ q }) {
  if (!q) return null;
  const total = q.days || 1;
  const segs = [
    { k: 'usable', label: 'Usable', n: q.usable, c: 'var(--teal)' },
    { k: 'outage', label: 'Outage', n: q.outage, c: 'var(--rose)' },
    { k: 'excluded', label: 'Set aside', n: q.excluded, c: 'var(--muted-2)' },
  ];
  return (
    <div>
      <div className="qbar">
        {segs.map((s) => <div key={s.k} style={{ width: `${(s.n / total) * 100}%`, background: s.c }} title={`${s.label}: ${s.n}`} />)}
      </div>
      <div className="qlegend">
        {segs.map((s) => (
          <span key={s.k}><i style={{ background: s.c }} />{s.label} <b>{s.n}</b></span>
        ))}
      </div>
      <ul className="reasons">
        {(q.exclude_reasons ?? []).map((r) => (
          <li key={r.reason}><span>{REASON_LABEL[r.reason] ?? r.reason}</span><b>{r.days} days</b></li>
        ))}
      </ul>
    </div>
  );
}

function AlertsTable({ alerts }) {
  const [filter, setFilter] = useState('all');
  if (!alerts) return null;
  const rows = alerts.days.filter((d) => filter === 'all' || d.type === filter);
  return (
    <div>
      <div className="chips">
        {['all', 'outage', 'underperformance', 'data_quality'].map((t) => (
          <button key={t} className={`chip ${filter === t ? 'on' : ''}`} onClick={() => setFilter(t)}>
            {t === 'all' ? 'All' : TYPE_LABEL[t]} {t === 'all' ? alerts.days.length : alerts.by_type[t] ?? 0}
          </button>
        ))}
      </div>
      <div className="table-wrap">
        <table>
          <thead>
            <tr><th>Date</th><th>Severity</th><th>Type</th><th className="num">Actual kWh</th><th className="num">Expected kWh</th><th className="num">Ratio</th><th className="num">Lost kWh</th></tr>
          </thead>
          <tbody>
            {rows.slice(0, 200).map((d) => (
              <tr key={d.date}>
                <td>{d.date}</td>
                <td><span className={`sev sev-${d.severity}`}>{SEV_LABEL[d.severity] ?? d.severity}</span></td>
                <td>{TYPE_LABEL[d.type] ?? d.type ?? '–'}</td>
                <td className="num">{d.actual_kwh?.toLocaleString() ?? '–'}</td>
                <td className="num">{d.expected_kwh?.toLocaleString() ?? '–'}</td>
                <td className="num">{d.ratio ?? '–'}</td>
                <td className="num">{d.lost_kwh != null ? d.lost_kwh.toLocaleString() : '–'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

const MODEL_NAMES = {
  random_forest: 'Random forest', linear_regression: 'Linear regression', hist_gradient_boosting: 'Gradient boosting',
  physics_fitted: 'Physics (fitted)', physics_coldstart: 'Physics (no history)', baseline_7day: '7-day average (baseline)',
};
const FEATURE_NAMES = {
  poa_irradiation_kwh_m2: 'Sunlight on panels (POA)', module_daylight_mean_c: 'Module temperature', ambient_daylight_mean_c: 'Air temperature',
  wind_daylight_mean_m_s: 'Wind speed', doy_sin: 'Day of year (sin)', doy_cos: 'Day of year (cos)', clearsky_poa_kwh_m2: 'Clear-sky sunlight',
  clear_sky_index: 'Clear-sky index (cloudiness)', max_solar_elevation_deg: 'Max sun height', day_length_h: 'Day length',
  poa_temp_corrected_kwh_m2: 'Temperature-corrected sunlight', pr_lag1: 'Yesterday\'s performance', pr_roll7: 'Last 7 days\' performance',
  month_sin: 'Month (sin)', month_cos: 'Month (cos)',
};
const SET_NAMES = { basic: 'Basic (original)', extended: 'Extended (new)', extended_no_lag: 'Extended, no recent-performance' };
const CURRENCIES = { PKR: { rate: 45, symbol: 'Rs ' }, USD: { rate: 0.12, symbol: '$' } };
const tooltipStyle = { background: '#0f1626', border: '1px solid rgba(255,255,255,0.1)', borderRadius: 10 };

function useTariff() {
  const [cur, setCur] = useState(() => localStorage.getItem('ss-cur') || 'PKR');
  const [rate, setRate] = useState(() => Number(localStorage.getItem(`ss-rate-${localStorage.getItem('ss-cur') || 'PKR'}`)) || CURRENCIES[localStorage.getItem('ss-cur') || 'PKR'].rate);
  const changeCur = (c) => { setCur(c); localStorage.setItem('ss-cur', c); setRate(Number(localStorage.getItem(`ss-rate-${c}`)) || CURRENCIES[c].rate); };
  const changeRate = (r) => { setRate(r); localStorage.setItem(`ss-rate-${cur}`, String(r)); };
  const money = (kwh) => {
    const v = (kwh ?? 0) * (Number(rate) || 0);
    return CURRENCIES[cur].symbol + v.toLocaleString('en-US', { maximumFractionDigits: v < 100 ? 2 : 0 });
  };
  return { cur, rate, changeCur, changeRate, money };
}

function TariffInput({ t }) {
  return (
    <div className="tariff">
      <span className="muted">Tariff</span>
      <select value={t.cur} onChange={(e) => t.changeCur(e.target.value)}>
        {Object.keys(CURRENCIES).map((c) => <option key={c}>{c}</option>)}
      </select>
      <input type="number" step="any" min="0" value={t.rate} onChange={(e) => t.changeRate(e.target.value)} />
      <span className="muted">per kWh</span>
    </div>
  );
}

function LostEnergy({ lost, t, compact = false }) {
  if (!lost) return null;
  if (compact) {
    return (
      <div className="lost-banner">
        <div>
          <p className="eyebrow">Money lost on alert days</p>
          <div className="lost-big">{t.money(lost.total_kwh)}</div>
          <p className="muted">{lost.total_kwh?.toLocaleString()} kWh over {lost.days} days, {lost.share_of_expected_pct}% of expected energy. Outages {t.money(lost.by_type.outage)}, underperformance {t.money(lost.by_type.underperformance)}.</p>
        </div>
        <TariffInput t={t} />
      </div>
    );
  }
  return (
    <>
      <div className="panel">
        <div className="panel-head row-head">
          <div><h2>Money lost on alert days</h2><p className="muted">Lost energy = expected minus actual, on outage and underperformance days. Data-problem days are not counted.</p></div>
          <TariffInput t={t} />
        </div>
        <div className="kpis-row three">
          <Kpi label="Total lost" value={t.money(lost.total_kwh)} sub={`${lost.total_kwh?.toLocaleString()} kWh · ${lost.share_of_expected_pct}% of expected`} tone="rose" />
          <Kpi label="From outages" value={t.money(lost.by_type.outage)} sub={`${(lost.by_type.outage ?? 0).toLocaleString()} kWh`} tone="sun" />
          <Kpi label="From underperformance" value={t.money(lost.by_type.underperformance)} sub={`${(lost.by_type.underperformance ?? 0).toLocaleString()} kWh`} tone="teal" />
        </div>
      </div>
      <div className="grid-2 dash-grid">
        <div className="panel">
          <div className="panel-head"><h2>Lost energy by month</h2><p className="muted">Where the losses happened.</p></div>
          <ResponsiveContainer width="100%" height={260}>
            <BarChart data={lost.by_month} margin={{ top: 10, right: 10, left: 0, bottom: 0 }}>
              <CartesianGrid stroke="rgba(255,255,255,0.06)" vertical={false} />
              <XAxis dataKey="month" tick={{ fill: '#8b95a7', fontSize: 11 }} tickLine={false} axisLine={false} minTickGap={10} />
              <YAxis tick={{ fill: '#8b95a7', fontSize: 11 }} tickLine={false} axisLine={false} width={50} tickFormatter={(v) => (v >= 1000 ? `${v / 1000}k` : v)} />
              <Tooltip cursor={{ fill: 'rgba(255,255,255,0.04)' }} contentStyle={tooltipStyle} formatter={(v, n) => [`${Number(v).toLocaleString()} kWh (${t.money(v)})`, n]} />
              <Legend wrapperStyle={{ fontSize: 12 }} />
              <Bar dataKey="outage" name="Outage" stackId="a" fill="#f43f5e" />
              <Bar dataKey="underperformance" name="Underperformance" stackId="a" fill="#f5a524" radius={[4, 4, 0, 0]} />
            </BarChart>
          </ResponsiveContainer>
        </div>
        <div className="panel">
          <div className="panel-head"><h2>Costliest days</h2><p className="muted">The five days that lost the most.</p></div>
          <ul className="reasons">
            {lost.top_days.map((d) => (
              <li key={d.date}><span>{d.date} · {TYPE_LABEL[d.type]} (output {Math.round((d.ratio ?? 0) * 100)}% of expected)</span><b>{t.money(d.lost_kwh)}</b></li>
            ))}
          </ul>
        </div>
      </div>
    </>
  );
}

function ModelTab({ res }) {
  const mc = res.model_comparison ?? [];
  const fs = res.feature_sets ?? [];
  const fi = (res.feature_importance ?? []).slice(0, 10);
  const chosen = res.model?.name;
  if (!mc.length && !fs.length && !fi.length) return <div className="panel"><p className="muted">No model comparison for this site yet.</p></div>;
  const basic = fs.find((f) => f.feature_set === 'basic');
  const ext = fs.find((f) => f.feature_set === 'extended');
  return (
    <>
      {basic && ext && (
        <div className="panel highlight">
          <div className="panel-head"><h2>Do the new features help?</h2><p className="muted">Same data, same test days, same random forest. Only the inputs change.</p></div>
          <div className="kpis-row three">
            <Kpi label="Daily error (random forest)" value={`${basic.rf_error_pct}% → ${ext.rf_error_pct}%`} sub={`${basic.n_features} → ${ext.n_features} features`} tone="sun" />
            <Kpi label="Winter error" value={`${basic.rf_winter_error_pct}% → ${ext.rf_winter_error_pct}%`} sub="the hardest season" tone="teal" />
            <Kpi label="20% fault detected" value={`${basic.sim_20pct_detected_pct}% → ${ext.sim_20pct_detected_pct}%`} sub="simulated 20% output drop" tone="rose" />
          </div>
        </div>
      )}
      {fs.length > 0 && (
        <div className="panel">
          <div className="panel-head"><h2>Feature sets compared</h2><p className="muted">"No recent-performance" removes yesterday's and last week's performance, to show how much they add.</p></div>
          <div className="table-wrap">
            <table>
              <thead><tr><th>Feature set</th><th className="num">Features</th><th className="num">RF error</th><th className="num">RF winter error</th><th className="num">RF R²</th><th>Best model</th><th className="num">Best error</th><th className="num">Outages caught</th><th className="num">20% fault detected</th></tr></thead>
              <tbody>
                {fs.map((f) => (
                  <tr key={f.feature_set} className={f.feature_set === res.model?.feature_set ? 'row-on' : ''}>
                    <td>{SET_NAMES[f.feature_set] ?? f.feature_set}</td><td className="num">{f.n_features}</td><td className="num">{f.rf_error_pct}%</td>
                    <td className="num">{f.rf_winter_error_pct}%</td><td className="num">{f.rf_r2}</td><td>{MODEL_NAMES[f.best_model] ?? f.best_model}</td>
                    <td className="num">{f.best_error_pct}%</td><td className="num">{f.outages}</td><td className="num">{f.sim_20pct_detected_pct}%</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
      <div className="grid-2 dash-grid">
        {mc.length > 0 && (
          <div className="panel">
            <div className="panel-head"><h2>Models compared</h2><p className="muted">Daily energy error on the test days. Lower is better; the chosen model is highlighted.</p></div>
            <ResponsiveContainer width="100%" height={Math.max(220, mc.length * 44)}>
              <BarChart data={mc.map((m) => ({ ...m, label: MODEL_NAMES[m.model] ?? m.model }))} layout="vertical" margin={{ top: 0, right: 40, left: 10, bottom: 0 }}>
                <CartesianGrid stroke="rgba(255,255,255,0.06)" horizontal={false} />
                <XAxis type="number" tick={{ fill: '#8b95a7', fontSize: 11 }} tickLine={false} axisLine={false} unit="%" />
                <YAxis type="category" dataKey="label" tick={{ fill: '#cfd6e4', fontSize: 12 }} tickLine={false} axisLine={false} width={150} />
                <Tooltip cursor={{ fill: 'rgba(255,255,255,0.04)' }} contentStyle={tooltipStyle} formatter={(v) => [`${v}%`, 'Error']} />
                <Bar dataKey="error_pct" radius={[0, 6, 6, 0]} label={{ position: 'right', fill: '#cfd6e4', fontSize: 12, formatter: (v) => `${v}%` }}>
                  {mc.map((m) => <Cell key={m.model} fill={m.model === chosen ? '#f5a524' : '#3b4660'} />)}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
        )}
        {fi.length > 0 && (
          <div className="panel">
            <div className="panel-head"><h2>What drives the prediction</h2><p className="muted">Random forest feature importance (top 10, % of total).</p></div>
            <div className="faults">
              {fi.map((f) => (
                <div key={f.feature} className="fault wide">
                  <span title={f.feature}>{FEATURE_NAMES[f.feature] ?? f.feature}</span>
                  <div className="fault-bar"><div style={{ width: `${Math.max(f.importance / fi[0].importance * 100, 2)}%` }} /></div>
                  <b>{f.importance}%</b>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>
    </>
  );
}

function SiteView({ kind, id }) {
  const [tab, setTab] = useState('overview');
  const tariff = useTariff();
  useEffect(() => { setTab('overview'); }, [kind, id]);
  const [res, setRes] = useState(null);
  const [err, setErr] = useState(null);
  useEffect(() => {
    setRes(null); setErr(null);
    api.results(kind, id).then(setRes).catch((e) => setErr(e.message));
  }, [kind, id]);

  if (err) return <div className="panel"><h2>Could not load this site</h2><p className="muted">{err}</p></div>;
  if (!res) return <div className="loading"><div className="spinner" />Loading results…</div>;

  const s = res.site ?? {};
  const m = res.model ?? {};
  const e = res.evaluation ?? {};
  const q = res.quality ?? {};
  return (
    <div className="site-view">
      <div className="site-head">
        <div>
          <p className="eyebrow">{kind === 'demo' ? `Demo site ${id}` : `Your site ${id}`}</p>
          <h1>{s.title ?? s.name}</h1>
          <p className="muted">
            {s.name && s.title ? `${s.name} · ` : ''}{s.capacity_kw} kW · {s.latitude?.toFixed?.(3)}, {s.longitude?.toFixed?.(3)}
            {q.first_day ? ` · ${q.first_day} → ${q.last_day}` : ''}
          </p>
        </div>
        {m.name && <span className="tag tag-teal">{MODEL_LABEL[m.name] ?? m.name}</span>}
      </div>

      <div className="tabs" role="tablist">
        {[['overview', 'Overview'], ['lost', 'Lost energy & money'], ['model', 'Model comparison']].map(([k, label]) => (
          <button key={k} role="tab" aria-selected={tab === k} className={tab === k ? 'on' : ''} onClick={() => setTab(k)}>{label}</button>
        ))}
      </div>

      {tab === 'lost' && <LostEnergy lost={res.lost} t={tariff} />}
      {tab === 'model' && <ModelTab res={res} />}
      {tab === 'overview' && (<>
      <LostEnergy lost={res.lost} t={tariff} compact />
      <div className="kpis-row">
        <Kpi label="Daily energy error" value={m.error_pct != null ? `${m.error_pct}%` : null} sub={m.test_days ? `on ${m.test_days} test days` : null} tone="sun" />
        <Kpi label="Model fit (R²)" value={m.r2} sub={m.improvement_vs_baseline_pct != null ? `${m.improvement_vs_baseline_pct}% better than baseline` : null} />
        <Kpi label="Outages caught" value={e.outage_days ? `${e.outages_caught}/${e.outage_days}` : e.outage_days === 0 ? 'none found' : null} sub={e.outage_recall_pct != null ? `${e.outage_recall_pct}% recall` : null} tone="rose" />
        <Kpi label="False alarm days" value={e.false_alarm_pct != null ? `${e.false_alarm_pct}%` : null} sub="normal days flagged" />
        <Kpi label="Usable days" value={q.days ? `${q.usable}/${q.days}` : null} sub={q.total_energy_mwh != null ? `${q.total_energy_mwh.toLocaleString()} MWh produced` : null} tone="teal" />
      </div>

      <div className="panel">
        <div className="panel-head">
          <h2>Expected vs actual energy</h2>
          <p className="muted">Each point is one day. Red dots are alert days. Drag the bar below to zoom.</p>
        </div>
        <EnergyChart series={res.series ?? []} />
      </div>

      <div className="grid-2 dash-grid">
        <div className="panel">
          <div className="panel-head"><h2>Data quality</h2><p className="muted">Every day is checked before the model sees it.</p></div>
          <Quality q={res.quality} />
        </div>
        <div className="panel">
          <div className="panel-head"><h2>Error by season</h2><p className="muted">Winter is hardest: snow and low sun.</p></div>
          <SeasonChart seasonal={m.seasonal_error_pct} />
          {e.simulated_faults?.length > 0 && (
            <>
              <h3 className="sub-h">Simulated fault detection</h3>
              <div className="faults">
                {e.simulated_faults.map((f) => (
                  <div key={f.drop_pct} className="fault">
                    <span>{f.drop_pct}% drop</span>
                    <div className="fault-bar"><div style={{ width: `${f.detection_pct}%` }} /></div>
                    <b>{f.detection_pct}%</b>
                  </div>
                ))}
              </div>
            </>
          )}
        </div>
      </div>

      {res.cleaning?.length > 0 && (
        <div className="panel notes">
          <div className="panel-head"><h2>Cleaned automatically</h2><p className="muted">What SunSentry fixed in the uploaded files before analysing them.</p></div>
          {res.cleaning.map((n) => <p key={n}>✓ {n}</p>)}
        </div>
      )}

      {res.notes && (
        <div className="panel notes">
          <div className="panel-head"><h2>Engineer's notes</h2></div>
          {res.notes.split('\n').filter((l) => l.trim() && !l.startsWith('#')).map((l, i) => <p key={i}>{l}</p>)}
        </div>
      )}

      <div className="panel">
        <div className="panel-head">
          <h2>Alert days</h2>
          <p className="muted">Newest first. Outages are near-zero days; underperformance is a day well below expected.</p>
        </div>
        <AlertsTable alerts={res.alerts} />
      </div>

      {m.features?.length > 0 && (
        <div className="panel">
          <div className="panel-head"><h2>What the model uses</h2><p className="muted">Feature set: {m.feature_set}. Trained on {m.training_rows} days ({m.training_start} → {m.training_end}).</p></div>
          <div className="chips">{m.features.map((f) => <span key={f} className="chip static">{f}</span>)}</div>
        </div>
      )}
      </>)}
    </div>
  );
}

export default function Dashboard({ route }) {
  const current = parseRoute(route);
  const [sites, setSites] = useState(null);
  const refresh = () => api.sites().then(setSites).catch(() => {});
  useEffect(() => { refresh(); }, [route]);

  return (
    <div className="app">
      <Sidebar sites={sites} current={current} />
      <main className="app-main">
        {current.view === 'new' ? (
          <NewSite onDone={(id, kind = 'uploaded') => { refresh(); window.location.hash = `#/app/${kind}/${id}`; }} />
        ) : (
          <SiteView kind={current.kind} id={current.id} />
        )}
      </main>
    </div>
  );
}
