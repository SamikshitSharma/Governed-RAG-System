"use client";

import { ArrowRight, BookOpen, CircleHelp, Database, FlaskConical, LogOut, PanelTop, ShieldCheck } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import Inspector from "./inspector";
import CatalogPanel from "./catalog-panel";
import ResearchPanel from "./research-panel";
import { decisionReasons, inference, label, readQuery } from "./workspace";
import type { QueryResult, Research, System } from "./workspace";

type Session = { role: string; token: string; epoch: number };
type View = "assistant" | "inspector" | "research" | "knowledge";
type Health = "Checking" | "Online" | "Unavailable";

const views = [
  { id: "assistant", name: "Knowledge assistant", Icon: BookOpen },
  { id: "inspector", name: "Governance inspector", Icon: ShieldCheck },
  { id: "research", name: "Research laboratory", Icon: FlaskConical },
  { id: "knowledge", name: "Knowledge management", Icon: Database },
] as const;

const title = "A Governance-Aware Retrieval-Augmented Generation Framework for Secure and Trustworthy Enterprise Knowledge Management.";

function Status({ health }: { health: Health }) {
  return <span className={"live-indicator " + health.toLowerCase()}><i aria-hidden="true"/>{health}</span>;
}

function AdminTools({ send, refresh }: {
  send: (path: string, options?: RequestInit) => Promise<Response>; refresh: () => void;
}) {
  const [message, setMessage] = useState("");
  const [pending, setPending] = useState(false);
  const [target, setTarget] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  async function upload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    setPending(true);
    setMessage("");
    try {
      const response = await send("/api/ingest", { method: "POST", body: new FormData(form) });
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.detail ?? "Upload failed.");
      setMessage("Indexed " + payload.chunks_created + " chunks. Document ID " + payload.doc_id + ".");
      form.reset();
      refresh();
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Upload failed.");
    } finally { setPending(false); }
  }
  async function remove(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!confirmed || !target) return;
    setPending(true);
    setMessage("");
    try {
      const response = await send("/api/ingest/" + encodeURIComponent(target), { method: "DELETE" });
      if (!response.ok) throw new Error("Deletion did not complete.");
      setMessage("Deletion completed for " + target + ".");
      setTarget("");
      setConfirmed(false);
      refresh();
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Deletion failed.");
    } finally { setPending(false); }
  }
  return <section className="panel">
    <h3>Document administration</h3>
    <p className="muted">Upload a local synthetic file up to 2 MiB. PDF uploads require legal authority.</p>
    <div className="admin-grid">
      <form onSubmit={upload} className="form-stack">
        <label htmlFor="doc-file">Local document</label><input id="doc-file" name="file" type="file" accept=".txt,.docx,.pdf" required/>
        <label htmlFor="doc-authority">Authority</label><select id="doc-authority" name="authority" required defaultValue="">
          <option value="" disabled>Select an authority</option>
          {["public","employee","engineering","management","legal","executive","financial","strategic"].map(role => <option value={role} key={role}>{label(role)}</option>)}
        </select>
        <button className="primary" disabled={pending}>Upload and index</button>
      </form>
      <form onSubmit={remove} className="form-stack">
        <label htmlFor="doc-id">Document ID to delete</label>
        <input id="doc-id" value={target} onChange={event => { setTarget(event.target.value); setConfirmed(false); }} pattern="[A-Za-z0-9_\-]{1,120}" required/>
        <label className="checkbox"><input type="checkbox" checked={confirmed} onChange={event => setConfirmed(event.target.checked)}/> Confirm removal from the active index</label>
        <button className="danger" disabled={pending || !confirmed}>Delete document</button>
      </form>
    </div>
    {!!message && <p role="status">{message}</p>}
  </section>;
}

function SignedIn({ session, health, signOut }: { session: Session; health: Health; signOut: (message?: string) => void }) {
  const controller = useRef<AbortController | null>(null);
  const [view, setView] = useState<View>("assistant");
  const [system, setSystem] = useState<System | null>(null);
  const [systemFailed, setSystemFailed] = useState(false);
  const [question, setQuestion] = useState("");
  const [syntheticConfirmed, setSyntheticConfirmed] = useState(false);
  const [result, setResult] = useState<QueryResult | null>(null);
  const [progress, setProgress] = useState<Record<string, string>>({});
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [research, setResearch] = useState<Research | null>(null);
  const [researchError, setResearchError] = useState("");
  const [documents, setDocuments] = useState<string[] | null>(null);
  const [count, setCount] = useState<number | null>(null);
  const [inventoryError, setInventoryError] = useState("");
  const [refresh, setRefresh] = useState(0);

  useEffect(() => {
    const active = new AbortController();
    controller.current = active;
    return () => active.abort();
  }, []);

  const send = useCallback(async (path: string, options?: RequestInit) => {
    const current = controller.current;
    if (!current || current.signal.aborted) throw new DOMException("Ended session", "AbortError");
    const headers = new Headers(options?.headers);
    headers.set("Authorization", "Bearer " + session.token);
    const response = await fetch(path, { ...options, headers, cache: "no-store", signal: current.signal });
    if (current.signal.aborted) throw new DOMException("Ended session", "AbortError");
    if (response.status === 401) {
      signOut("Your access token expired or was revoked. Sign in again.");
      throw new Error("Session expired.");
    }
    return response;
  }, [session.token, signOut]);

  useEffect(() => {
    let active = true;
    async function check() {
      try {
        const response = await send("/api/system");
        if (!response.ok) throw new Error("System information unavailable.");
        const payload: System = await response.json();
        if (active) { setSystem(payload); setSystemFailed(false); }
      } catch { if (active) setSystemFailed(true); }
    }
    void check();
    const timer = window.setInterval(() => void check(), 15_000);
    return () => { active = false; window.clearInterval(timer); };
  }, [send]);

  useEffect(() => {
    let active = true;
    async function load() {
      try {
        if (view === "research") {
          const response = await send("/api/research-summary");
          if (!response.ok) throw new Error(response.status === 403 ? "Research access is restricted." : "Verified pilot data is unavailable.");
          const payload: Research = await response.json();
          if (active) { setResearch(payload); setResearchError(""); }
        }
        if (view === "knowledge") {
          const [docs, stats] = await Promise.all([send("/api/documents"), send("/api/vector-stats")]);
          if (!docs.ok || !stats.ok) throw new Error("Scoped inventory is unavailable.");
          const [inventory, vectors] = await Promise.all([docs.json(), stats.json()]);
          if (active) { setDocuments(inventory.documents); setCount(vectors.total_chunks); setInventoryError(""); }
        }
      } catch (failure) {
        if (!active) return;
        const message = failure instanceof Error ? failure.message : "Service unavailable.";
        if (view === "research") { setResearch(null); setResearchError(message); }
        if (view === "knowledge") { setDocuments(null); setCount(null); setInventoryError(message); }
      }
    }
    void load();
    return () => { active = false; };
  }, [view, refresh, send]);

  async function query(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const asked = question.trim();
    const active = controller.current;
    if (!asked || pending || !active || active.signal.aborted) return;
    setPending(true); setError(""); setResult(null); setProgress({}); setSyntheticConfirmed(false);
    try {
      const response = await send("/api/query", { method: "POST", headers: {"Content-Type": "application/json", Accept: "text/event-stream", ...(syntheticConfirmed ? {"X-Synthetic-Research": "confirmed"} : {})}, body: JSON.stringify({question: asked}) });
      if (!response.ok) throw new Error(response.status >= 500 ? "The query service is unavailable." : "The query was rejected.");
      const verified = await readQuery(response, lifecycle => {
        if (!active.signal.aborted) setProgress(lifecycle);
      });
      if (!active.signal.aborted) setResult({question: asked, ...verified});
    } catch (failure) {
      if (!active.signal.aborted) setError(failure instanceof Error ? failure.message : "Query failed.");
    } finally {
      if (!active.signal.aborted) setPending(false);
    }
  }

  const terminal = result?.terminal;
  const timing = terminal?.governance.timings_ms.total;
  return <div className="workspace">
    <aside className="sidebar">
      <div className="workspace-label">WORKSPACE</div>
      <nav aria-label="Workspace sections">
        {views.filter(item => item.id !== "research" || system?.research_access).map(({id, name, Icon}) =>
          <button type="button" key={id} aria-current={view === id ? "page" : undefined} onClick={() => setView(id)}><Icon size={18}/>{name}</button>)}
      </nav>
      <div className="side-context">
        <small>ACTIVE CORPUS</small>
        <strong>{system?.corpus === "alder-circuit-corpus-v1.0.0" ? "Alder Circuit" : system?.corpus ? label(system.corpus.replaceAll("-", "_")) : "Unavailable"}</strong>
        <span>{system ? inference(system.configured_inference) : "Inference unavailable"}</span>
        {system?.provider_status && <span>Provider {system.provider_status === "configured" ? "configured" : "unavailable"}</span>}
      </div>
      <div className="side-identity"><small>AUTHENTICATED ROLE</small><strong>{label(session.role)}</strong><button onClick={() => {
          if (system?.catalog) void fetch("/api/session-revoke", {method:"POST", headers:{Authorization:"Bearer " + session.token}, keepalive:true}).catch(() => undefined);
          controller.current?.abort(); signOut();
        }}><LogOut size={16}/> Sign out</button></div>
    </aside>
    <main id="main-content" className="content">
      {view === "assistant" && <div className="stack">
        <section className="panel hero">
          <div className="eyebrow"><BookOpen size={16}/> AUTHENTICATED KNOWLEDGE ACCESS</div>
          <h2>Knowledge assistant</h2>
          <p>Ask the active corpus a question. Responses are checked against evidence available to your role.</p>
          <form onSubmit={query}>
            <label htmlFor="question">Your question</label>
            <textarea id="question" rows={3} maxLength={4000} value={question} onChange={event => setQuestion(event.target.value)} placeholder="What would you like to find out?" required/>
            {system?.hosted_research && <label className="checkbox"><input type="checkbox" checked={syntheticConfirmed}
              onChange={event => setSyntheticConfirmed(event.target.checked)}/> I confirm this question is synthetic and may be sent to model providers</label>}
            <div className="form-footer"><small>Only verified answers are released.</small><button className="primary" disabled={pending || !question.trim()}>{pending ? "Checking evidence…" : "Run governed query"}<ArrowRight size={17}/></button></div>
          </form>
        </section>
        {error && <div className="panel notice" role="alert">{error}</div>}
        {pending && <div className="panel notice" role="status">Query in progress. Waiting for the backend’s release decision.</div>}
        {result && terminal && <section className={"panel decision " + terminal.decision} aria-live="polite">
          <div className="decision-header"><span className={"decision-badge " + terminal.decision}>{terminal.decision.toUpperCase()}</span>
            {typeof timing === "number" && <span className="muted">Backend {timing.toFixed(0)} ms</span>}
          </div>
          <h3>{result.question}</h3>
          <p>{decisionReasons[terminal.reason_code] ?? terminal.reason ?? "Decision recorded by the backend."}</p>
          {result.answer && <div className="answer-text">{result.answer}</div>}
          <div className="detail-grid">
            <div><span>Evidence</span><strong>{label(terminal.governance.evidence_status)}</strong></div>
            <div><span>Conflict</span><strong>{label(terminal.governance.conflict_status)}</strong></div>
            <div><span>Verification</span><strong>{label(terminal.governance.verification_status)}</strong></div>
            <div><span>Inference used</span><strong>{inference(terminal.governance.inference_backend)}</strong></div>
            {terminal.governance.verification_backend && <div><span>Verifier used</span><strong>{terminal.governance.verification_backend}</strong></div>}
            {terminal.governance.fallback_reason && <div><span>Fallback</span><strong>Local extractive path</strong></div>}
          </div>
          {!!terminal.retrieval_metadata?.length && <div className="citations"><h4>Authorized sources</h4><ol>
            {terminal.retrieval_metadata.map(citation => <li key={citation.chunk_id}>{citation.document_name} <span>{label(citation.authority)}{citation.page_number ? " · p. " + citation.page_number : ""}</span></li>)}
          </ol></div>}
          <button className="text-button" onClick={() => setView("inspector")}>Inspect query lifecycle <ArrowRight size={15}/></button>
        </section>}
        {!result && !pending && !error && <section className="panel empty"><CircleHelp size={22}/><div><strong>No query yet</strong><p>Decisions and authorized citations will appear here.</p></div></section>}
      </div>}
      {view === "inspector" && <Inspector result={result} progress={progress} pending={pending}/>}
      {view === "research" && (research ? <ResearchPanel data={research}/> :
        <section className="panel"><h2>Research laboratory</h2><p role="status">{researchError || "Loading verified pilot data…"}</p></section>)}
      {view === "knowledge" && <div className="stack">
        <section className="panel">
          <div className="eyebrow"><Database size={16}/> PERMISSION-SCOPED INVENTORY</div>
          <h2>Knowledge management</h2>
          <div className="detail-grid">
            <div><span>Frontend</span><strong>Online</strong></div><div><span>Backend</span><strong>{health}</strong></div>
            <div><span>Vector store</span><strong>{systemFailed ? "Unavailable" : system?.vector_store ?? "Checking"}</strong></div>
            <div><span>Authorized chunks</span><strong>{count ?? (inventoryError ? "Unavailable" : "Checking")}</strong></div>
          </div>
          <div className="section-title"><h3>Authorized documents {documents && <span className="pill">{documents.length}</span>}</h3><button className="text-button" onClick={() => setRefresh(value => value + 1)}>Refresh inventory</button></div>
          {inventoryError ? <p role="alert">{inventoryError}</p> : !documents ? <p role="status">Loading authorized documents…</p> : documents.length ? <ul className="inventory">{documents.map(name => <li key={name}>{name}</li>)}</ul> : <p>No documents are available to this role.</p>}
        </section>
        {system?.catalog
          ? <CatalogPanel send={send} admin={system.admin} auditor={Boolean(system.mutation_audit_access)} refresh={() => setRefresh(value => value + 1)}/>
          : system?.admin && <AdminTools send={send} refresh={() => setRefresh(value => value + 1)}/>}
      </div>}
    </main>
  </div>;
}

export default function Home() {
  const [session, setSession] = useState<Session | null>(null);
  const [health, setHealth] = useState<Health>("Checking");
  const [theme, setTheme] = useState("system");
  const [notice, setNotice] = useState("");
  const [connecting, setConnecting] = useState(false);
  const tokenInput = useRef<HTMLInputElement | null>(null);
  const serial = useRef(0);

  useEffect(() => {
    const abort = new AbortController();
    const check = async () => {
      try {
        const response = await fetch("/api/health", { signal: abort.signal, cache: "no-store" });
        if (!abort.signal.aborted) setHealth(response.ok ? "Online" : "Unavailable");
      } catch { if (!abort.signal.aborted) setHealth("Unavailable"); }
    };
    void check();
    const timer = window.setInterval(() => void check(), 15_000);
    return () => { abort.abort(); window.clearInterval(timer); };
  }, []);

  const signOut = useCallback((message = "Signed out.") => { setSession(null); setNotice(message); }, []);

  async function signIn(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const token = tokenInput.current?.value.trim() ?? "";
    if (!token || connecting) return;
    setNotice(""); setConnecting(true);
    try {
      const response = await fetch("/api/session", {headers: {Authorization: "Bearer " + token}, cache: "no-store"});
      if (!response.ok) {
        setNotice(response.status === 401 ? "The token is invalid or expired." : "Sign-in is unavailable while the backend is offline.");
        return;
      }
      const { role } = await response.json();
      if (tokenInput.current) tokenInput.current.value = "";
      setSession({ role, token, epoch: ++serial.current });
    } catch { setNotice("The backend could not be reached."); }
    finally { setConnecting(false); }
  }

  return <div className="site" data-theme={theme}>
    <a className="skip-link" href="#main-content">Skip to content</a>
    <header className="topbar"><div className="brand"><span className="brand-mark"><ShieldCheck size={22}/></span><div><h1>Governed RAG</h1><span>Enterprise knowledge research</span></div></div>
      <div className="top-actions"><span className="backend-status"><PanelTop size={16}/> Backend <Status health={health}/></span>
        <label className="theme">Theme <select aria-label="Theme" value={theme} onChange={event => setTheme(event.target.value)}><option value="system">System</option><option value="light">Light</option><option value="dark">Dark</option></select></label>
      </div></header>
    {session ? <SignedIn key={session.epoch} session={session} health={health} signOut={signOut}/> :
      <main id="main-content" className="landing">
        <section className="landing-intro"><div className="eyebrow"><ShieldCheck size={17}/> DISSERTATION IMPLEMENTATION</div>
          <h2>{title}</h2>
          <p>Explore authenticated retrieval, trace a release decision, or review the local pilot results with a research account.</p>
        </section>
        <section className="panel signin"><h2>Sign in</h2><p className="muted">Use the access token provisioned for your demo identity.</p>
          <form onSubmit={signIn} className="form-stack">
            <label htmlFor="access-token">Demo access token</label>
            <input ref={tokenInput} id="access-token" type="password" autoComplete="off" spellCheck={false} maxLength={43} required/>
            <button className="primary" disabled={connecting}>{connecting ? "Validating token…" : "Sign in"}<ArrowRight size={17}/></button>
          </form>
          {notice && <p role="status" className="notice">{notice}</p>}
        </section>
      </main>}
  </div>;
}
