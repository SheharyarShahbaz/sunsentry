import { useEffect, useState } from 'react';
import { motion } from 'motion/react';
import Aurora from '../components/Aurora.jsx';
import BlurText from '../components/BlurText.jsx';
import CountUp from '../components/CountUp.jsx';
import { Logo } from '../App.jsx';
import { api } from '../api.js';

const scrollTo = (id) => document.getElementById(id)?.scrollIntoView({ behavior: 'smooth', block: 'start' });

const fadeUp = {
  initial: { opacity: 0, y: 24 },
  whileInView: { opacity: 1, y: 0 },
  viewport: { once: true, margin: '-60px' },
  transition: { duration: 0.6, ease: 'easeOut' },
};

const FALLBACK = {
  1283: { model: { error_pct: 8.78, r2: 0.889, seasonal_error_pct: { DJF: 22.8, JJA: 2.7 } }, evaluation: { outages_caught: 61, outage_days: 62, false_alarm_pct: 10.7 }, quality: { days: 730, usable: 592 } },
  1433: { model: { error_pct: 13.07 }, evaluation: {}, quality: { days: 365 } },
};

function Nav() {
  return (
    <header className="nav">
      <div className="container nav-inner">
        <Logo />
        <nav className="nav-links">
          <button onClick={() => scrollTo('problem')}>Problem</button>
          <button onClick={() => scrollTo('how')}>How it works</button>
          <button onClick={() => scrollTo('proof')}>Results</button>
          <button onClick={() => scrollTo('who')}>Who it's for</button>
        </nav>
        <a className="btn btn-small" href="#/app">Open dashboard</a>
      </div>
    </header>
  );
}

function Hero({ r1283 }) {
  const ev = r1283?.evaluation ?? {};
  return (
    <section className="hero">
      <div className="hero-bg">
        <Aurora colorStops={['#f59e0b', '#14b8a6', '#4f46e5']} amplitude={1.1} blend={0.55} speed={0.8} />
      </div>
      <div className="container hero-inner">
        <motion.div className="badge" initial={{ opacity: 0, y: -10 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.5 }}>
          <span className="dot" /> Tested on real NREL rooftop plants
        </motion.div>
        <BlurText
          as="h1"
          className="hero-title"
          text="Know the day your solar plant stops earning."
          highlight={['earning']}
        />
        <motion.p className="hero-sub" initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ delay: 0.7, duration: 0.6 }}>
          SunSentry cleans your plant's data, learns what it should produce every day from sunlight and
          weather, and alerts you when it falls short. From a tripped inverter to half an array quietly offline.
        </motion.p>
        <motion.div className="hero-cta" initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.9, duration: 0.5 }}>
          <a className="btn" href="#/app">Try the live demo →</a>
          <a className="btn btn-ghost" href="#/app/new">Upload your data</a>
        </motion.div>

        <motion.div className="stats" initial={{ opacity: 0, y: 20 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 1.1, duration: 0.6 }}>
          <div className="stat">
            <div className="stat-num"><CountUp to={r1283?.model?.error_pct ?? 8.78} from={30} decimals={2} suffix="%" /></div>
            <div className="stat-label">daily energy error<br /><span>vs 29.9% for a simple estimate</span></div>
          </div>
          <div className="stat">
            <div className="stat-num">
              <CountUp to={ev.outages_caught ?? 61} />/<span>{ev.outage_days ?? 62}</span>
            </div>
            <div className="stat-label">outage days caught<br /><span>site 1283, 2013–2014</span></div>
          </div>
          <div className="stat">
            <div className="stat-num"><CountUp to={90} suffix="%" /></div>
            <div className="stat-label">of days flagged in a hidden<br /><span>half-array fault, site 1433</span></div>
          </div>
          <div className="stat">
            <div className="stat-num">&lt;<CountUp to={1} />&nbsp;min</div>
            <div className="stat-label">to analyse a new site<br /><span>upload, check, model, alerts</span></div>
          </div>
        </motion.div>
      </div>
    </section>
  );
}

const PROBLEMS = [
  {
    icon: '⚡',
    title: 'Faults hide in plain sight',
    text: 'A plant with half its panels offline still produces power. Without a daily "expected" number, nobody notices for weeks.',
  },
  {
    icon: '🧩',
    title: 'Plant data is messy',
    text: 'Missing days, frozen sensors, watts mixed with kilowatts, wrong time zones. Analyses built on raw data give wrong answers.',
  },
  {
    icon: '🕑',
    title: 'Manual checks do not scale',
    text: 'Engineers eyeball spreadsheets one site at a time. Every lost sunny day is revenue that never comes back.',
  },
];

const STEPS = [
  { n: '01', title: 'Connect your data', text: 'Upload CSV or ZIP exports from your meter and weather station. Map the columns once.' },
  { n: '02', title: 'Automatic quality checks', text: 'Missing files, coverage, frozen sensors, unit errors, outages and time zone are checked day by day. Bad days are set aside, not guessed.' },
  { n: '03', title: 'Learn expected energy', text: 'A physics model of the panels plus a random forest trained on sunlight, temperature, sun position and recent performance.' },
  { n: '04', title: 'Alert on lost energy', text: 'Each day: actual vs expected. Outages, underperformance and data problems are flagged, with sustained-drop warnings.' },
];

function Problem() {
  return (
    <section id="problem" className="section">
      <div className="container">
        <motion.p className="eyebrow" {...fadeUp}>The problem</motion.p>
        <motion.h2 className="section-title" {...fadeUp}>Solar plants lose money quietly.</motion.h2>
        <div className="grid-3">
          {PROBLEMS.map((p, i) => (
            <motion.div key={p.title} className="card glow" {...fadeUp} transition={{ ...fadeUp.transition, delay: i * 0.1 }}>
              <div className="card-icon" aria-hidden="true">{p.icon}</div>
              <h3>{p.title}</h3>
              <p>{p.text}</p>
            </motion.div>
          ))}
        </div>
      </div>
    </section>
  );
}

function How() {
  return (
    <section id="how" className="section section-alt">
      <div className="container">
        <motion.p className="eyebrow" {...fadeUp}>How it works</motion.p>
        <motion.h2 className="section-title" {...fadeUp}>From raw exports to clear alerts in four steps.</motion.h2>
        <div className="steps">
          {STEPS.map((s, i) => (
            <motion.div key={s.n} className="step" {...fadeUp} transition={{ ...fadeUp.transition, delay: i * 0.1 }}>
              <div className="step-n">{s.n}</div>
              <h3>{s.title}</h3>
              <p>{s.text}</p>
            </motion.div>
          ))}
        </div>
      </div>
    </section>
  );
}

function Proof({ r1283, r1433 }) {
  const m1 = r1283?.model ?? {};
  const e1 = r1283?.evaluation ?? {};
  const q1 = r1283?.quality ?? {};
  const m2 = r1433?.model ?? {};
  return (
    <section id="proof" className="section">
      <div className="container">
        <motion.p className="eyebrow" {...fadeUp}>Proof, not promises</motion.p>
        <motion.h2 className="section-title" {...fadeUp}>Tested on two real commercial rooftops.</motion.h2>
        <div className="grid-2">
          <motion.div className="card case" {...fadeUp}>
            <div className="case-head">
              <span className="tag tag-sun">Site 1283</span>
              <span className="muted">408 kW · Golden, Colorado · 2013–2014</span>
            </div>
            <h3>Two years of 15-second data, {q1.days ?? 730} days checked.</h3>
            <ul className="kpis">
              <li><b>{m1.error_pct ?? 8.78}%</b><span>daily energy error</span></li>
              <li><b>{e1.outages_caught ?? 61}/{e1.outage_days ?? 62}</b><span>outages caught</span></li>
              <li><b>{e1.false_alarm_pct ?? 10.7}%</b><span>false alarm days</span></li>
              <li><b>{m1.r2 ?? 0.889}</b><span>R² of the model</span></li>
            </ul>
            <a className="link" href="#/app/demo/1283">Open this site in the dashboard →</a>
          </motion.div>
          <motion.div className="card case" {...fadeUp} transition={{ ...fadeUp.transition, delay: 0.1 }}>
            <div className="case-head">
              <span className="tag tag-teal">Site 1433</span>
              <span className="muted">449 kW · Golden, Colorado · 2015</span>
            </div>
            <h3>A site the model had never seen, with no history to learn from.</h3>
            <ul className="kpis">
              <li><b>{m2.error_pct ?? 13.07}%</b><span>error, physics fallback</span></li>
              <li><b>28/31</b><span>days flagged in July fault</span></li>
              <li><b>0.59×</b><span>output while half the array was down</span></li>
              <li><b>10.6%</b><span>false alarms in normal months</span></li>
            </ul>
            <a className="link" href="#/app/demo/1433">Open this site in the dashboard →</a>
          </motion.div>
        </div>
      </div>
    </section>
  );
}

const WHO = [
  { title: 'Commercial & industrial plant owners', text: 'Factories, warehouses, campuses and malls with 100 kW – 5 MW on the roof. Know your plant is earning what it should.' },
  { title: 'O&M service companies', text: 'Monitor many client sites from one dashboard and send technicians to the plants that actually need them.' },
  { title: 'Installers & EPCs', text: 'Prove post-handover performance to clients and catch commissioning faults in the first weeks.' },
];

function Who() {
  return (
    <section id="who" className="section section-alt">
      <div className="container">
        <motion.p className="eyebrow" {...fadeUp}>Who it's for</motion.p>
        <motion.h2 className="section-title" {...fadeUp}>Built for the people who keep plants running.</motion.h2>
        <div className="grid-3">
          {WHO.map((w, i) => (
            <motion.div key={w.title} className="card" {...fadeUp} transition={{ ...fadeUp.transition, delay: i * 0.1 }}>
              <h3>{w.title}</h3>
              <p>{w.text}</p>
            </motion.div>
          ))}
        </div>
        <motion.div className="roadmap card" {...fadeUp}>
          <h3>Roadmap</h3>
          <div className="roadmap-items">
            <span>Live data connectors (inverter APIs)</span>
            <span>Satellite irradiance for sites without sensors</span>
            <span>Portfolio view across many plants</span>
            <span>Email and WhatsApp alerts</span>
          </div>
        </motion.div>
      </div>
    </section>
  );
}

function FinalCta() {
  return (
    <section className="section cta-section">
      <div className="container cta-box">
        <h2>See your plant's lost energy in under a minute.</h2>
        <p>Run the demo sites, or upload a few months of your own data.</p>
        <div className="hero-cta">
          <a className="btn" href="#/app">Open the dashboard →</a>
          <a className="btn btn-ghost" href="#/app/new">Upload your data</a>
        </div>
      </div>
    </section>
  );
}

export default function Landing() {
  const [r1283, set1283] = useState(FALLBACK[1283]);
  const [r1433, set1433] = useState(FALLBACK[1433]);
  useEffect(() => {
    api.results('demo', '1283').then(set1283).catch(() => {});
    api.results('demo', '1433').then(set1433).catch(() => {});
  }, []);
  return (
    <div className="page">
      <Nav />
      <Hero r1283={r1283} />
      <Problem />
      <How />
      <Proof r1283={r1283} r1433={r1433} />
      <Who />
      <FinalCta />
      <footer className="footer">
        <div className="container footer-inner">
          <Logo />
          <p className="muted">
            A PSDS course project. Data: NREL PVDAQ public solar datasets. Pipeline: Python, pvlib, scikit-learn, FastAPI.
          </p>
        </div>
      </footer>
    </div>
  );
}
