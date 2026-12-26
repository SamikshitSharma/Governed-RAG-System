"use client";

import { Command as CommandIcon, FlaskConical, Layers, LogOut, MessageSquareText, Moon, ScrollText, SlidersHorizontal, Sun, Waypoints } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import Assistant from "./assistant";
import AuditPanel from "./audit-panel";
import CatalogPanel from "./catalog-panel";
import Inspector from "./inspector";
import LegacyInventory from "./legacy-admin";
import Palette, { type Command } from "./palette";
import ProvenanceMark from "./provenance-mark";
import ResearchPanel from "./research-panel";
import { morph } from "./scene";
import type { Stage } from "./stages";
import SystemPanel, { type Health } from "./system-view";
import { corpusName, label, readJson } from "./workspace";
import type { QueryResult, Research, Send, System } from "./workspace";

export type Identity = { role: string; subject?: string; can_revoke?: boolean; session_tag?: string };
export type Session = Identity & { token?: string; epoch: number };
export type Theme = "system" | "light" | "dark";
export const csrfHeaders = { "X-Governed-CSRF": "same-origin" };

const navigation = [
  { id: "assistant", name: "Knowledge Assistant", short: "Assistant", icon: MessageSquareText },
  { id: "inspector", name: "Governance Inspector", short: "Inspector", icon: Waypoints },
  { id: "knowledge", name: "Knowledge Base", short: "Knowledge", icon: Layers },
  { id: "audit", name: "Administrative Audit", short: "Audit", capability: "mutation_audit_access", icon: ScrollText },
  { id: "research", name: "Research Laboratory", short: "Research", capability: "research_access", icon: FlaskConical },
  { id: "system", name: "System & account", short: "System", icon: SlidersHorizontal },
] as const;
type View = typeof navigation[number]["id"];
const fromHash = () => navigation.find(item => "#/" + item.id === location.hash)?.id ?? "assistant";

export function ThemeControl({ theme, dark, changeTheme }: { theme: Theme; dark: boolean; changeTheme: (theme: Theme) => void }) {
  return <label className="theme-control" title="Theme">
    <span className="theme-icon" data-dark={dark} aria-hidden="true"><Sun size={18}/><Moon size={18}/></span><span className="sr-only">Theme</span>
    <select value={theme} onChange={event => changeTheme(event.target.value as Theme)}>
      <option value="system">System theme</option><option value="light">Light theme</option><option value="dark">Dark theme</option>
    </select>
  </label>;
}

export function Connection({ health }: { health: Health }) {
  return <span className="connection" data-health={health.toLowerCase()} title={"Local API: " + health}><i aria-hidden="true"/><span>Local API {health.toLowerCase()}</span></span>;
}

function ResearchView({ send }: { send: Send }) {
  const [research, setResearch] = useState<Research | null>(null);
  const [error, setError] = useState(false);
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    const ctrl = new AbortController();
    send("/api/research-summary", { signal: ctrl.signal }).then(readJson<Research>)
      .then(data => { if (!ctrl.signal.aborted) setResearch(data); })
      .catch(() => { if (!ctrl.signal.aborted) setError(true); });
    return () => ctrl.abort();
  }, [send, revision]);
  if (research) return <ResearchPanel data={research}/>;
  return <section className="slab empty-state">{error ? <><p role="alert"><strong>Verified research evidence is unavailable.</strong></p>
    <p className="muted">This view shows only archived results whose checksums match. None were found for this workspace.</p>
    <button className="button" onClick={() => { setError(false); setRevision(value => value + 1); }}>Check again</button></> :
    <p role="status" className="loading-line">Checking research artifact integrity…</p>}</section>;
}

export default function Workspace({ session, health, theme, dark, changeTheme, endSession, revokeSession }: {
  session: Session; health: Health; endSession: (epoch: number, message: string) => void;
  revokeSession: (value: Session) => void; theme: Theme; dark: boolean; changeTheme: (theme: Theme) => void;
}) {
  const sessionControl = useRef<AbortController | null>(null);
  const [view, setView] = useState<View>(fromHash);
  const [focusStage, setFocusStage] = useState<Stage | null>(null);
  const [focusDocument, setFocusDocument] = useState<{ id: string; key: number }>();
  const [system, setSystem] = useState<System | null>(null);
  const [systemError, setSystemError] = useState(false);
  const [revision, setRevision] = useState(0);
  const [result, setResult] = useState<QueryResult | null>(null);
  const [trail, setTrail] = useState<QueryResult[]>([]);
  const [queryPending, setQueryPending] = useState(false);
  const [catalogEpoch, setCatalogEpoch] = useState(0);
  /** The number of the open palette, or 0. A new number each time, so a quick reopening is a new dialog. */
  const [palette, setPalette] = useState(0);
  const generation = useRef<number>();
  const openings = useRef(0);
  const title = useRef<HTMLHeadingElement>(null);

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
        const current = await send("/api/system", { signal: ctrl.signal }).then(readJson<System>);
        if (ctrl.signal.aborted) return;
        if (generation.current !== current.catalog_generation) {
          generation.current = current.catalog_generation;
          const live = (item: QueryResult) => (item.terminal.governance.catalog_generation ?? -1) >= (current.catalog_generation ?? -1);
          setResult(previous => previous && live(previous) ? previous : null);
          setTrail(previous => previous.filter(live));
        }
        setSystem(current);
        setSystemError(false);
      } catch {
        if (!ctrl.signal.aborted) { setSystem(null); setSystemError(true); setResult(null); setTrail([]); }
      } finally { checking = false; }
    }
    void check();
    const interval = window.setInterval(() => void check(), 8_000);
    window.addEventListener("focus", check);
    return () => { ctrl.abort(); window.clearInterval(interval); window.removeEventListener("focus", check); };
  }, [send, revision]);

  const show = useCallback((next: View, stage: Stage | null = null, document?: string) => {
    void morph(() => {
      setView(next);
      setFocusStage(stage);
      // A fresh key each time, so asking for the same document again opens it again.
      setFocusDocument(document ? { id: document, key: ++openings.current } : undefined);
    }).then(() => {
      if (!stage && !document) requestAnimationFrame(() => title.current?.focus({ preventScroll: true }));
    });
  }, []);

  function open(next: View, stage: Stage | null = null, document?: string) {
    if (location.hash !== "#/" + next) history.pushState(null, "", "#/" + next);
    show(next, stage, document);
  }

  useEffect(() => {
    // Only the view name is kept in the address; questions, results and document IDs never are.
    const back = () => show(fromHash());
    window.addEventListener("popstate", back);
    return () => window.removeEventListener("popstate", back);
  }, [show]);

  useEffect(() => {
    const shortcut = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k" && !document.querySelector("dialog[open]")) {
        event.preventDefault();
        setPalette(++openings.current);
      }
    };
    window.addEventListener("keydown", shortcut);
    return () => window.removeEventListener("keydown", shortcut);
  }, []);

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
    if (next) setTrail(previous => previous.some(item => item.id === next.id) ? previous : [...previous, next].slice(-8));
  }, []);

  function catalogChanged() {
    setResult(null);
    setTrail([]);
    setCatalogEpoch(value => value + 1);
    setRevision(value => value + 1);
  }

  const commands: Command[] = [
    ...visible.map(item => ({ id: item.id, name: item.name, run: () => open(item.id) })),
    { id: "theme", name: dark ? "Switch to light theme" : "Switch to dark theme", run: () => changeTheme(dark ? "light" : "dark") },
    { id: "signout", name: "End this session", run: signOut },
  ];

  return <div className="workspace" data-view={route.id}>
    <header className="rail">
      <div className="rail-brand"><ProvenanceMark className="brand-mark"/><span>Governed RAG</span></div>
      <nav aria-label="Workspace" style={{ "--current": visible.indexOf(route), "--count": visible.length } as React.CSSProperties}>
        {visible.map(({ id, name, short, icon: Icon }) => <button type="button" key={id} aria-label={name}
          aria-current={route.id === id ? "page" : undefined} onClick={() => open(id)}>
          <Icon size={21} strokeWidth={1.6} aria-hidden="true"/><span>{short}</span></button>)}
      </nav>
      <div className="rail-tools">
        <Connection health={health}/>
        <ThemeControl theme={theme} dark={dark} changeTheme={changeTheme}/>
        <button className="icon-button" type="button" title="Sign out" aria-label="Sign out" onClick={signOut}><LogOut size={18}/></button>
      </div>
    </header>
    <main id="main-content" className="stage" tabIndex={-1}>
      <header className="view-head">
        <h1 tabIndex={-1} ref={title}>{route.name}</h1>
        {system && <p>{corpusName(system.corpus)}</p>}
        <span className="role-chip" title={session.subject}>{label(session.role)}</span>
        <button type="button" className="palette-trigger" onClick={() => setPalette(++openings.current)} aria-label="Open command palette" aria-keyshortcuts="Control+K">
          <CommandIcon size={14} aria-hidden="true"/><span>Go to</span><kbd>Ctrl K</kbd></button>
      </header>
      {systemError && <div className="notice alert" role="alert"><p>Workspace permissions and runtime details are temporarily unavailable.</p>
        <button className="button" onClick={() => setRevision(value => value + 1)}>Retry</button></div>}
      <div hidden={route.id !== "assistant"} className="view">
        <Assistant send={send} system={system} result={result} trail={trail} onResult={publish} visible={route.id === "assistant"} role={session.role}
          onPending={setQueryPending} inspect={stage => open("inspector", stage ?? null)} catalogEpoch={catalogEpoch}
          openDocument={id => open("knowledge", null, id)}/>
      </div>
      {route.id === "inspector" && <div className="view"><Inspector result={result} pending={queryPending} details={Boolean(system?.inspect_details)}
        focusStage={focusStage} returnToQuestion={() => open("assistant")}/></div>}
      {route.id === "knowledge" && <div className="view">{system?.catalog ?
        <CatalogPanel key={focusDocument?.key ?? "shelf"} send={send} admin={system.admin} history={Boolean(system.history_access)}
          generation={system.catalog_generation} onMutation={catalogChanged} initialDocument={focusDocument?.id}/> :
        system ? <LegacyInventory send={send} admin={system.admin}/> : <p role="status" className="loading-line">Waiting for catalog permissions…</p>}</div>}
      {route.id === "audit" && <div className="view"><AuditPanel send={send}/></div>}
      {route.id === "research" && <div className="view"><ResearchView send={send}/></div>}
      {route.id === "system" && <div className="view"><SystemPanel health={health} system={system} role={session.role} subject={session.subject}
        retry={() => setRevision(value => value + 1)} signOut={signOut}/></div>}
    </main>
    {palette > 0 && <Palette key={palette} commands={commands} send={send} catalog={Boolean(system?.catalog)} generation={system?.catalog_generation} close={() => setPalette(0)}
      openDocument={id => open("knowledge", null, id)}/>}
  </div>;
}
