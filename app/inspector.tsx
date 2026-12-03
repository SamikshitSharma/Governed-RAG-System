import { Check, ChevronDown, Circle, Clock3, Minus, X } from "lucide-react";
import type { QueryResult } from "./workspace";
import { execution, inference, label } from "./workspace";

const stages = [
  ["identity", "Identity", ""], ["authorization", "Authorization", ""], ["retrieval", "Scoped retrieval", "retrieval"],
  ["assessment", "Evidence sufficiency", "assessment"], ["conflict", "Source validity and conflicts", ""],
  ["generation", "Generation", "generation"], ["verification", "Material-claim verification", "verification"], ["release", "Final release", ""],
] as const;

export default function Inspector({ result, pending, details }: { result: QueryResult | null; pending: boolean; details: boolean }) {
  if (!result) return <section className="surface inspector"><h2>Query lifecycle</h2>
    <p role="status" className="muted">{pending ? "A query is processing. Stage outcomes will be available once the server records its decision." :
      "Run a query in the Knowledge Assistant to see its recorded lifecycle."}</p></section>;
  const terminal = result.terminal;
  const governance = terminal.governance;
  return <div className="inspector-grid">
    <section className="surface inspector" aria-labelledby="lifecycle-heading">
      <div className="section-heading"><h2 id="lifecycle-heading">Query lifecycle</h2><span className={"badge " + terminal.decision}>{terminal.decision.toUpperCase()}</span></div>
      <p className="query-caption">{result.question}</p>
      <ol className="timeline">
        {stages.map(([id, name, time], index) => {
          const status = id === "assessment" && governance.evidence_status === "uncertain" ? "uncertain" :
            id === "verification" && governance.verification_status === "uncertain" ? "uncertain" :
            governance.lifecycle[id] ?? "unavailable";
          const Icon = status === "passed" ? Check : status === "failed" ? X : status === "skipped" ? Minus : Circle;
          const duration = details && time ? governance.timings_ms[time] : undefined;
          const displayTime = typeof duration === "number" ? duration.toFixed(1) + " ms" : null;
          const row = <><strong>{name}</strong><span className="stage-duration technical">{displayTime}</span>
            <span className={"badge " + status}><Icon size={14}/>{label(status)}</span></>;
          return <li key={id}>
            <span className="stage-number technical">{String(index + 1).padStart(2,"0")}</span>
            {details ? <details className="stage-detail">
              <summary>{row}<ChevronDown size={14} aria-hidden="true"/></summary>
              <dl>
                <dt>Stage key</dt><dd><code>{id}</code></dd>
                <dt>Reported status</dt><dd>{label(governance.lifecycle[id] ?? "unavailable")}</dd>
                <dt>Measured time</dt><dd className="technical">{displayTime ?? "No stage timing reported"}</dd>
              </dl>
            </details> : <div className="stage-detail public-stage">{row}</div>}
          </li>;
        })}
      </ol>
    </section>
    <div className="stack">
      <section className="surface context">
        <h2>Release record</h2>
        <dl><dt>Execution</dt><dd>{execution(terminal)}</dd>
          <dt>Reason code</dt><dd><code>{terminal.reason_code}</code></dd>
          <dt>Evidence sufficiency</dt><dd>{label(governance.evidence_status)}</dd>
          <dt>Conflict status</dt><dd>{label(governance.conflict_status)}</dd>
          <dt>Claim verification</dt><dd>{label(governance.verification_status)}</dd>
          <dt>Elapsed in browser</dt><dd><Clock3 size={15}/> {(result.duration / 1000).toFixed(2)} s</dd>
          {typeof governance.timings_ms.total === "number" && <><dt>Measured backend time</dt><dd>{governance.timings_ms.total.toFixed(1)} ms</dd></>}
        </dl>
      </section>
      {details && <section className="surface context">
        <h2>Execution configuration</h2>
        <dl><dt>Inference</dt><dd>{inference(governance.inference_backend)}</dd>
          <dt>Verifier</dt><dd>{governance.verification_backend ?? "Not run"}</dd>
          <dt>Representation</dt><dd>{governance.embedding_model ?? "Unavailable"}</dd>
          {governance.configuration_version && <><dt>Pipeline version</dt><dd>{governance.configuration_version}</dd></>}
          {governance.fallback_reason && <><dt>Fallback reason</dt><dd><code>{governance.fallback_reason}</code></dd></>}
        </dl>
      </section>}
    </div>
  </div>;
}
