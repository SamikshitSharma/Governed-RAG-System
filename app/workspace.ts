export type System = {
  vector_store: string;
  corpus: string;
  configured_inference: string;
  provider_status?: string;
  catalog?: boolean;
  catalog_generation?: number;
  mutation_audit_access?: boolean;
  hosted_research?: boolean;
  research_access: boolean;
  admin: boolean;
};

export type Citation = { chunk_id: string; document_name: string; authority: string; page_number?: number };
export type Governance = {
  evidence_status: string;
  conflict_status: string;
  verification_status: string;
  inference_backend: string | null;
  verification_backend?: string | null;
  embedding_model?: string;
  fallback_reason?: string | null;
  lifecycle: Record<string, string>;
  timings_ms: Record<string, number>;
};
export type Terminal = {
  decision: "answer" | "refuse" | "flag";
  reason_code: string;
  reason?: string;
  retrieval_metadata?: Citation[];
  governance: Governance;
};
export type QueryResult = { question: string; answer: string; terminal: Terminal };
export type Metric = { numerator: number; denominator: number };
export type Research = {
  versions: { corpus_version: string; pilot_version: string; annotation_status: string };
  provenance: { source: string; sha256: string };
  documents: number;
  cases: number;
  definitions: Record<string, string>;
  results: Record<string, {
    attempted: number;
    completed: number;
    failures: number;
    metrics: Record<string, Metric>;
    latency: { sample_count: number; median: number | null; p95_nearest_rank: number | null };
  }>;
  repeat: { rows_per_run: number; semantic_rows_matching: number; decision_matches: number; released_answer_matches: number };
  faults: { configuration: string; fault: string; decision: string; repairs: number }[];
  natural_parity: string;
  mismatch: { label: string; expected: string; observed: string };
};

export function label(value: string) {
  return value.replaceAll("_", " ").replace(/^./, (character) => character.toUpperCase());
}

export function inference(value: string | null | undefined) {
  if (!value) return "Not run";
  return value.startsWith("extractive") || value === "local-extractive" ? "Local extractive" : value;
}

export const decisionReasons: Record<string, string> = {
  grounded_answer: "Every released excerpt was checked against authorized source evidence.",
  insufficient_evidence: "The available evidence did not cover all required parts of the question.",
  authorization_denied: "The query did not pass the authorization boundary.",
  material_conflict: "The authorized sources disagree and no applicable precedence resolved the conflict.",
  assessment_uncertain: "The evidence could not be assessed confidently within the supported scope.",
  verification_uncertain: "The proposed answer could not be verified against the approved excerpts.",
  invalid_citation: "The proposed answer contained an invalid or missing citation.",
  contradicted_claim: "A proposed claim conflicted with its cited source.",
  unsupported_claim: "The proposed answer contained a claim without sufficient source support.",
  claim_coverage_missing: "The proposed answer did not cover all required claims.",
};

export async function readQuery(response: Response, progress: (lifecycle: Record<string, string>) => void) {
  if (!response.body) throw new Error("The backend did not return a stream.");
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  const chunks: string[] = [];
  let terminal: Terminal | undefined;
  let pending = "";
  const line = (value: string) => {
    if (!value.startsWith("data:")) return;
    const event = JSON.parse(value.slice(5).trim());
    if (event.type === "status") progress(event.lifecycle ?? {});
    if (event.type === "chunk") chunks.push(event.content);
    if (event.type === "error") throw new Error("The backend could not complete the query.");
    if (["complete", "refusal", "flag"].includes(event.type)) terminal = event;
  };
  try {
    for (;;) {
      const next = await reader.read();
      if (next.done) break;
      pending += next.value;
      const lines = pending.split("\n");
      pending = lines.pop() ?? "";
      lines.forEach(line);
    }
    if (pending) line(pending);
  } finally {
    await reader.cancel().catch(() => undefined);
    reader.releaseLock();
  }
  if (!terminal) throw new Error("The query ended before a release decision was received.");
  return { terminal, answer: terminal.decision === "answer" ? chunks.join("\n\n") : "" };
}
