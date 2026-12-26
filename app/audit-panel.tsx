"use client";

import { RotateCw } from "lucide-react";
import { useEffect, useState } from "react";
import { reducedMotion } from "./scene";
import { label, readJson } from "./workspace";
import type { Send } from "./workspace";

type AuditEntry = {
  seq: number; request_id: string; actor: string; role: string; action: string; result: string;
  document_id: string | null; version_id: string | null; previous_authority: string | null;
  resulting_authority: string | null; restricted_details: boolean; reason: string | null; at: number;
};

const day = (value: number) => new Date(value * 1000).toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long", year: "numeric" });
const clock = (value: number) => new Date(value * 1000).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit", second: "2-digit" });

export default function AuditPanel({ send }: { send: Send }) {
  const [entries, setEntries] = useState<AuditEntry[] | null>(null);
  const [revision, setRevision] = useState(0);
  const [result, setResult] = useState("");
  const [marked, setMarked] = useState<number | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    const ctrl = new AbortController();
    send("/api/catalog-audit", { signal: ctrl.signal }).then(readJson<{ events: AuditEntry[] }>)
      .then(data => { if (!ctrl.signal.aborted) { setEntries(data.events); setError(""); } })
      .catch(() => { if (!ctrl.signal.aborted) { setEntries(null); setError("The administrative audit is unavailable."); } });
    return () => ctrl.abort();
  }, [revision, send]);

  const shown = entries?.filter(entry => !result || entry.result === result) ?? [];
  const results = [...new Set(entries?.map(entry => entry.result))];
  const days = shown.reduce<{ name: string; entries: AuditEntry[] }[]>((groups, entry) => {
    const name = day(entry.at);
    if (groups.at(-1)?.name === name) groups.at(-1)!.entries.push(entry);
    else groups.push({ name, entries: [entry] });
    return groups;
  }, []);

  return <section className="audit" aria-labelledby="audit-heading">
    <header className="section-bar"><div><h2 id="audit-heading">Mutation records</h2>
      <p className="muted">Up to 100 recent administrative changes, newest first. Decisions on questions are listed below them.</p></div>
      <button className="button quiet" onClick={() => { setEntries(null); setError(""); setRevision(value => value + 1); }}><RotateCw size={15}/> Refresh</button></header>
    {entries && entries.length > 0 && <>
      <div className="audit-tape" aria-hidden="true">{[...entries].reverse().map((entry, index) =>
        <i key={entry.seq} data-result={entry.result} data-dim={Boolean(result && entry.result !== result) || undefined} data-marked={marked === entry.seq || undefined}
          style={{ "--at": index } as React.CSSProperties} onPointerEnter={() => setMarked(entry.seq)} onPointerLeave={() => setMarked(null)}
          onClick={() => document.getElementById("audit-" + entry.seq)?.scrollIntoView({ block: "center", behavior: reducedMotion() ? "auto" : "smooth" })}/>)}</div>
      <div className="chips" role="group" aria-label="Filter by result">
        <button type="button" aria-pressed={!result} onClick={() => setResult("")}>All <b>{entries.length}</b></button>
        {results.map(value => <button type="button" key={value} aria-pressed={result === value} onClick={() => setResult(value)}>
          {label(value)} <b>{entries.filter(entry => entry.result === value).length}</b></button>)}
      </div></>}
    {error && <p className="notice alert" role="alert">{error}</p>}
    {!entries && !error && <p role="status" className="loading-line">Loading mutation records…</p>}
    {entries && !entries.length && <p className="empty-state">No administrative changes have been recorded.</p>}
    {days.map(group => <section key={group.name} className="audit-day"><h3>{group.name}</h3>
      <ol>{group.entries.map(entry => <li key={entry.seq} id={"audit-" + entry.seq} data-result={entry.result} data-marked={marked === entry.seq || undefined}
        onPointerEnter={() => setMarked(entry.seq)} onPointerLeave={() => setMarked(null)}>
        <details><summary>
          <time dateTime={new Date(entry.at * 1000).toISOString()}>{clock(entry.at)}</time>
          <strong>{label(entry.action.replaceAll("-", " "))}</strong>
          <span className="audit-actor">{entry.actor} <small>{label(entry.role)}</small></span>
          <span className={"state " + (entry.result === "rejected" ? "failed" : "passed")}>{label(entry.result)}</span>
        </summary><dl className="facts">
          <div><dt>Transaction</dt><dd><code>{entry.request_id}</code></dd></div>
          {entry.document_id && <div><dt>Document</dt><dd><code>{entry.document_id}</code></dd></div>}
          {entry.version_id && <div><dt>Version</dt><dd><code>{entry.version_id}</code></dd></div>}
          {(entry.previous_authority || entry.resulting_authority) && <div><dt>Classification</dt>
            <dd>{entry.previous_authority ? label(entry.previous_authority) : entry.restricted_details ? "Not available" : "None"} to {
              entry.resulting_authority ? label(entry.resulting_authority) : entry.restricted_details ? "not available" : "none"}</dd></div>}
          {entry.restricted_details && <div><dt>Document details</dt>
            <dd><small>{entry.document_id ? "Some are not available to you" : "Not available to you"}</small></dd></div>}
          {entry.reason && <div><dt>Reason</dt><dd>{entry.reason}</dd></div>}
        </dl></details>
      </li>)}</ol></section>)}
    <DecisionRecords key={revision} send={send}/>
  </section>;
}

type Decision = {
  seq: number; query_id: string; event: "decided" | "invalidated"; at: number; actor: string; role: string;
  policy_version: string; configuration_version: string; generation: number; decision: "answer" | "refuse" | "flag";
  reason_code: string; evidence: string[]; restricted_evidence: number;
};
const outcomes = { answer: "Answer approved", refuse: "Refused", flag: "Flagged for review" };

function DecisionRecords({ send }: { send: Send }) {
  const [data, setData] = useState<{ decisions: Decision[]; limit: number; removed: number } | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    const ctrl = new AbortController();
    send("/api/decision-audit", { signal: ctrl.signal }).then(readJson<NonNullable<typeof data>>)
      .then(value => { if (!ctrl.signal.aborted) setData(value); })
      .catch(() => { if (!ctrl.signal.aborted) setError("The decision records are unavailable."); });
    return () => ctrl.abort();
  }, [send]);

  return <section className="audit-day" aria-labelledby="decisions-heading">
    <h2 id="decisions-heading">Decision records</h2>
    <p className="muted">Up to 100 recent decisions on questions, newest first. Each is saved before its response is sent, so it shows what was decided, not that it was received.
      {data && ` The newest ${data.limit.toLocaleString()} are kept${data.removed ? `, and ${data.removed.toLocaleString()} older ones have been removed` : ""}.`}</p>
    {error && <p className="notice alert" role="alert">{error}</p>}
    {!data && !error && <p role="status" className="loading-line">Loading decision records…</p>}
    {data && !data.decisions.length && <p className="empty-state">No decisions have been recorded.</p>}
    {data && data.decisions.length > 0 && <ol>{data.decisions.map(entry => <li key={entry.seq}><details><summary>
      <time dateTime={new Date(entry.at * 1000).toISOString()}>{clock(entry.at)}</time>
      <strong>{entry.event === "invalidated" ? "Withdrawn before release" : outcomes[entry.decision]}</strong>
      <span className="audit-actor">{entry.actor} <small>{label(entry.role)}</small></span>
      <span className={"state " + (entry.decision === "answer" ? "passed" : "failed")}>{label(entry.decision)}</span>
    </summary><dl className="facts">
      <div><dt>Date</dt><dd>{day(entry.at)}</dd></div>
      <div><dt>Query</dt><dd><code>{entry.query_id}</code></dd></div>
      <div><dt>Reason</dt><dd><code>{entry.reason_code}</code></dd></div>
      <div><dt>Catalog generation</dt><dd>{entry.generation}</dd></div>
      <div><dt>Policy and configuration</dt><dd><code>{entry.policy_version}</code><code>{entry.configuration_version}</code></dd></div>
      {(entry.evidence.length > 0 || entry.restricted_evidence > 0) && <div><dt>Evidence</dt><dd>
        {entry.evidence.map(id => <code key={id}>{id}</code>)}
        {entry.restricted_evidence > 0 && <small>{entry.restricted_evidence} not available to you</small>}</dd></div>}
    </dl></details></li>)}</ol>}
  </section>;
}
