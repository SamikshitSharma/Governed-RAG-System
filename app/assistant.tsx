"use client";

import { ArrowRight, ArrowUp, ChevronDown, Clock3, FileText, History, Square } from "lucide-react";
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import type { FormEvent, MouseEvent, ReactNode } from "react";
import { classificationBasis, corpusName, decisionReasons, execution, inference, label, originName, readJson, readQuery, RequestError } from "./workspace";
import type { Citation, Completeness, Governance, ProvenanceDetail, QueryResult, Send, System } from "./workspace";
import { Bench, morph } from "./scene";
import { pathSummary, stages, stageStatuses, type Stage } from "./stages";

/** Questions about sections that are published to every role, so an example never hints at restricted material. */
const examples: Record<string, string[]> = {
  "alder-circuit-enterprise-v2.0.0": ["What is the visitor booking lead time?", "What is the public status cadence?", "What is the visitor escort rule?"],
  "ukgov-functional-standards-public-v1": ["What are functional standards?", "What is the comply or explain principle?", "What is the public sector equality duty?"],
};

type Excerpt = { body: string; title: string; provenance: string; authority?: string; provenance_detail?: ProvenanceDetail };

/** Mark the released sentences where they occur word for word in the source. Anything else stays unmarked. */
function Quoted({ body, claims }: { body: string; claims: string[] }) {
  const spans = claims.map(claim => [body.indexOf(claim), claim.length] as const).filter(([at]) => at >= 0).sort((a, b) => a[0] - b[0]);
  const parts: ReactNode[] = [];
  let from = 0;
  for (const [at, length] of spans) {
    if (at < from) continue;
    parts.push(body.slice(from, at), <mark key={at}>{body.slice(at, at + length)}</mark>);
    from = at + length;
  }
  return <blockquote tabIndex={0}>{parts}{body.slice(from)}</blockquote>;
}

function SourceExcerpt({ chunk, send, openDocument, claims = [] }: {
  chunk: string; send: Send; openDocument: (id: string) => void; claims?: string[];
}) {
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
    {error ? <p>{error}</p> : excerpt === null ? <p role="status" className="loading-line">Checking access to this excerpt…</p> : <>
      <p className="source-excerpt-title">{excerpt.title}</p>
      <Quoted body={excerpt.body} claims={claims}/>
      {version && <details className="excerpt-version">
        <summary>Source version</summary>
        <dl><dt>Active version</dt><dd><code>{version[2]}</code></dd>
          <dt>Section</dt><dd>{Number(version[3]) + 1}</dd>
          {excerpt.provenance_detail ? <>
            <dt>Source</dt><dd>{originName(excerpt.provenance_detail)} · {excerpt.provenance_detail.origin === "authentic_public"
              ? excerpt.provenance_detail.source.replace(/^Authentic public source: /, "") : excerpt.provenance_detail.source}</dd>
            <dt>Classification</dt><dd>{label(excerpt.provenance_detail.classification)}
              {classificationBasis(excerpt.provenance_detail) && <> · {classificationBasis(excerpt.provenance_detail)}</>}</dd>
          </> : <><dt>Provenance</dt><dd>{excerpt.provenance}</dd></>}</dl>
        <button type="button" className="text-button" onClick={() => openDocument(version[1])}>Open document record <ArrowRight size={15}/></button>
      </details>}
    </>}
  </div>;
}

function SourceNote({ citation, number, send, canInspect, open, toggle, openDocument, claims }: {
  citation: Citation; number: number; send: Send; canInspect: boolean; open: boolean; toggle: () => void;
  openDocument: (id: string) => void; claims: string[];
}) {
  return <li id={"evidence-note-" + number} className={"source-card lit" + (open ? " selected" : "")} tabIndex={-1}
    style={{ "--at": number } as React.CSSProperties}>
    <div className="source-reference">
      <span className="source-index" aria-hidden="true">{number}</span>
      <div><strong>{citation.document_name}</strong>
      <small>{label(citation.authority)}{citation.page_number ? " · Page " + citation.page_number : ""}</small></div>
    </div>
    {canInspect && <button type="button" className="text-button"
      aria-expanded={open} aria-controls={"source-" + number} onClick={toggle}>{open ? "Hide excerpt" : "View excerpt"}<ChevronDown size={14}/></button>}
    <div id={"source-" + number} className="fold" hidden={!open || !canInspect}>
      {open && canInspect && <SourceExcerpt chunk={citation.chunk_id} send={send} openDocument={openDocument} claims={claims}/>}
    </div>
  </li>;
}

function SectionPart({ source, part, send, canInspect, openDocument }: {
  source: { chunk_id: string; title: string }; part: number; send: Send; canInspect: boolean;
  openDocument: (id: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const id = "section-part-" + source.chunk_id;
  return <li>
    <button type="button" className="text-button" aria-expanded={open} aria-controls={id}
      onClick={() => setOpen(value => !value)} disabled={!canInspect}>
      {open ? "Hide" : "Read"} part {part}: {source.title}<ChevronDown size={14}/>
    </button>
    <div id={id} className="excerpt-fold" hidden={!open}>
      {open && <SourceExcerpt chunk={source.chunk_id} send={send} openDocument={openDocument}/>}
    </div>
  </li>;
}

function Scope({ completeness, send, canInspect, openDocument }: {
  completeness: Completeness; send: Send; canInspect: boolean; openDocument: (id: string) => void;
}) {
  if (completeness.status !== "partial") return null;
  return <div className="caveat partial-answer" role="note" aria-label="Partial answer" data-completeness="partial">
    <p><strong>Partial answer.</strong> {completeness.message?.replace(/^Partial answer\.\s*/, "")}</p>
    <details><summary>What was left out, and where to read it</summary>
      <ul>{completeness.omissions.map((omission, index) => <li key={index}>{omission.message}</li>)}</ul>
      {completeness.sources.length > 0 && <>
        <p className="muted">Full text of the matched section, from authorized evidence:</p>
        <ol className="section-parts">{completeness.sources.map((source, index) =>
          <SectionPart key={source.chunk_id} source={source} part={index + 1} send={send} canInspect={canInspect}
            openDocument={openDocument}/>)}</ol>
        {completeness.more_sources > 0 && <p className="muted">and {completeness.more_sources} more parts</p>}
      </>}
    </details>
  </div>;
}

/** Turn "Grants MR6: Grant Agreements §2 Minimum Requirement" into a follow-up that names "Grants MR6". */
function narrowed(question: string, candidate: string) {
  const title = candidate.split(" §")[0];
  const code = title.split(":")[0];
  const topic = /\d/.test(code) ? code : title;
  return question.replace(/[?\s]+$/, "") + " for " + topic + "?";
}

function Withheld({ governance, question, retry }: { governance: Governance; question: string; retry: (question: string) => void }) {
  const { clarification } = governance;
  if (!clarification) return null;
  return <div className="clarify" role="note" aria-label="Clarification needed">
    <p>{clarification.message}</p>
    <ul>{clarification.candidates.map((title, index) => <li key={title} style={{ "--at": index } as React.CSSProperties}>
      <button type="button" className="lit" onClick={() => retry(narrowed(question, title))}>{title}<ArrowRight size={15} aria-hidden="true"/></button></li>)}</ul>
    {clarification.more > 0 && <p className="muted">and {clarification.more} more</p>}
  </div>;
}

/** The beam drawn from a citation to its source while that source is open. */
function CitationThread({ origin, target }: { origin: HTMLElement | null; target: number | null }) {
  const path = useRef<SVGPathElement>(null);
  useLayoutEffect(() => {
    const card = target === null ? null : document.getElementById("evidence-note-" + target);
    if (!origin || !card) return;
    let frame = 0;
    const until = performance.now() + 900;
    const draw = () => {
      frame = 0;
      if (!origin.isConnected || !card.isConnected || !path.current) return;
      const a = origin.getBoundingClientRect(), b = card.getBoundingClientRect();
      const page = origin.closest(".reading")?.getBoundingClientRect();
      const list = card.closest(".sources")?.getBoundingClientRect();
      if (!page || !list) return;
      // Run in the space under the cited line, then cross only the gutter, so no words are struck through.
      const x1 = a.left + a.width / 2, y1 = a.bottom + 1, under = a.bottom + 6, edge = page.right - 12;
      const x2 = b.left, y2 = Math.min(Math.max(b.top + 34, list.top + 8), list.bottom - 8), mid = (edge + x2) / 2;
      path.current.setAttribute("d", `M${x1} ${y1}V${under - 3}Q${x1} ${under} ${x1 + 5} ${under}H${edge}C${mid} ${under} ${mid} ${y2} ${x2} ${y2}`);
      if (performance.now() < until) frame = requestAnimationFrame(draw);
    };
    const move = () => { if (!frame) frame = requestAnimationFrame(draw); };
    draw();
    // Captured, so scrolling inside the evidence column moves the line too.
    window.addEventListener("scroll", move, { passive: true, capture: true });
    window.addEventListener("resize", move);
    return () => { cancelAnimationFrame(frame); window.removeEventListener("scroll", move, { capture: true }); window.removeEventListener("resize", move); };
  }, [origin, target]);
  if (!origin || target === null) return null;
  return <svg className="citation-thread" aria-hidden="true"><path key={target} ref={path} pathLength={1}/></svg>;
}

function Release({ result, canInspect, visible, send, openDocument, retry }: {
  result: QueryResult; canInspect: boolean; visible: boolean; send: Send;
  openDocument: (id: string) => void; retry: (question: string) => void;
}) {
  const terminal = result.terminal;
  const governance = terminal.governance;
  const released = terminal.decision === "answer";
  const partial = released && governance.completeness?.status === "partial";
  const citations = released ? terminal.retrieval_metadata ?? [] : [];
  const [selected, setSelected] = useState<number | null>(null);
  const origin = useRef<HTMLButtonElement | null>(null);
  const lines = result.answer.split("\n").filter(Boolean);
  const claims = lines.filter(line => line.startsWith("- ")).map(line => line.slice(2).replace(/\s*\[Document [1-9]\d*\]/g, "").trim());

  function selectReference(event: MouseEvent<HTMLButtonElement>, number: number) {
    origin.current = event.currentTarget;
    setSelected(number);
    requestAnimationFrame(() => document.getElementById("evidence-note-" + number)?.focus({ preventScroll: window.innerWidth > 1100 }));
  }

  function toggleNote(number: number) {
    if (selected === number) {
      setSelected(null);
      origin.current?.focus();
      origin.current = null;
    } else {
      origin.current = null;
      setSelected(number);
    }
  }

  return <div className={"release " + terminal.decision + (citations.length ? " has-sources" : "")} onKeyDown={event => {
      if (event.key === "Escape" && selected !== null) toggleNote(selected);
    }}>
    <header className="release-head">
      <div className="release-meta" aria-live="polite">
        <span className={"verdict " + terminal.decision}>{terminal.decision.toUpperCase()}</span>
        {partial && <span className="verdict partial">PARTIAL</span>}
        <span>{execution(terminal)}</span>
        <span><Clock3 size={13} aria-hidden="true"/> {(result.duration / 1000).toFixed(2)} s elapsed</span>
      </div>
      <h2>{result.question}</h2>
    </header>
    <div className="reading">
      {(!released || terminal.reason_code !== "grounded_answer") && <p className="decision-reason">
        {decisionReasons[terminal.reason_code] ?? "The service recorded a release decision. See the inspector for details."}
      </p>}
      {released && governance.completeness && <Scope completeness={governance.completeness} send={send}
        canInspect={canInspect} openDocument={openDocument}/>}
      {released && <div className="answer" aria-label="Released answer">
        {lines.map((line, row) => {
          const bullet = line.startsWith("- ");
          const sourceNumbers = Array.from(line.matchAll(/\[Document ([1-9]\d*)\]/g), match => Number(match[1]));
          return <p key={row} className={bullet ? "claim" : "answer-line"} style={{ "--at": row } as React.CSSProperties}
            data-linked={selected !== null && sourceNumbers.includes(selected) ? "true" : undefined}>
            <span>{(bullet ? line.slice(2) : line).split(/(\[Document [1-9]\d*\])/g).map((part, index) => {
              const match = /^\[Document ([1-9]\d*)\]$/.exec(part);
              const number = match ? Number(match[1]) : 0;
              const source = citations[number - 1];
              return source ? <button key={index} className="citation" aria-controls={"evidence-note-" + number}
                aria-expanded={selected === number} aria-label={"Open source " + number + ": " + source.document_name}
                onClick={event => selectReference(event, number)}>{number}</button> : part;
            })}</span>
          </p>;
        })}
      </div>}
      <Withheld governance={governance} question={result.question} retry={retry}/>
      {governance.applicability && <div className="caveat" role="note" aria-label="Temporal applicability">
        <p>{governance.applicability.message}</p>
        {governance.applicability.sources.length > 0 && <details><summary>Publication dates</summary>
          <ul>{governance.applicability.sources.map(source => <li key={source.title}>{source.title}
            {source.publication_revision && <> · publication revision <time dateTime={source.publication_revision}>{source.publication_revision}</time></>}</li>)}</ul>
        </details>}
      </div>}
      {released && <p className="method">{governance.completeness?.status === "complete" && <span data-completeness="complete">{governance.completeness.message} </span>}
        {governance.verification_backend && <>{inference(governance.inference_backend)}, {label(governance.verification_backend)} verifier</>}
      </p>}
    </div>
    {citations.length > 0 && <aside className="sources" aria-labelledby="evidence-heading">
      <h3 id="evidence-heading"><FileText size={16} aria-hidden="true"/>Authorized evidence</h3>
      <ol>{citations.map((citation, index) => <SourceNote citation={citation} key={citation.chunk_id} number={index + 1}
        send={send} canInspect={canInspect} open={visible && selected === index + 1} claims={claims}
        toggle={() => toggleNote(index + 1)} openDocument={openDocument}/>)}</ol>
    </aside>}
    {visible && <CitationThread origin={origin.current} target={selected}/>}
  </div>;
}

const signedIn = stages.map(([id]) => id === "identity" ? "passed" : "idle");
/** Question ids stay unique across sessions in one tab, so a new session's first path is replayed too. */
let asked = 0;

export default function Assistant({ send, system, result, trail, onResult, onPending, inspect, catalogEpoch, visible, role, openDocument }: {
  send: Send; system: System | null; result: QueryResult | null; trail: QueryResult[]; onResult: (value: QueryResult | null) => void;
  onPending: (value: boolean) => void; inspect: (stage?: Stage) => void; catalogEpoch: number; visible: boolean; role: string;
  openDocument: (id: string) => void;
}) {
  const [question, setQuestion] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [error, setError] = useState("");
  const [pending, setPending] = useState("");
  const active = useRef<AbortController | null>(null);
  const input = useRef<HTMLTextAreaElement>(null);
  const dock = useRef<HTMLDivElement>(null);

  useEffect(() => {
    return () => active.current?.abort();
  }, []);

  const reset = useCallback(() => {
    active.current?.abort();
    active.current = null;
    setPending("");
    onPending(false);
    setError("");
  }, [onPending]);
  useEffect(reset, [catalogEpoch, reset]);

  useLayoutEffect(() => {
    const field = input.current;
    if (!field) return;
    field.style.height = "auto";
    field.style.height = Math.min(field.scrollHeight, 190) + "px";
  }, [question, visible]);

  const idle = !result && !pending && !error;
  useLayoutEffect(() => {
    // The page keeps this much room clear of the docked composer when it scrolls something into view.
    const root = document.documentElement, element = dock.current;
    if (!element || !visible || idle) return;
    const measure = () => root.style.setProperty("--dock-h", (getComputedStyle(element).position === "sticky" ? element.offsetHeight : 0) + "px");
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    window.addEventListener("resize", measure);
    return () => { observer.disconnect(); window.removeEventListener("resize", measure); root.style.removeProperty("--dock-h"); };
  }, [visible, idle]);

  function prepare(text: string) {
    setQuestion(text);
    requestAnimationFrame(() => { input.current?.focus(); input.current?.setSelectionRange(text.length, text.length); });
  }

  async function query(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const text = question.trim();
    if (!text || active.current || !system) return;
    const synthetic = Boolean(system.hosted_research && confirmed);
    if (synthetic && new TextEncoder().encode(text).length > 360) {
      setError("Hosted research accepts questions up to 360 UTF-8 bytes. Shorten the question or clear hosted consent.");
      return;
    }
    const ctrl = new AbortController();
    active.current = ctrl;
    const id = "q" + ++asked;
    const docked = morph(() => {
      setPending(text);
      onPending(true);
      setConfirmed(false);
      setError("");
      onResult(null);
    });
    const started = performance.now();
    try {
      const response = await send("/api/query", {
        method: "POST", signal: ctrl.signal,
        headers: {"Content-Type":"application/json", Accept:"text/event-stream", ...(synthetic ? {"X-Synthetic-Research":"confirmed"} : {})},
        body: JSON.stringify({question: text}),
      });
      if (!response.ok) await readJson(response);  // Throws the reason the server gave.
      const verified = await readQuery(response);
      const duration = performance.now() - started;
      await docked;
      if (!ctrl.signal.aborted) {
        onResult({ id, question: text, duration, ...verified });
        setQuestion("");
      }
    } catch (failure) {
      await docked;
      if (!ctrl.signal.aborted) setError(failure instanceof RequestError && failure.status === 429
        ? "The local query limit was reached. Wait a minute and try again."
        : failure instanceof RequestError && failure.message === "decision-release-unavailable"
        ? "The decision could not be recorded and confirmed, so nothing was released. Try again. If this continues, tell your administrator."
        : "The query did not complete. No answer was released. Try again.");
    } finally {
      if (active.current === ctrl) {
        active.current = null;
        setPending("");
        onPending(false);
      }
    }
  }

  const suggestions = system ? examples[system.corpus] ?? [] : [];

  return <div className="assistant" data-state={idle ? "idle" : pending ? "pending" : result ? "released" : "error"}>
    {idle && <div className="ask-hero">
      {visible && <Bench mode="idle" statuses={signedIn}/>}
      <h2>What do you need to know?</h2>
    </div>}
    {/* One region from question to decision, so its bench stays mounted and never restarts its travel. */}
    {(pending || result) && <section className="outcome" aria-label={pending ? "Query in progress" : "Query decision"}><div className="release-path">
      {visible && <Bench mode="strip" statuses={pending || !result ? signedIn : stageStatuses(result.terminal.governance)} pending={Boolean(pending)}
        replayKey={pending ? undefined : result?.id} onPick={pending ? undefined : inspect}/>}
      {pending || !result ? <p className="path-note" role="status"><span>Waiting for the release decision.</span> Stage outcomes arrive together, once the server has decided.</p> :
        <p className="path-note"><span>Recorded path.</span> {pathSummary(result.terminal.governance)}
          <button className="text-button" onClick={() => inspect()}>Inspect this decision <ArrowRight size={15}/></button></p>}
    </div>
    {pending && <div className="release pending">
      <header className="release-head"><div className="release-meta"><span className="verdict">AWAITING DECISION</span></div><h2>{pending}</h2></header>
      <div className="reading"><div className="placeholder-lines" aria-hidden="true"><i/><i/><i/></div></div>
    </div>}
    {result && !pending && <Release key={result.id} result={result} canInspect={Boolean(system?.catalog)}
      visible={visible} send={send} openDocument={openDocument} retry={prepare}/>}</section>}
    {error && <div className="notice alert" role="alert"><p>{error}</p></div>}
    <div className="dock" ref={dock}><section className="composer lit" aria-labelledby="ask-heading">
      <h2 id="ask-heading" className="sr-only">Ask a question</h2>
      {trail.length > 1 && !idle && <div className="trail" role="group" aria-label="Questions this session"><History size={14} aria-hidden="true"/>
        {trail.map((item, index) => <button type="button" key={item.id} data-decision={item.terminal.decision} disabled={Boolean(pending)}
          aria-current={item.id === result?.id || undefined} aria-label={"Question " + (index + 1) + ", " + item.terminal.decision + ": " + item.question}
          title={item.question} onClick={() => { void morph(() => onResult(item)); }}><i/></button>)}</div>}
      <form onSubmit={query}>
        <label className="sr-only" htmlFor="question">Your question</label>
        <textarea id="question" ref={input} rows={1} maxLength={4000} required value={question} aria-describedby="composer-note"
          onChange={event => setQuestion(event.target.value)}
          onKeyDown={event => {
            if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
              event.preventDefault();
              if (question.trim()) event.currentTarget.form?.requestSubmit();
            }
          }} placeholder={result ? "Ask another question" : "Ask about a policy, procedure or record"}/>
        {pending ? <button type="button" className="send stop" onClick={reset} aria-label="Cancel"><Square size={16} aria-hidden="true"/></button> :
          <button className="send" disabled={!question.trim() || !system} aria-label="Run governed query"><ArrowUp size={20} aria-hidden="true"/></button>}
      </form>
      {system?.hosted_research && <label className="checkbox">
        <input type="checkbox" checked={confirmed} onChange={event => setConfirmed(event.target.checked)}/>
        This question is synthetic and may be sent to the configured research providers.
      </label>}
      <p id="composer-note" className="composer-note">{label(role)} access, {system ? inference(system.configured_inference).toLowerCase() : "checking inference"}</p>
    </section></div>
    {idle && <div className="ask-foot">
      {suggestions.length > 0 && <ul className="suggestions" aria-label="Example questions">{suggestions.map((example, index) =>
        <li key={example} style={{ "--at": index } as React.CSSProperties}><button type="button" className="lit" onClick={() => prepare(example)}>{example}</button></li>)}</ul>}
      {system?.corpus.startsWith("alder-circuit") && <p className="muted">{corpusName(system.corpus)} is a fictional corpus.</p>}
      {system?.corpus.startsWith("ukgov-functional-standards") && <p className="muted">Authentic public documents reused under the Open Government Licence v3.0. Access classes are a simulated demonstration overlay, not the publisher&apos;s permission model.</p>}
    </div>}
  </div>;
}
