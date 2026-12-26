import type { Governance } from "./workspace";

/** Key, full name, bench label, and the timing key the server may report for the stage. */
export const stages = [
  ["identity", "Identity", "Identity", ""], ["authorization", "Authorization", "Access", ""],
  ["retrieval", "Scoped retrieval", "Retrieval", "retrieval"], ["assessment", "Evidence sufficiency", "Sufficiency", "assessment"],
  ["conflict", "Source validity and conflicts", "Conflicts", ""], ["generation", "Generation", "Drafting", "generation"],
  ["verification", "Material-claim verification", "Claims", "verification"], ["release", "Final release", "Release", ""],
] as const;

export type Stage = typeof stages[number][0];

/**
 * Where each plate stands on the bench. Sufficiency and conflicts share one position because the server records them
 * side by side: a query can fail one and pass the other.
 */
export const benchPositions = [
  { x: -1, half: 0 }, { x: -2 / 3, half: 0 }, { x: -1 / 3, half: 0 }, { x: 0, half: 1 }, { x: 0, half: -1 },
  { x: 1 / 3, half: 0 }, { x: 2 / 3, half: 0 }, { x: 1, half: 0 },
];

export function stageStatus(governance: Governance, stage: Stage) {
  if (stage === "assessment" && governance.evidence_status === "uncertain") return "uncertain";
  if (stage === "verification" && governance.verification_status === "uncertain") return "uncertain";
  return governance.lifecycle[stage] ?? "unavailable";
}

export function stageStatuses(governance: Governance) {
  return stages.map(([id]) => stageStatus(governance, id));
}

/** One sentence about the recorded path, using only the reported stage outcomes. */
export function pathSummary(governance: Governance) {
  const statuses = stageStatuses(governance);
  const first = statuses.findIndex(status => status !== "passed");
  if (first < 0) return "All eight recorded stages passed.";
  const skipped = statuses.filter(status => status === "skipped").length;
  const verb = { failed: "did not pass", uncertain: "was uncertain", skipped: "was skipped" }[statuses[first]] ?? "was not reported";
  return stages[first][1] + " " + verb + (skipped && statuses[first] !== "skipped" ? ", so " + skipped + " later " + (skipped === 1 ? "stage was" : "stages were") + " skipped." : ".");
}
