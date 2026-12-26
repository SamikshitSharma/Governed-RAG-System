# Evidence governance and release

The authenticated query path uses the full B3 policy. B0 and B1 have no application switch. Future synthetic experiments can reuse authorized retrieval, the EvidenceAssessor and ClaimVerifier interfaces, and the terminal decision contract. The assessment and verification results use strict runtime validation. A future provider needs a separate integration and consistent evaluation boundaries.

## Supported local evidence

- The assessor covers all requested facets in supported declarative questions. It accepts an explicit field value, a complete passage under a matching subject heading, or a procedural assertion with a subject and a procedure cue. A placeholder or a merely topical mention is insufficient. Explicit quarter qualifiers require a source scope or header containing the quarter. Explicit requests for current information require a declared effective start.
- Retrieved evidence contains only the authorized hits and their authorized document headers and immediate neighbors. The assessor never searches hidden or unauthorized documents to settle a dispute. Coverage can be incomplete when documents are fragmented or relevant material falls outside the retrieved context.
- The assessor carries covered and required facets, evidence IDs, provenance and validity records, conflict status, and a reason code. Status is sufficient, insufficient, or uncertain. Existing trust, retrieval and aggregate faithfulness values are diagnostic.

## Source metadata

Store optional governance fields as scalar metadata alongside a chunk. The legacy access authority and allowed_roles fields keep their existing meanings.

| Field | Meaning |
|---|---|
| evidence_authority | Declared evidentiary source label. It does not change access or rank a source automatically. |
| evidence_scope | Common subject or period for comparing a record and applying a version rule. |
| evidence_series | Stable identifier for revisions of the same source. |
| governance_version | Explicit version, distinct from a legacy ingestion default. |
| supersedes_version | Version replaced by this currently effective source in the same series and scope. |
| effective_from, effective_until | Inclusive start and exclusive end in YYYY-MM-DD. |

An absent start is recorded as unknown validity. Missing provenance metadata does not invent dates, authority, or precedence. The prototype does not parse all dates or versions stated in legacy prose. Explicitly invalid, inactive, or superseded sources cannot supply a released claim. A valid applicable direct supersession can remove an older version. Ambiguous or cyclic precedence cannot settle a conflict.

Conflict detection covers differing recognized scalar quantities, explicit units, and binary values for the same requested field. Incompatible or ambiguous scopes are conservatively withheld when the visible values differ. Unknown units are not converted. Prose, narrative contradictions, clause exceptions, implicit conditions, and general semantics are outside the conflict detector's supported scope.

## Claim verification and release

The generator receives only selected source excerpts. Each proposed bullet is checked as a claim or an indivisible source excerpt. A retained compound excerpt is checked in full against its source without inferring independent support for new wording. The verifier validates each citation and the complete citation list, checks exact source text with whitespace and list-marker normalization, and recognizes some altered numbers, units and direct negations. It reports supported, contradicted, unestablished, or uncertain claims. Unsupported paraphrases and approximations are withheld. This is an extractive check with limited deterministic comparisons.

One deletion-only repair may remove an unsupported extra bullet when the remaining bullets cover all mandatory facets. The entire repaired draft is reverified. A fabricated citation, recognized contradiction, or unresolved conflict cannot be repaired by deletion. The application checks the structured result, approved evidence, and complete serialized answer before release. Only an ANSWER streams answer text. REFUSE and FLAG send a safe reason and governance statuses. The local audit records stage status, timings and released evidence IDs without retaining the draft or query.

Use the existing authenticated smoke and regression commands documented in the README. Conflict test fixtures belong in an isolated synthetic vector store. Operation 04 can layer evaluation over these interfaces while preserving the authorization boundary, collecting per-stage decisions under a common schema, and keeping B0 entirely inside the synthetic experiment.