import { ArrowUpRight, Check, Circle, Minus, X } from "lucide-react";
import type { Governance } from "./workspace";
import { label } from "./workspace";

export const stages = [
  ["identity", "Identity", ""], ["authorization", "Authorization", ""],
  ["retrieval", "Scoped retrieval", "retrieval"], ["assessment", "Evidence sufficiency", "assessment"],
  ["conflict", "Source validity and conflicts", ""], ["generation", "Generation", "generation"],
  ["verification", "Material-claim verification", "verification"], ["release", "Final release", ""],
] as const;

export type Stage = typeof stages[number][0];

export function stageStatus(governance: Governance, stage: Stage) {
  if (stage === "assessment" && governance.evidence_status === "uncertain") return "uncertain";
  if (stage === "verification" && governance.verification_status === "uncertain") return "uncertain";
  return governance.lifecycle[stage] ?? "unavailable";
}

const preview = [
  ["authorization", "Authorization"], ["retrieval", "Scoped retrieval"],
  ["assessment", "Evidence sufficiency"], ["verification", "Claim verification"], ["release", "Final release"],
] as const;

export default function EvidencePath({ governance, inspect }: {governance?: Governance; inspect: (stage: Stage) => void}) {
  return <section className="evidence-path" aria-labelledby="evidence-path-heading">
    <h2 id="evidence-path-heading">Evidence path</h2>
    {!governance && <p>Stage outcomes appear after a query completes.</p>}
    <ol>
      {preview.map(([stage,name]) => {
        const status = governance ? stageStatus(governance, stage) : "idle";
        const Symbol = status === "passed" ? Check : status === "failed" ? X : status === "skipped" ? Minus : Circle;
        return <li key={stage} data-status={status}>
          <span className="path-node"><Symbol size={12} aria-hidden="true"/></span>
          {governance ? <button type="button" onClick={() => inspect(stage)} aria-label={"Inspect " + name}>
            <span>{name}</span><small>{label(status)}</small><ArrowUpRight size={14} aria-hidden="true"/>
          </button> : <span className="path-label">{name}</span>}
        </li>;
      })}
    </ol>
  </section>;
}
