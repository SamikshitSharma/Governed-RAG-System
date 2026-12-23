export type System = {
  profile?: string;
  configured_vector_store?: string;
  vector_store: string;
  corpus: string;
  configured_inference: string;
  provider_status?: string;
  learned_index?: string | null;
  local_fallback?: string;
  catalog?: boolean;
  catalog_generation?: number;
  mutation_audit_access?: boolean;
  history_access?: boolean;
  inspect_details?: boolean;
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
  configuration_version?: string;
  prompt_version?: string;
  embedding_dimensions?: number;
  risk_basis?: string;
  repair_attempts?: number;
  catalog_generation?: number;
  fallback_reason?: string | null;
  lifecycle: Record<string, string>;
  timings_ms: Record<string, number>;
  /** Public-corpus only: how the date of the cited or matching publication bears on applicability. */
  applicability?: { kind: string; message: string; sources: { title: string; publication_revision: string | null }[] } | null;
  /** Public-corpus only: the authorized sections that matched an ambiguous request. */
  clarification?: { kind: string; message: string; candidates: string[]; more: number } | null;
  /** The answer's scope, set by trusted server code after release. See Completeness. */
  completeness?: Completeness;
};
/** Source provenance separated from the current governance classification (server-derived, presentation only). */
export type ProvenanceDetail = {
  origin: "authentic_public" | "curated_synthetic" | "operator_local" | "unrecognised";
  source: string; publication_access_class: string | null; classification: string;
  classification_changed: boolean | null;
};
export type CompletenessStatus =
  | "complete" | "partial" | "clarification_required" | "review_required" | "refused" | "not_assessed";
export type Omission = {
  facet: string | null; section: string | null; reason: string; message: string;
  list_items?: number; list_items_counted_to_end?: boolean;
};
/**
 * "complete": the answer includes the whole text of the matched section. "partial": supported, but part of the
 * matched section is omitted (see omissions). "not_assessed": the corpus makes no completeness claim.
 * Withheld decisions report whether rephrasing can resolve them.
 */
export type Completeness = {
  status: CompletenessStatus; basis: string | null; message: string | null; omissions: Omission[];
  sources: { chunk_id: string; title: string }[]; more_sources: number;
};
export type Terminal = {
  decision: "answer" | "refuse" | "flag";
  reason_code: string;
  reason?: string;
  retrieval_metadata?: Citation[];
  governance: Governance;
};
export type QueryResult = { id: string; question: string; answer: string; terminal: Terminal; duration: number };
export type Send = (path: string, init?: RequestInit) => Promise<Response>;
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
  integration?: {
    matrices: { operation: string; title: string; matches: number; cases: number }[];
    benchmark: { cases: number; partitions: Record<string, number>; intent_families: number; executed: boolean; independent_review: boolean };
    provenance: { source: string; sha256: string }[];
  } | null;
};

export function label(value: string) {
  return value.replaceAll("_", " ").replace(/^./, character => character.toUpperCase());
}

export function corpusName(value: string) {
  if (value.startsWith("alder-circuit-enterprise")) return "Alder Circuit enterprise";
  if (value.startsWith("alder-circuit")) return "Alder Circuit";
  if (value === "ukgov-functional-standards-public-v1") return "UK Government Functional Standards (GOV.UK, OGL v3.0)";
  return value === "original-synthetic" ? "Original synthetic corpus" : value;
}

export function execution(terminal: Terminal) {
  const g = terminal.governance;
  const local = g.verification_backend === "local-exact" || inference(g.inference_backend) === "Local extractive";
  const fallback = g.fallback_reason && !["hosted-request-not-admitted", "question-outside-approved-synthetic-fixture"].includes(g.fallback_reason);
  if (terminal.decision !== "answer") return fallback ? "Withheld after local fallback" : "Withheld";
  if (local) return fallback ? "Local fallback · verified" : "Local · verified";
  if (g.inference_backend && g.verification_backend && g.verification_status === "verified") return "Hosted · verified";
  return "Released by the server";
}

export class RequestError extends Error {
  constructor(readonly status: number, message: string) { super(message); }
}

export async function readJson<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const info = await response.json().catch(() => ({}));
    throw new RequestError(response.status, typeof info.detail === "string" ? info.detail : "Request rejected.");
  }
  return response.json();
}

export function inference(value: string | null | undefined) {
  if (!value) return "Not run";
  return value.startsWith("extractive") || value === "local-extractive" ? "Local extractive" : value;
}

export const decisionReasons: Record<string, string> = {
  grounded_answer: "The server verified this answer against authorized evidence.",
  insufficient_evidence: "The available evidence did not cover all required parts of the question.",
  authorization_denied: "The query did not pass the authorization boundary.",
  material_conflict: "The authorized sources disagree and no applicable precedence resolved the conflict.",
  assessment_uncertain: "The evidence could not be assessed confidently within the supported scope.",
  verification_uncertain: "The proposed answer could not be verified against the approved excerpts.",
  invalid_citation: "The proposed answer contained an invalid or missing citation.",
  contradicted_claim: "A proposed claim conflicted with its cited source.",
  unsupported_claim: "The proposed answer contained a claim without sufficient source support.",
  claim_coverage_missing: "The proposed answer did not cover all required claims.",
  "query-snapshot-invalidated": "Access or the active catalog changed. Submit the question again.",
};

export async function readQuery(response: Response) {
  if (!response.body) throw new Error("The backend did not return a stream.");
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  const chunks: string[] = [];
  let terminal: Terminal | undefined;
  let pending = "";
  const line = (value: string) => {
    if (!value.startsWith("data:")) return;
    const event = JSON.parse(value.slice(5).trim());
    if (event.type === "chunk" && !terminal && typeof event.content === "string") chunks.push(event.content);
    if (event.type === "error") throw new Error("The backend could not complete the query.");
    if (["complete", "refusal", "flag"].includes(event.type)) {
      if (terminal || !event.governance ||
          !["answer", "refuse", "flag"].includes(event.decision) ||
          (event.decision === "answer") !== (event.type === "complete")) {
        throw new Error("Invalid release decision.");
      }
      terminal = event;
    }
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
  if (!terminal || (terminal.decision === "answer" && !chunks.length)) {
    throw new Error("The query ended before a complete release decision was received.");
  }
  return { terminal, answer: terminal.decision === "answer" ? chunks.join("\n\n") : "" };
}

const origins: Record<ProvenanceDetail["origin"], string> = {
  authentic_public: "Authentic public source",
  curated_synthetic: "Curated synthetic source",
  operator_local: "Operator-supplied local source",
  unrecognised: "Recorded provenance",
};

export function originName(detail: ProvenanceDetail) {
  return origins[detail.origin];
}

/** How the current classification relates to the source, without implying the publisher assigned it. */
export function classificationBasis(detail: ProvenanceDetail) {
  if (detail.origin !== "authentic_public") return null;
  return detail.classification_changed
    ? `Changed by operator reclassification from the publication overlay class ${label(detail.publication_access_class ?? "")}.`
    : "Simulated demonstration overlay assigned at publication, not the publisher's permission model.";
}
