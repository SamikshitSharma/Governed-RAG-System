import { ArrowLeft, ChevronDown, RotateCcw } from "lucide-react";
import { useEffect, useState } from "react";
import type { Governance, QueryResult } from "./workspace";
import { execution, inference, label } from "./workspace";
import { Bench, reducedMotion, StatusMark } from "./scene";
import { pathSummary, stages, stageStatus, stageStatuses, type Stage } from "./stages";

/** Measured stage times drawn to scale. The remainder is stated, not spread across stages. */
function Timing({ governance }: { governance: Governance }) {
  const { total } = governance.timings_ms;
  const parts = stages.flatMap(([, name, , key]) => key && typeof governance.timings_ms[key] === "number"
    ? [{ name, value: governance.timings_ms[key], key: key as string }] : []);
  if (!parts.length || !total) return null;
  const rest = total - parts.reduce((sum, part) => sum + part.value, 0);
  const rows = rest > 0.05 ? [...parts, { name: "Not attributed to a stage", value: rest, key: "rest" }] : parts;
  return <section className="slab lit timing" aria-labelledby="timing-heading">
    <header className="slab-head"><h2 id="timing-heading">Where the time went</h2><strong>{total.toFixed(1)} ms</strong></header>
    <div className="time-scale" aria-hidden="true">{rows.map(row => <i key={row.key} data-key={row.key} style={{ flexGrow: Math.max(row.value, 0) }}/>)}</div>
    <dl>{rows.map(row => <div key={row.key}><dt><i data-key={row.key} aria-hidden="true"/>{row.name === "Generation" ? "Draft generation" : row.name.replace(/^Material-c/, "C").replace(/^Scoped r/, "R").replace("Evidence s", "S")}</dt><dd>{row.value.toFixed(1)} ms</dd></div>)}</dl>
  </section>;
}

export default function Inspector({ result, pending, details, focusStage, returnToQuestion }: {
  result: QueryResult | null; pending: boolean; details: boolean; focusStage: Stage | null; returnToQuestion: () => void;
}) {
  const [selected, setSelected] = useState<Stage | null>(focusStage);
  const [replays, setReplays] = useState(0);
  function pick(stage: Stage) {
    setSelected(value => value === stage ? null : stage);
    document.getElementById("trace-stage-" + stage)?.scrollIntoView({ block: "nearest", behavior: reducedMotion() ? "auto" : "smooth" });
  }
  useEffect(() => {
    if (!focusStage || !result) return;
    const frame = requestAnimationFrame(() => document.getElementById("trace-stage-" + focusStage)?.focus({ preventScroll: true }));
    return () => cancelAnimationFrame(frame);
  }, [focusStage, result]);
  if (!result) return <div className="inspect-empty">
    <Bench mode="inspect"/>
    <p role="status">{pending ? "A question is being processed. Its stages appear here once the server records a decision." :
      "No decision to inspect yet. Ask a question and its recorded path appears on these plates."}</p>
    <button className="button primary" onClick={returnToQuestion}>{pending ? "Return to question" : "Ask a question"}</button>
  </div>;
  const terminal = result.terminal;
  const governance = terminal.governance;
  return <div className="inspect">
    <Bench mode="inspect" statuses={stageStatuses(governance)} replayKey={result.id + (replays ? "r" + replays : "")} selected={selected} onPick={pick}/>
    <div className="inspect-caption">
      <span className={"verdict " + terminal.decision}>{terminal.decision.toUpperCase()}</span>
      <div><h2>{result.question}</h2><p>{pathSummary(governance)}</p></div>
      <div className="button-row"><button className="button quiet" onClick={() => setReplays(value => value + 1)}><RotateCcw size={15}/> Replay recorded path</button>
        <button className="button quiet" onClick={returnToQuestion}><ArrowLeft size={15}/> Return to question</button></div>
    </div>
    <div className="inspect-columns">
      <section className="slab lit" aria-labelledby="lifecycle-heading">
        <h2 id="lifecycle-heading" className="slab-title">Query lifecycle</h2>
        <ol className="ledger">
          {stages.map(([id, name, , time]) => {
            const status = stageStatus(governance, id);
            const duration = details && time ? governance.timings_ms[time] : undefined;
            const displayTime = typeof duration === "number" ? duration.toFixed(1) + " ms" : null;
            const row = <><StatusMark status={status}/><strong>{name}</strong><span className="ledger-time">{displayTime}</span>
              <span className={"state " + status}>{label(status)}</span></>;
            return <li key={id} id={"trace-stage-" + id} tabIndex={-1} data-status={status} data-selected={id === selected || undefined}>
              {details ? <details open={id === selected}>
                <summary onClick={event => { event.preventDefault(); setSelected(value => value === id ? null : id); }}>{row}<ChevronDown size={15} aria-hidden="true"/></summary>
                <dl>
                  <div><dt>Stage key</dt><dd><code>{id}</code></dd></div>
                  <div><dt>Reported status</dt><dd>{label(governance.lifecycle[id] ?? "unavailable")}</dd></div>
                  <div><dt>Measured time</dt><dd>{displayTime ?? "No stage timing reported"}</dd></div>
                </dl>
              </details> : <div className="ledger-row">{row}</div>}
            </li>;
          })}
        </ol>
      </section>
      <div className="stack">
        {details && <Timing governance={governance}/>}
        <section className="slab lit" aria-labelledby="record-heading">
          <h2 id="record-heading" className="slab-title">Release record</h2>
          <dl className="facts">
            <div><dt>Execution</dt><dd>{execution(terminal)}</dd></div>
            <div><dt>Reason code</dt><dd><code>{terminal.reason_code}</code></dd></div>
            <div><dt>Sufficiency</dt><dd>{label(governance.evidence_status)}</dd></div>
            <div><dt>Conflict status</dt><dd>{label(governance.conflict_status)}</dd></div>
            <div><dt>Claim check</dt><dd>{label(governance.verification_status)}</dd></div>
            <div><dt>Elapsed in browser</dt><dd>{(result.duration / 1000).toFixed(2)} s</dd></div>
            {typeof governance.timings_ms.total === "number" && <div><dt>Measured backend time</dt><dd>{governance.timings_ms.total.toFixed(1)} ms</dd></div>}
          </dl>
        </section>
        {details && <section className="slab lit" aria-labelledby="configuration-heading">
          <h2 id="configuration-heading" className="slab-title">Execution configuration</h2>
          <dl className="facts">
            <div><dt>Inference</dt><dd>{inference(governance.inference_backend)}</dd></div>
            <div><dt>Verifier</dt><dd>{governance.verification_backend ?? "Not run"}</dd></div>
            <div><dt>Representation</dt><dd>{governance.embedding_model ?? "Unavailable"}</dd></div>
            {governance.configuration_version && <div><dt>Pipeline version</dt><dd>{governance.configuration_version}</dd></div>}
            {governance.fallback_reason && <div><dt>Fallback reason</dt><dd><code>{governance.fallback_reason}</code></dd></div>}
          </dl>
        </section>}
      </div>
    </div>
  </div>;
}
