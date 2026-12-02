import { Check, Circle, LockKeyhole, Minus, X } from "lucide-react";
import type { QueryResult } from "./workspace";
import { inference, label } from "./workspace";

const stages = [
  ["identity", "Identity validation"], ["authorization", "Authorization enforcement"],
  ["retrieval", "Authorized retrieval"], ["assessment", "Evidence sufficiency"],
  ["conflict", "Source validity and conflicts"], ["generation", "Generation"],
  ["verification", "Material-claim verification"], ["release", "Governed release"],
];

export default function Inspector({ result, progress, pending }: {
  result: QueryResult | null; progress: Record<string, string>; pending: boolean;
}) {
  const governance = result?.terminal.governance;
  const state = governance?.lifecycle ?? progress;
  return <section className="panel inspector">
    <div className="eyebrow"><LockKeyhole size={16}/> QUERY LIFECYCLE</div>
    <h2>Governance inspector</h2>
    <p className="muted">{result ? "Final decision: " + result.terminal.decision.toUpperCase() : pending ? "Waiting for backend stage results." : "Submit a query to populate the lifecycle."}</p>
    <ol className="timeline">
      {stages.map(([id, name]) => {
        const status = state[id] ?? (pending ? "unavailable" : "not_run");
        const Icon = status === "passed" ? Check : status === "failed" ? X : status === "skipped" ? Minus : Circle;
        return <li key={id}><span className={"stage-icon " + status}><Icon size={16}/></span><strong>{name}</strong><span className={"pill " + status}>{label(status)}</span></li>;
      })}
    </ol>
    {governance && <div className="detail-grid">
      <div><span>Evidence</span><strong>{label(governance.evidence_status)}</strong></div>
      <div><span>Conflict</span><strong>{label(governance.conflict_status)}</strong></div>
      <div><span>Verification</span><strong>{label(governance.verification_status)}</strong></div>
      <div><span>Inference used</span><strong>{inference(governance.inference_backend)}</strong></div>
      {governance.verification_backend && <div><span>Verifier used</span><strong>{governance.verification_backend}</strong></div>}
      {governance.embedding_model && <div><span>Embedding model</span><strong>{governance.embedding_model}</strong></div>}
      {governance.fallback_reason && <div><span>Fallback</span><strong>Local extractive path</strong></div>}
    </div>}
  </section>;
}
