import { useEffect, useState } from 'react';
import Landing from './pages/Landing.jsx';
import Dashboard from './pages/Dashboard.jsx';

function useHashRoute() {
  const [hash, setHash] = useState(window.location.hash || '#/');
  useEffect(() => {
    const on = () => setHash(window.location.hash || '#/');
    window.addEventListener('hashchange', on);
    return () => window.removeEventListener('hashchange', on);
  }, []);
  return hash;
}

export function Logo() {
  return (
    <a href="#/" className="logo" aria-label="SunSentry home">
      <svg viewBox="0 0 32 32" width="26" height="26" aria-hidden="true">
        <circle cx="16" cy="16" r="6.5" fill="var(--sun)" />
        <g stroke="var(--sun)" strokeWidth="2.4" strokeLinecap="round">
          <path d="M16 2.5v4M16 25.5v4M2.5 16h4M25.5 16h4M6.4 6.4l2.8 2.8M22.8 22.8l2.8 2.8M6.4 25.6l2.8-2.8M22.8 9.2l2.8-2.8" />
        </g>
      </svg>
      <span>SunSentry</span>
    </a>
  );
}

export default function App() {
  const hash = useHashRoute();
  const isApp = hash.startsWith('#/app');
  useEffect(() => {
    if (!hash.includes('#/') || hash === '#/' || isApp) window.scrollTo(0, 0);
  }, [hash, isApp]);
  return isApp ? <Dashboard route={hash} /> : <Landing />;
}
