"use client";

import { ArrowRight, BookOpen, CheckCircle2, CircleAlert, Clock3, FileText, Search, ShieldCheck } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import { corpusName, decisionReasons, execution, inference, label, readJson, readQuery, RequestError } from "./workspace";
import type { Citation, QueryResult, Send, System } from "./workspace";

const examples = [
  "What is the visitor booking lead time?",
  "What is the public status cadence?",
  "What is the visitor escort rule?",
];

function Evidence({ citation, number, send, inspect }: { citation: Citation; number: number; send: Send; inspect: boolean }) {
  const [open, setOpen] = useState(false);
  const [excerpt, setExcerpt] = useState<string | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!open) { setExcerpt(null); setError(""); return; }
    const ctrl = new AbortController();
    send("/api/catalog-citation?chunk_id=" + encodeURIComponent(citation.chunk_id), {signal: ctrl.signal})
      .then(readJson<{body: string}>)
      .then(data => { if (!ctrl.signal.aborted) setExcerpt(data.body); })
      .catch(() => { if (!ctrl.signal.aborted) setError("This excerpt is unavailable. Run the query again to refresh its sources."); });
    return () => ctrl.abort();
  }, [open, send, citation.chunk_id]);

  return <li className="evidence-row">
    <div className="source-reference"><span className="source-index">{number}</span><div><strong>{citation.document_name}</strong>
      <small>{label(citation.authority)}{citation.page_number ? " · Page " + citation.page_number : ""}</small></div></div>
    {inspect && <button className="secondary small" aria-expanded={open} aria-controls={"source-" + number}
      onClick={() => setOpen(value => !value)}>{open ? "Hide excerpt" : "View excerpt"}</button>}
    {open && <div id={"source-" + number} className="excerpt" aria-live="polite">
      {error ? <p role="alert">{error}</p> : excerpt === null ? <p role="status">Checking access to this excerpt…</p> : <p>{excerpt}</p>}
    </div>}
  </li>;
}

export default function Assistant({ send, system, result, onResult, onPending, inspect, catalogEpoch }: {
  send: Send; system: System | null; result: QueryResult | null; onResult: (value: QueryResult | null) => void;
  onPending: (value: boolean) => void; inspect: () => void; catalogEpoch: number;
}) {
  const [question, setQuestion] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [error, setError] = useState("");
  const [pending, setPending] = useState(false);
  const active = useRef<AbortController | null>(null);
  const input = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    return () => active.current?.abort();
  }, []);

  useEffect(() => {
    active.current?.abort();
    active.current = null;
    setPending(false);
    onPending(false);
    setError("");
  }, [catalogEpoch, onPending]);

  function cancel() {
    active.current?.abort();
    active.current = null;
    setPending(false);
    onPending(false);
    setError("");
  }

  async function query(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const asked = question.trim();
    if (!asked || active.current || !system) return;
    const synthetic = Boolean(system.hosted_research && confirmed);
    if (synthetic && new TextEncoder().encode(asked).length > 360) {
      setError("Hosted research accepts questions up to 360 UTF-8 bytes. Shorten the question or clear hosted consent.");
      return;
    }
    const ctrl = new AbortController();
    active.current = ctrl;
    setPending(true);
    onPending(true);
    setConfirmed(false);
    setError("");
    onResult(null);
    const started = performance.now();
    try {
      const response = await send("/api/query", {
        method: "POST", signal: ctrl.signal,
        headers: {"Content-Type":"application/json", Accept:"text/event-stream", ...(synthetic ? {"X-Synthetic-Research":"confirmed"} : {})},
        body: JSON.stringify({question: asked}),
      });
      if (!response.ok) throw new RequestError(response.status, "Query request rejected.");
      const verified = await readQuery(response);
      if (!ctrl.signal.aborted) onResult({question: asked, duration: performance.now() - started, ...verified});
    } catch (failure) {
      if (!ctrl.signal.aborted) setError(failure instanceof RequestError && failure.status === 429
        ? "The local query limit was reached. Wait a minute and try again."
        : "The query did not complete. No answer was released. Try again.");
    } finally {
      if (active.current === ctrl) {
        active.current = null;
        setPending(false);
        onPending(false);
      }
    }
  }

  const terminal = result?.terminal;
  const governance = terminal?.governance;
  const citations = terminal?.decision === "answer" ? terminal.retrieval_metadata ?? [] : [];
  return <div className="assistant-grid">
    <div className="stack">
      <section className="surface composer" aria-labelledby="ask-heading">
        <div className="section-heading"><h2 id="ask-heading"><BookOpen size={19}/> Ask a question</h2></div>
        <p className="muted">Search the knowledge available to your account. The server checks evidence before releasing an answer.</p>
        <form onSubmit={query} className="form-stack">
          <label htmlFor="question">Your question</label>
          <textarea id="question" ref={input} rows={4} maxLength={4000} required value={question}
            onChange={event => setQuestion(event.target.value)} placeholder="Ask about a policy, procedure, or record…"/>
          {system?.hosted_research && <label className="checkbox">
            <input type="checkbox" checked={confirmed} onChange={event => setConfirmed(event.target.checked)}/>
            This question is synthetic and may be sent to the configured research providers.
          </label>}
          <div className="form-actions">
            {pending && <button type="button" className="secondary" onClick={cancel}>Cancel</button>}
            <button className="primary" disabled={pending || !question.trim() || !system}>{pending ? "Processing…" : "Run governed query"}<ArrowRight size={17}/></button>
          </div>
        </form>
      </section>
      {pending && <div className="result-placeholder" role="status"><Clock3 size={21}/><div><strong>Waiting for the release decision</strong><p>The service is processing the question.</p></div></div>}
      {error && <div className="notice alert" role="alert">{error}</div>}
      {result && terminal && governance && <section className="surface result" aria-label="Query decision" aria-live="polite">
        <div className="result-meta">
          <span className={"badge " + terminal.decision}>{terminal.decision === "answer" ? <CheckCircle2 size={15}/> : <CircleAlert size={15}/>}
            {terminal.decision.toUpperCase()}</span>
          <span className="badge neutral">{execution(terminal)}</span>
          <span className="query-time"><Clock3 size={15}/> {(result.duration / 1000).toFixed(2)} s elapsed</span>
        </div>
        <h2>{result.question}</h2>
        <p className="muted">{decisionReasons[terminal.reason_code] ?? "The service recorded a release decision. See the inspector for details."}</p>
        {terminal.decision === "answer" && <div className="answer">{result.answer}</div>}
        {terminal.decision === "answer" && governance.verification_backend && <p className="result-method">
          {inference(governance.inference_backend)} · {label(governance.verification_backend)} verifier
        </p>}
        {citations.length > 0 && <div className="evidence-list">
          <h3><FileText size={17}/> Authorized evidence</h3>
          <ol>{citations.map((citation, index) => <Evidence citation={citation} key={citation.chunk_id} number={index + 1}
            send={send} inspect={Boolean(system?.catalog)}/>)}</ol>
        </div>}
        <button className="text-button" onClick={inspect}>Inspect this decision <ArrowRight size={16}/></button>
      </section>}
      {!result && !pending && !error && <div className="result-placeholder"><Search size={23}/>
        <div><strong>No query submitted</strong><p>The release decision and any authorized citations will appear here.</p></div>
      </div>}
    </div>
    <aside className="assistant-aside" aria-label="Query context">
      <section className="surface context">
        <h2><ShieldCheck size={18}/> Retrieval context</h2>
        <dl>
          <dt>Active corpus</dt><dd>{system ? corpusName(system.corpus) : "Checking…"}</dd>
          <dt>Configured inference</dt><dd>{system ? inference(system.configured_inference) : "Unavailable"}</dd>
        </dl>
        {system?.corpus.startsWith("alder-circuit") && <p className="muted">Alder Circuit records are fictional.</p>}
      </section>
      {system?.corpus === "alder-circuit-enterprise-v2.0.0" && <section className="examples">
        <h2>Try a question</h2>
        {examples.map(example => <button type="button" key={example} onClick={() => { setQuestion(example); input.current?.focus(); }}>
          <span>{example}</span><ArrowRight size={15}/>
        </button>)}
      </section>}
    </aside>
  </div>;
}
