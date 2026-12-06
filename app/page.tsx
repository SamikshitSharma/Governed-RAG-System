"use client";

import { Activity, ArrowRight, BookOpen, Database, FlaskConical, GitBranch, LogOut, Menu, Settings2, ShieldCheck, X } from "lucide-react";
import Image from "next/image";
import { useCallback, useEffect, useRef, useState } from "react";
import type { FormEvent, ReactNode } from "react";
import Assistant from "./assistant";
import CatalogPanel, { AuditPanel } from "./catalog-panel";
import Inspector from "./inspector";
import LegacyAdmin from "./legacy-admin";
import ResearchPanel from "./research-panel";
import ProvenanceMark, { academicTitle } from "./provenance-mark";
import archivalPlates from "./assets/archival-plates.webp";
import { corpusName, inference, label, readJson } from "./workspace";
import type { QueryResult, Research, Send, System } from "./workspace";
import type { Stage } from "./evidence-path";

type Identity = { role: string; subject?: string; can_revoke?: boolean; session_tag?: string };
type Session = Identity & { token?: string; epoch: number };
type Health = "Checking" | "Online" | "Unavailable";
type Theme = "system" | "light" | "dark";
const csrfHeaders = { "X-Governed-CSRF": "same-origin" };

const navigation = [
  { id: "assistant", name: "Knowledge Assistant", icon: BookOpen },
  { id: "inspector", name: "Governance Inspector", icon: GitBranch },
  { id: "knowledge", name: "Knowledge Base", icon: Database },
  { id: "audit", name: "Administrative Audit", capability: "mutation_audit_access", icon: ShieldCheck },
  { id: "research", name: "Research Laboratory", capability: "research_access", icon: FlaskConical },
  { id: "system", name: "System & account", icon: Settings2 },
] as const;

type View = typeof navigation[number]["id"];

function Masthead({ health, theme, changeTheme, account }: {
  health: Health; theme: Theme; changeTheme: (theme: Theme) => void;
  account?: ReactNode;
}) {
  return <header className="masthead">
    <div className="masthead-line frame">
      <div className="brand"><ProvenanceMark className="brand-mark"/><span>Governed RAG</span></div>
      <div className="top-actions">
        <span className={"connection " + health.toLowerCase()}><Activity size={15} aria-hidden="true"/>
          <span>Local API · {health}</span></span>
        <label className="theme"><span className="sr-only">Theme</span>
          <select value={theme} onChange={event => changeTheme(event.target.value as Theme)}>
            <option value="system">System theme</option><option value="light">Light theme</option><option value="dark">Dark theme</option>
          </select>
        </label>
        {account}
      </div>
    </div>
  </header>;
}

function SystemPanel({ system, session, health, retry, signOut }: {
  system: System | null; session: Session; health: Health; retry: () => void; signOut: () => void;
}) {
  return <div className="system-folio">
    <section className="surface runtime-sheet">
      <div className="section-heading"><h2>Runtime</h2><button className="secondary" onClick={retry}>Refresh status</button></div>
      <dl className="definition-grid">
        <div><dt>Local API</dt><dd>{health}</dd></div>
        <div><dt>Profile</dt><dd>{system ? label(system.profile ?? "legacy") : "Unavailable"}</dd></div>
        <div><dt>Active corpus</dt><dd>{system?.corpus ?? "Unavailable"}</dd></div>
        <div><dt>Catalog generation</dt><dd>{system?.catalog_generation ?? "Unavailable"}</dd></div>
        <div><dt>Configured storage</dt><dd>{system?.configured_vector_store ?? "Unavailable"}</dd></div>
        <div><dt>Active storage</dt><dd>{system?.vector_store ?? "Unavailable"}</dd></div>
        <div><dt>Learned index</dt><dd>{system ? system.learned_index ?? "Unavailable" : "Checking"}</dd></div>
        <div><dt>Local representation</dt><dd>{system?.local_fallback ?? "Unavailable"}</dd></div>
        <div><dt>Configured inference</dt><dd>{system ? inference(system.configured_inference) : "Unavailable"}</dd></div>
        <div><dt>Provider configuration</dt><dd>{system?.provider_status ? label(system.provider_status) : "Unavailable"}</dd></div>
      </dl>
      <p className="muted">Each query result shows which inference and verification actually ran.</p>
    </section>
    <section className="surface account-sheet">
      <div className="section-heading"><h2>Account</h2><button className="secondary" onClick={signOut}><LogOut size={16}/> Sign out</button></div>
      <dl className="definition-grid">
        <div><dt>Principal</dt><dd>{session.subject ?? "Legacy local identity"}</dd></div>
        <div><dt>Role</dt><dd>{label(session.role)}</dd></div>
        <div><dt>Session</dt><dd>Authenticated on this workstation</dd></div>
      </dl>
    </section>
  </div>;
}

function LegacyInventory({ send, admin }: { send: Send; admin: boolean }) {
  const [state, setState] = useState<{ names: string[]; count: number } | null>(null);
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);
  const refresh = () => setRevision(value => value + 1);
  useEffect(() => {
    const ctrl = new AbortController();
    Promise.all([
      send("/api/documents", {signal: ctrl.signal}).then(readJson<{documents: string[]}>),
      send("/api/vector-stats", {signal: ctrl.signal}).then(readJson<{total_chunks: number}>),
    ]).then(([list, stats]) => { if (!ctrl.signal.aborted) { setError(""); setState({names: list.documents, count: stats.total_chunks}); } })
      .catch(() => { if (!ctrl.signal.aborted) { setState(null); setError("The authorized inventory is unavailable."); } });
    return () => ctrl.abort();
  }, [send, revision]);
  return <div className="stack">
    <section className="surface">
      <div className="section-heading"><h2>Authorized documents</h2><button className="secondary" onClick={refresh}>Refresh inventory</button></div>
      {error ? <p role="alert">{error}</p> : state ? <>
        <p className="muted">{state.names.length} documents · {state.count} chunks</p>
        <ul className="document-list">{state.names.map(name => <li key={name}>{name}</li>)}</ul>
        {!state.names.length && <p>No documents are available to your role.</p>}
      </> : <p role="status">Loading inventory…</p>}
    </section>
    {admin && <LegacyAdmin send={send} refresh={refresh}/>}
  </div>;
}

function ResearchView({ send }: { send: Send }) {
  const [research, setResearch] = useState<Research | null>(null);
  const [error, setError] = useState(false);
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    const ctrl = new AbortController();
    send("/api/research-summary", {signal: ctrl.signal}).then(readJson<Research>)
      .then(data => { if (!ctrl.signal.aborted) setResearch(data); })
      .catch(() => { if (!ctrl.signal.aborted) setError(true); });
    return () => ctrl.abort();
  }, [send, revision]);
  if (research) return <ResearchPanel data={research}/>;
  return <section className="surface">{error ? <><p role="alert">Verified research evidence is unavailable.</p>
    <button className="secondary" onClick={() => { setError(false); setRevision(value => value + 1); }}>Retry</button></> :
    <p role="status">Checking research artifact integrity…</p>}</section>;
}

function Workspace({ session, health, theme, changeTheme, endSession, revokeSession }: {
  session: Session; health: Health; endSession: (epoch: number, message: string) => void;
  revokeSession: (value: Session) => void; theme: Theme; changeTheme: (theme: Theme) => void;
}) {
  const sessionControl = useRef<AbortController | null>(null);
  const [view, setView] = useState<View>("assistant");
  const [focusStage, setFocusStage] = useState<Stage | null>(null);
  const [focusDocument, setFocusDocument] = useState<string>();
  const [menu, setMenu] = useState(false);
  const [system, setSystem] = useState<System | null>(null);
  const [systemError, setSystemError] = useState(false);
  const [revision, setRevision] = useState(0);
  const [result, setResult] = useState<QueryResult | null>(null);
  const [queryPending, setQueryPending] = useState(false);
  const [catalogEpoch, setCatalogEpoch] = useState(0);
  const generation = useRef<number>();
  const title = useRef<HTMLHeadingElement>(null);
  const menuTrigger = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    sessionControl.current = new AbortController();
    const current = sessionControl.current;
    return () => current.abort();
  }, []);

  const send: Send = useCallback(async (path, init) => {
    const current = sessionControl.current;
    if (!current || current.signal.aborted) throw new DOMException("Ended session", "AbortError");
    const signal = init?.signal ? AbortSignal.any([init.signal, current.signal]) : current.signal;
    const headers = new Headers(init?.headers);
    if (session.session_tag) {
      headers.set("X-Governed-Session", session.session_tag);
      headers.set("X-Governed-CSRF", csrfHeaders["X-Governed-CSRF"]);
    } else {
      headers.set("Authorization", "Bearer " + session.token);
    }
    const response = await fetch(path, { ...init, headers, cache: "no-store", signal });
    signal.throwIfAborted();
    if (response.status === 401) {
      current.abort();
      endSession(session.epoch, "Your session expired or was revoked. Sign in again.");
      throw new DOMException("Ended session", "AbortError");
    }
    return response;
  }, [session.token, session.session_tag, session.epoch, endSession]);

  useEffect(() => {
    const ctrl = new AbortController();
    let checking = false;
    async function check() {
      if (checking) return;
      checking = true;
      try {
        const current = await send("/api/system", {signal: ctrl.signal}).then(readJson<System>);
        if (ctrl.signal.aborted) return;
        if (generation.current !== current.catalog_generation) {
          generation.current = current.catalog_generation;
          setResult(previous => previous && (previous.terminal.governance.catalog_generation ?? -1) < (current.catalog_generation ?? -1) ? null : previous);
        }
        setSystem(current);
        setSystemError(false);
      } catch {
        if (!ctrl.signal.aborted) { setSystem(null); setSystemError(true); setResult(null); }
      } finally { checking = false; }
    }
    void check();
    const interval = window.setInterval(() => void check(), 8_000);
    window.addEventListener("focus", check);
    return () => { ctrl.abort(); window.clearInterval(interval); window.removeEventListener("focus", check); };
  }, [send, revision]);

  function open(next: View, stage: Stage | null = null, document?: string) {
    setView(next);
    setFocusStage(stage);
    setFocusDocument(document);
    setMenu(false);
    if (!stage) requestAnimationFrame(() => title.current?.focus());
  }

  function signOut() {
    sessionControl.current?.abort();
    revokeSession(session);
  }

  const visible = navigation.filter(item => !("capability" in item) || system?.[item.capability] === true);
  const route = visible.find(item => item.id === view) ?? visible[0];

  const publish = useCallback((next: QueryResult | null) => {
    if (sessionControl.current?.signal.aborted) return;
    if (next && (next.terminal.governance.catalog_generation ?? Infinity) < (generation.current ?? 0)) return;
    setResult(next);
  }, []);

  function catalogChanged() {
    setResult(null);
    setCatalogEpoch(value => value + 1);
    setRevision(value => value + 1);
  }

  return <div className="workspace">
    <Masthead health={health} theme={theme} changeTheme={changeTheme} account={<div className="account-controls">
      <span className="account-role" title={session.subject}>{label(session.role)}</span>
      <button className="icon-button" type="button" title="Sign out" aria-label="Sign out" onClick={signOut}><LogOut size={17}/></button>
    </div>}/>
      <div className="nav-line" onKeyDown={event => {
        if (event.key === "Escape" && menu) { setMenu(false); menuTrigger.current?.focus(); }
      }}>
        <div className="frame nav-frame">
          <button ref={menuTrigger} className="menu-toggle" type="button" aria-controls="workspace-nav" aria-expanded={menu}
            onClick={() => setMenu(value => !value)}>
            {menu ? <X size={17}/> : <Menu size={17}/>} Workspace menu
          </button>
          <nav id="workspace-nav" aria-label="Workspace" className={menu ? "workspace-nav open" : "workspace-nav"}>
            {visible.map(({id, name, icon: Icon}) => <button type="button" key={id}
              aria-current={route.id === id ? "page" : undefined} onClick={() => open(id)}><Icon size={17} aria-hidden="true"/>{name}</button>)}
          </nav>
        </div>
      </div>
    <main id="main-content" className="main-content" tabIndex={-1}>
      <header className="page-heading">
        <h1 tabIndex={-1} ref={title}>{route.name}</h1>
        {system && <span className="context-label">{corpusName(system.corpus)}</span>}
      </header>
      {systemError && <div className="notice alert" role="alert">Workspace permissions and runtime details are temporarily unavailable.
        <button className="secondary" onClick={() => setRevision(value => value + 1)}>Retry</button></div>}
      <div hidden={route.id !== "assistant"}>
        <Assistant send={send} system={system} result={result} onResult={publish} visible={route.id === "assistant"} role={session.role}
          onPending={setQueryPending} inspect={stage => open("inspector", stage ?? null)} catalogEpoch={catalogEpoch}
          openDocument={id => open("knowledge", null, id)}/>
      </div>
      {route.id === "inspector" && <Inspector result={result} pending={queryPending} details={Boolean(system?.inspect_details)}
        focusStage={focusStage} returnToQuestion={() => open("assistant")}/>}
      {route.id === "knowledge" && (system?.catalog ?
        <CatalogPanel send={send} admin={system.admin} history={Boolean(system.history_access)}
          generation={system.catalog_generation} onMutation={catalogChanged} initialDocument={focusDocument}/> :
        system ? <LegacyInventory send={send} admin={system.admin}/> : <p role="status">Waiting for catalog permissions…</p>)}
      {route.id === "audit" && <AuditPanel send={send}/>}
      {route.id === "research" && <ResearchView send={send}/>}
      {route.id === "system" && <SystemPanel health={health} system={system} session={session}
        retry={() => setRevision(value => value + 1)} signOut={signOut}/>}
    </main>
  </div>;
}

export default function Home() {
  const [session, setSession] = useState<Session | null>(null);
  const [health, setHealth] = useState<Health>("Checking");
  const [theme, setTheme] = useState<Theme>("system");
  const [notice, setNotice] = useState("");
  const [signingIn, setSigningIn] = useState(false);
  const [entra, setEntra] = useState(false);
  const [revoking, setRevoking] = useState<string>();
  const [checkingIdentity, setCheckingIdentity] = useState(false);
  const tokenInput = useRef<HTMLInputElement>(null);
  const entraButton = useRef<HTMLButtonElement>(null);
  const identityChannel = useRef<BroadcastChannel | null>(null);
  const epoch = useRef(0);

  useEffect(() => {
    try {
      const stored = localStorage.getItem("governed-rag.theme");
      if (stored === "dark" || stored === "light") setTheme(stored);
    } catch { /* The system theme remains available without browser storage. */ }
    const ctrl = new AbortController();
    const check = () => fetch("/api/health", {signal: ctrl.signal, cache: "no-store"})
      .then(response => { if (!ctrl.signal.aborted) setHealth(response.ok ? "Online" : "Unavailable"); })
      .catch(() => { if (!ctrl.signal.aborted) setHealth("Unavailable"); });
    void check();
    const timer = window.setInterval(check, 15_000);
    return () => { ctrl.abort(); window.clearInterval(timer); };
  }, []);

  useEffect(() => {
    if (location.origin !== "https://127.0.0.1:3030") return;
    const ctrl = new AbortController();
    const current = epoch.current;
    const channel = typeof BroadcastChannel === "function" ? new BroadcastChannel("governed-rag.browser-session") : null;
    identityChannel.current = channel;
    if (channel) channel.onmessage = () => {
      ++epoch.current;
      setSession(null);
      setRevoking(undefined);
      setSigningIn(false);
      setNotice("The browser identity changed in another tab. Reload to check the current session.");
    };
    setCheckingIdentity(true);
    async function restore() {
      try {
        const mode = await fetch("/api/identity-mode", {signal: ctrl.signal, cache: "no-store"})
          .then(readJson<{ enabled: boolean }>);
        if (ctrl.signal.aborted || !mode.enabled) return;
        setEntra(true);
        const signInOutcome = new URLSearchParams(location.search).get("signin");
        if (signInOutcome === "failed" || signInOutcome === "complete") {
          history.replaceState(history.state, "", "/");
        }
        if (signInOutcome === "failed") {
          setNotice("Microsoft sign-in could not be completed. Try again.");
          return;
        }
        const response = await fetch("/api/session", {signal: ctrl.signal, cache: "no-store"});
        if (!response.ok) return;
        const identity = await readJson<Identity>(response);
        if (!ctrl.signal.aborted && current === epoch.current && identity.session_tag) {
          if (signInOutcome === "complete") channel?.postMessage("changed");
          setSession({...identity, epoch: ++epoch.current});
          requestAnimationFrame(() => document.getElementById("main-content")?.focus());
        }
      } catch {
        if (!ctrl.signal.aborted) setNotice("Could not check the browser session. Reload and try again.");
      } finally {
        if (!ctrl.signal.aborted) setCheckingIdentity(false);
      }
    }
    void restore();
    return () => {
      ctrl.abort();
      channel?.close();
      identityChannel.current = null;
    };
  }, []);

  const endSession = useCallback((expected: number, message: string) => {
    if (expected !== epoch.current) return;
    ++epoch.current;
    setSession(null);
    setNotice(message);
    requestAnimationFrame(() => (entraButton.current ?? tokenInput.current)?.focus());
  }, []);

  async function revokeBrowserSession(tag: string, expected: number) {
    setRevoking(tag);
    setSigningIn(true);
    try {
      const response = await fetch("/auth/entra/signout", {
        method: "POST", headers: {...csrfHeaders, "X-Governed-Session": tag}, cache: "no-store", keepalive: true,
      });
      if (!response.ok && response.status !== 401) throw new Error();
      if (response.ok) identityChannel.current?.postMessage("changed");
      if (epoch.current === expected) {
        setRevoking(undefined);
        setNotice("Signed out. The server session is inactive.");
      }
    } catch {
      if (epoch.current === expected) setNotice("Server sign-out could not be confirmed. Retry sign-out.");
    } finally {
      if (epoch.current === expected) setSigningIn(false);
    }
  }

  function revokeSession(value: Session) {
    endSession(value.epoch, value.can_revoke ? "Signed out locally. Confirming session revocation…" : "Signed out of this browser.");
    if (!value.can_revoke) return;
    const ended = epoch.current;
    if (value.session_tag) {
      void revokeBrowserSession(value.session_tag, ended);
      return;
    }
    fetch("/api/session-revoke", {method: "POST", headers: {Authorization: "Bearer " + value.token}, keepalive: true})
      .then(response => response.ok || response.status === 401)
      .catch(() => false)
      .then(ok => {
        if (ended === epoch.current) setNotice(ok ? "Signed out. The server session is inactive." :
          "Signed out locally. Server revocation could not be confirmed.");
      });
  }

  async function signInWithMicrosoft() {
    if (signingIn || revoking) return;
    setSigningIn(true);
    setNotice("");
    try {
      const reply = await fetch("/auth/entra/start", {method: "POST", headers: csrfHeaders, cache: "no-store"})
        .then(readJson<{ authorize_url: string }>);
      const url = new URL(reply.authorize_url);
      if (url.origin !== "https://login.microsoftonline.com" || url.username || url.password
          || !/^\/[0-9a-f-]{36}\/oauth2\/v2\.0\/authorize$/.test(url.pathname)) throw new Error();
      window.location.assign(url.href);
    } catch {
      setNotice("Microsoft sign-in is temporarily unavailable. Try again.");
      setSigningIn(false);
    }
  }

  async function signIn(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const token = tokenInput.current?.value.trim() ?? "";
    if (!token || signingIn) return;
    const current = ++epoch.current;
    setSigningIn(true);
    setNotice("");
    try {
      const response = await fetch("/api/session", {headers: {Authorization: "Bearer " + token}, cache: "no-store"});
      if (!response.ok) {
        setNotice(response.status === 401 ? "The access token is invalid or expired." : "The local API is unavailable.");
        return;
      }
      const identity = await readJson<Identity>(response);
      if (tokenInput.current) tokenInput.current.value = "";
      setSession({...identity, token, epoch: current});
      requestAnimationFrame(() => document.getElementById("main-content")?.focus());
    } catch { setNotice("Could not reach the local API. Try again."); }
    finally { setSigningIn(false); }
  }

  function changeTheme(value: Theme) {
    setTheme(value);
    try { localStorage.setItem("governed-rag.theme", value); } catch {}
  }

  return <div className="site" data-theme={theme}>
    <a className="skip-link" href="#main-content">Skip to content</a>
    {session ? <Workspace key={session.epoch} session={session} health={health} theme={theme} changeTheme={changeTheme}
      endSession={endSession} revokeSession={revokeSession}/> : <>
      <Masthead health={health} theme={theme} changeTheme={changeTheme}/>
      <main className="signin-layout frame" id="main-content" tabIndex={-1}>
        <div className="signin-column">
          <header className="signin-intro">
            <h1>Follow the <em>evidence.</em></h1>
            <p>Ask across the records your role can access. Read the sources behind an answer and see why the system releases or withholds it.</p>
          </header>
          <section className="sign-in" aria-labelledby="signin-heading">
          <h2 id="signin-heading">Sign in</h2>
          {checkingIdentity ? <p role="status">Checking your session…</p> : entra ?
            <div className="form-stack">
              <p className="muted">Use your assigned Microsoft work or school account.</p>
              {revoking ? <button type="button" className="secondary" disabled={signingIn}
                onClick={() => void revokeBrowserSession(revoking, epoch.current)}>Retry sign out</button> :
                <button ref={entraButton} type="button" className="primary" disabled={signingIn} onClick={signInWithMicrosoft}>
                  {signingIn ? "Opening Microsoft…" : "Sign in with Microsoft"}<ArrowRight size={16}/>
                </button>}
            </div> : <>
          <p className="muted">Use the local access token issued for your role.</p>
          <form onSubmit={signIn} className="form-stack">
            <label htmlFor="access-token">Access token</label>
            <input ref={tokenInput} id="access-token" type="password" autoComplete="off" spellCheck={false} maxLength={43} required/>
            <button className="primary" disabled={signingIn}>{signingIn ? "Checking token…" : "Sign in"}<ArrowRight size={16}/></button>
          </form></>}
          {notice && <p className="notice" role="status">{notice}</p>}
          </section>
        </div>
        <div className="signin-plate" aria-hidden="true">
          <Image src={archivalPlates} alt="" fill priority sizes="(max-width: 700px) 100vw, 45vw" unoptimized/>
          <div className="plate-register"><ProvenanceMark className="plate-mark"/></div>
        </div>
        <footer className="project-credit"><span>Alder Circuit · Fictional dataset</span><span>{academicTitle}</span></footer>
      </main>
    </>}
  </div>;
}
