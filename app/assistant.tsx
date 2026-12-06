"use client";

import { ArrowDownRight, ArrowRight, CheckCircle2, CircleAlert, Clock3, FileText, GitBranch, CornerDownRight } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { FormEvent, MouseEvent } from "react";
import { corpusName, decisionReasons, execution, inference, label, readJson, readQuery, RequestError } from "./workspace";
import type { Citation, QueryResult, Send, System } from "./workspace";
import EvidencePath, { type Stage } from "./evidence-path";

const examples = [
  "What is the visitor booking lead time?",
  "What is the public status cadence?",
  "What is the visitor escort rule?",
];

type Excerpt = { body: string; title: string; provenance: string };

function SourceExcerpt({ chunk, send, openDocument }: { chunk: string; send: Send; openDocument: (id: string) => void }) {
  const [excerpt, setExcerpt] = useState<Excerpt | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    const request = new AbortController();
    send("/api/catalog-citation?chunk_id=" + encodeURIComponent(chunk), {signal: request.signal})
      .then(readJson<Excerpt>)
      .then(data => { if (!request.signal.aborted) setExcerpt(data); })
      .catch(failure => {
        if (request.signal.aborted) return;
        setError(failure instanceof RequestError && failure.status === 409
          ? "The catalog changed. Submit the question again to see current evidence."
          : "This excerpt is unavailable. Submit the question again to refresh its sources.");
      });
    return () => request.abort();
  }, [chunk, send]);
  const version = /^([a-f0-9]{32})_([a-f0-9]{32})_(\d{3})$/.exec(chunk);
  return <div className="excerpt" aria-live="polite">
    {error ? <p>{error}</p> : excerpt === null ? <p role="status">Checking access to this excerpt…</p> : <>
      <p className="source-excerpt-title">{excerpt.title}</p>
      <blockquote>{excerpt.body}</blockquote>
      {version && <details className="excerpt-version">
        <summary>Source version</summary>
        <dl><dt>Active version</dt><dd><code>{version[2]}</code></dd>
          <dt>Section</dt><dd>{Number(version[3]) + 1}</dd><dt>Provenance</dt><dd>{excerpt.provenance}</dd></dl>
        <button type="button" className="text-button" onClick={() => openDocument(version[1])}>Open document record <ArrowRight size={15}/></button>
      </details>}
    </>}
  </div>;
}

function SourceNote({ citation, number, send, canInspect, open, toggle, openDocument }: {
  citation: Citation; number: number; send: Send; canInspect: boolean; open: boolean; toggle: () => void;
  openDocument: (id: string) => void;
}) {
  return <li id={"evidence-note-" + number} className={"evidence-row" + (open ? " selected" : "")} tabIndex={-1}>
    <div className="source-reference">
      <span className="source-index" aria-hidden="true">{number}</span>
      <div><strong>{citation.document_name}</strong>
      <small>{label(citation.authority)}{citation.page_number ? " · Page " + citation.page_number : ""}</small></div>
    </div>
    {canInspect && <button type="button" className="source-toggle text-button"
      aria-expanded={open} aria-controls={"source-" + number} onClick={toggle}>{open ? "Hide excerpt" : "View excerpt"}<ArrowDownRight size={14}/></button>}
    <div id={"source-" + number} className="excerpt-fold" hidden={!open || !canInspect}>
      {open && canInspect && <SourceExcerpt chunk={citation.chunk_id} send={send} openDocument={openDocument}/>}
    </div>
  </li>;
}

function Release({ result, canInspect, visible, send, inspect, openDocument }: {
  result: QueryResult; canInspect: boolean; visible: boolean; send: Send; inspect: (stage?: Stage) => void;
  openDocument: (id: string) => void;
}) {
  const terminal = result.terminal;
  const governance = terminal.governance;
  const released = terminal.decision === "answer";
  const citations = released ? terminal.retrieval_metadata ?? [] : [];
  const [selected, setSelected] = useState<number | null>(null);
  const origin = useRef<HTMLButtonElement | null>(null);

  function selectReference(event: MouseEvent<HTMLButtonElement>, number: number) {
    origin.current = event.currentTarget;
    setSelected(number);
    requestAnimationFrame(() => document.getElementById("evidence-note-" + number)?.focus());
  }

  function toggleNote(number: number) {
    if (selected === number) {
      setSelected(null);
      origin.current?.focus();
    } else {
      origin.current = null;
      setSelected(number);
    }
  }

  return <section className={"result decision-" + terminal.decision + (citations.length ? " has-sources" : "")}
    aria-label="Query decision" onKeyDown={event => {
      if (event.key === "Escape" && selected !== null && origin.current) toggleNote(selected);
    }}>
    <header className="decision-header">
      <div className="result-meta" aria-live="polite">
        <span className={"badge " + terminal.decision}>
          {released ? <CheckCircle2 size={15}/> : <CircleAlert size={15}/>}
          {terminal.decision.toUpperCase()}
        </span>
        <span className="technical">{execution(terminal)}</span>
        <span className="query-time technical"><Clock3 size={14}/> {(result.duration / 1000).toFixed(2)} s elapsed</span>
      </div>
      <h2>{result.question}</h2>
    </header>
    <div className="reading-content">
      {(!released || terminal.reason_code !== "grounded_answer") && <p className="decision-reason">
        {decisionReasons[terminal.reason_code] ?? "The service recorded a release decision. See the inspector for details."}
      </p>}
      {released && <div className="answer" aria-label="Released answer">
        {result.answer.split("\n").filter(Boolean).map((line, row) => {
          const bullet = line.startsWith("- ");
          const sourceNumbers = Array.from(line.matchAll(/\[Document ([1-9]\d*)\]/g), match => Number(match[1]));
          return <p key={row} className={bullet ? "claim-line" : "answer-line"}
            data-linked={selected !== null && sourceNumbers.includes(selected) ? "true" : undefined}>
            {bullet && <CornerDownRight size={17} aria-hidden="true"/>}
            <span>{(bullet ? line.slice(2) : line).split(/(\[Document [1-9]\d*\])/g).map((part, index) => {
          const match = /^\[Document ([1-9]\d*)\]$/.exec(part);
          const number = match ? Number(match[1]) : 0;
          const source = citations[number - 1];
          return source ? <button key={index} className="inline-citation" aria-controls={"evidence-note-" + number}
            aria-expanded={selected === number} aria-label={"Open source " + number + ": " + source.document_name}
            onClick={event => selectReference(event, number)}>[{number}]</button> : part;
            })}</span>
          </p>;
        })}
      </div>}
      {released && governance.verification_backend && <p className="result-method technical">
        {inference(governance.inference_backend)} · {label(governance.verification_backend)} verifier
      </p>}
    </div>
    {citations.length > 0 && <aside className="evidence-list" aria-labelledby="evidence-heading">
      <h3 id="evidence-heading"><FileText size={17} aria-hidden="true"/>Authorized evidence</h3>
      <ol>{citations.map((citation, index) => <SourceNote citation={citation} key={citation.chunk_id} number={index + 1}
        send={send} canInspect={canInspect} open={visible && selected === index + 1}
        toggle={() => toggleNote(index + 1)} openDocument={openDocument}/>)}</ol>
    </aside>}
    <footer className="decision-trace">
      <EvidencePath governance={governance} inspect={inspect}/>
      <button className="text-button trace-link" onClick={() => inspect()}><GitBranch size={16}/> Inspect this decision <ArrowRight size={16}/></button>
    </footer>
  </section>;
}

export default function Assistant({ send, system, result, onResult, onPending, inspect, catalogEpoch, visible, role, openDocument }: {
  send: Send; system: System | null; result: QueryResult | null; onResult: (value: QueryResult | null) => void;
  onPending: (value: boolean) => void; inspect: (stage?: Stage) => void; catalogEpoch: number; visible: boolean; role: string;
  openDocument: (id: string) => void;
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

  return <div className="assistant">
    <div className="query-board">
      <section className="composer" aria-labelledby="ask-heading">
        <div className="composer-head"><h2 id="ask-heading">Ask a question</h2>
          <p className="technical">{label(role)}<span aria-hidden="true"> / </span>
            {system ? inference(system.configured_inference) : "Checking inference"}</p>
        </div>
        <form onSubmit={query} className="form-stack">
          <label className="sr-only" htmlFor="question">Your question</label>
          <textarea id="question" ref={input} rows={2} maxLength={4000} required value={question}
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
        {!result && !pending && system?.corpus === "alder-circuit-enterprise-v2.0.0" && <section className="examples">
          <h3>Try a question</h3>
          {examples.map(example => <button type="button" key={example} onClick={() => { setQuestion(example); input.current?.focus(); }}>
            <span>{example}</span><ArrowRight size={15}/>
          </button>)}
        </section>}
      </section>
    </div>
    {pending && <div className="result-placeholder pending-state" role="status"><Clock3 size={19}/>
      <div><strong>Waiting for the release decision</strong><p>The service is processing the question.</p></div></div>}
    {error && <div className="notice alert" role="alert">{error}</div>}
    {result && <Release key={result.question + result.duration} result={result} canInspect={Boolean(system?.catalog)}
      visible={visible} send={send} inspect={inspect} openDocument={openDocument}/>}
    {!result && !pending && !error && <div className="awaiting-evidence">
      <EvidencePath inspect={inspect}/>
      {system?.corpus.startsWith("alder-circuit") && <p className="muted">{corpusName(system.corpus)} is a fictional corpus.</p>}
    </div>}
  </div>;
}
