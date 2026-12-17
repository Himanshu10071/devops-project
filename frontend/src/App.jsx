import { useCallback, useEffect, useRef, useState } from 'react';
import { api, demoApi, guestSession } from './api';
import { ErrorBanner } from './components/ui';
import Attendance from './pages/Attendance';
import Dashboard from './pages/Dashboard';
import Members from './pages/Members';
import Plans from './pages/Plans';
import Trainers from './pages/Trainers';

const PAGES = {
  dashboard: { label: 'Dashboard', icon: '▦', component: Dashboard },
  members: { label: 'Members', icon: '👥', component: Members },
  attendance: { label: 'Attendance', icon: '✓', component: Attendance },
  plans: { label: 'Plans', icon: '₹', component: Plans },
  trainers: { label: 'Trainers', icon: '🏋️', component: Trainers },
};

const pageFromHash = () => {
  const key = window.location.hash.replace('#/', '');
  return PAGES[key] ? key : 'dashboard';
};

export default function App() {
  const [page, setPage] = useState(pageFromHash);
  const [toast, setToast] = useState('');
  const [mode, setMode] = useState('loading');
  const [session, setSession] = useState(null);
  const [busy, setBusy] = useState(false);
  const [demoError, setDemoError] = useState('');
  const actionPending = useRef(false);
  const sessionVersion = useRef(0);

  useEffect(() => {
    let mounted = true;
    guestSession.get().then((value) => {
      if (!mounted) return;
      setSession(value);
      setMode(value.active ? 'guest' : 'welcome');
    }).catch((error) => {
      if (!mounted) return;
      if (error.status === 404) {
        setMode('staff');
      } else {
        setDemoError(error.message);
        setMode('welcome');
      }
    });
    return () => { mounted = false; };
  }, []);

  const refreshSession = useCallback(async () => {
    const version = ++sessionVersion.current;
    try {
      const value = await guestSession.get();
      if (version !== sessionVersion.current) return;
      setSession(value);
      setDemoError('');
      if (!value.active) {
        setDemoError('Your guest session ended. Start a new demo to continue.');
        setMode('welcome');
      }
    } catch (error) {
      if (version === sessionVersion.current) setDemoError(error.message);
    }
  }, []);

  useEffect(() => {
    if (mode !== 'guest') return undefined;
    const refresh = () => { if (!actionPending.current) refreshSession(); };
    window.addEventListener('focus', refresh);
    const timer = setInterval(refresh, 15000);
    return () => {
      window.removeEventListener('focus', refresh);
      clearInterval(timer);
    };
  }, [mode, refreshSession]);

  const startDemo = async () => {
    if (actionPending.current) return;
    ++sessionVersion.current;
    actionPending.current = true;
    setBusy(true);
    setDemoError('');
    try {
      setSession(await guestSession.start());
      setMode('guest');
    } catch (error) {
      setDemoError(error.message);
    } finally {
      actionPending.current = false;
      setBusy(false);
    }
  };

  const expired = session?.expires_at && Date.parse(session.expires_at) <= Date.now();
  const mutationDisabled = mode === 'guest' && (busy || expired || !session?.remaining);
  const mutate = async (action) => {
    if (mode !== 'guest') return action();
    if (actionPending.current || mutationDisabled) throw new Error('No demo action is available right now.');
    actionPending.current = true;
    ++sessionVersion.current;
    setBusy(true);
    try {
      const result = await action();
      setSession(result.session);
      return result.record;
    } catch (error) {
      if (error.status === 429 || error.status === 401) await refreshSession();
      throw error;
    } finally {
      actionPending.current = false;
      setBusy(false);
    }
  };

  useEffect(() => {
    const onHash = () => setPage(pageFromHash());
    window.addEventListener('hashchange', onHash);
    return () => window.removeEventListener('hashchange', onHash);
  }, []);

  useEffect(() => {
    if (!toast) return undefined;
    const timer = setTimeout(() => setToast(''), 2600);
    return () => clearTimeout(timer);
  }, [toast]);

  const navigate = useCallback((key) => {
    window.location.hash = `/${key}`;
  }, []);

  const Page = PAGES[page].component;
  const demo = mode === 'guest';

  if (mode === 'loading') return <main className="main"><p role="status">Loading IronPulse…</p></main>;
  if (mode === 'welcome') {
    return (
      <main className="demo-welcome">
        <section className="panel demo-welcome-card" aria-labelledby="demo-welcome-title">
          <header className="demo-welcome-header">
            <span className="brand-mark" aria-hidden="true">IP</span>
            <h1 id="demo-welcome-title">IronPulse</h1>
          </header>
          <p className="demo-welcome-copy">Explore the gym dashboard with fictional records. Add or edit a member, or record a check-in.</p>
          <ErrorBanner message={demoError} />
          <div className="demo-welcome-actions">
            <button className="primary" onClick={startDemo} disabled={busy}>{busy ? 'Starting…' : 'Try Demo'}</button>
            <button className="ghost" onClick={() => setMode('staff')} disabled={busy}>Staff access</button>
          </div>
        </section>
      </main>
    );
  }

  return (
    <div className="app">
      <aside className="sidebar">
        <div className="brand">
          <span className="brand-mark">IP</span>
          <div>
            <b>IronPulse</b>
            <small>Gym Management</small>
          </div>
        </div>
        <nav>
          {Object.entries(PAGES).map(([key, p]) => (
            <a key={key} href={`#/${key}`} className={page === key ? 'active' : ''}>
              <span className="nav-icon" aria-hidden="true">{p.icon}</span>
              <span className="nav-label">{p.label}</span>
            </a>
          ))}
        </nav>
        <div className="side-bottom">
          <div className="upgrade">
            <strong>Train hard. Ship often.</strong>
            <p>Tested, scanned and deployed to Kubernetes on every commit.</p>
          </div>
          <div className="profile">
            <div className="avatar">{demo ? "G" : "HC"}</div>
            <div>
              <b>{demo ? 'Guest' : 'Himanshu Chauhan'}</b>
              <small>{demo ? 'Demo session' : 'Gym Admin'}</small>
            </div>
          </div>
        </div>
      </aside>
      <main className="main">
        {demo && (
          <div className="panel demo-status" role="status">
            <strong>Guest demo · {session.remaining} of {session.limit} actions remaining</strong>
            <span>Session expires at <time dateTime={session.expires_at}>{new Date(session.expires_at).toLocaleTimeString()}</time>.</span>
            {session.resets_at && <span>Next action available after {new Date(session.resets_at).toLocaleTimeString()}.</span>}
          </div>
        )}
        {demo && <ErrorBanner message={demoError} />}
        {!demo && session && <button className="ghost" onClick={startDemo} disabled={busy}>Try Demo</button>}
        <Page key={mode} api={demo ? demoApi : api} demo={demo} mutate={mutate}
          mutationDisabled={mutationDisabled} navigate={navigate} notify={setToast} />
      </main>
      {toast && (
        <div className="toast" role="status">
          {toast}
        </div>
      )}
    </div>
  );
}
