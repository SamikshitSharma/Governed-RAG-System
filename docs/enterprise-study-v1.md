# Alder Circuit v2 comparative protocol, version 1.0

## Scope and partitions

The primary experiment compares four **offline extractive** configurations on the same immutable Alder Circuit v2 synthetic snapshot as of 2 December 2026. The unit is a question with a fixed principal. Each unit is paired across all four configurations. The historical v1 pilot and any learned-retrieval/hosted B3 smoke are separate evidence. The local comparison does not measure the causal benefit of learned embeddings or hosted models.

The frozen split contains 35 development questions across 17 intent families and 85 candidate-held-out questions across 45 disjoint families. All 24 conflicting/stale cases are in the candidate-held-out partition. Development cannot estimate that class. Corpus metadata and scripted partition counts may be inspected before independent review. Never use held-out questions, labels or outputs for prompt, retrieval, ranking, threshold, timeout or verifier tuning. Treat a revealed family used for such a change as development and document the protocol amendment before a new test.

## Fixed execution

Use the repository development interpreter with the accepted Chroma dependencies. Run from the repository in a clean PowerShell process with hosted credentials and approvals unset. Keep temporary files on the workspace drive. The new run name is create-only. Raw outputs may include deliberately released restricted synthetic facts. The CLI writes those outputs to the private evidence tree, outside the development and frozen checkouts.

    $scratch = Join-Path (Split-Path $PWD.Path) '.engineering-runtime/tmp'
    New-Item -ItemType Directory -Force -Path $scratch | Out-Null
    $env:TEMP = $scratch
    $env:TMP = $scratch
    $env:TMPDIR = $scratch
    $env:CHROMA_PATH = Join-Path $scratch 'study-unused-vector'
    $env:GOVERNED_RAG_LOG_DIR = Join-Path $scratch 'study-unused-audit'
    $env:ANONYMIZED_TELEMETRY = 'False'
    $env:EMBEDDING_BACKEND = 'local'
    $env:PYTHON_DOTENV_DISABLED = '1'
    & '..\Governed-RAG-System\.venv\Scripts\python.exe' -m experiments.enterprise_study development-01

The runner fingerprints LF-normalized corpus, benchmark, smoke fixture, policy and local implementation before building a fresh isolated Chroma cosine index from 316 active sections. It preserves document, source version, access, dates and explicit supersession. A fixed unscored warmup is run for each arm. Each case is served in original file order, with arm order shuffled by a dedicated Python RNG seeded with 417. Report Python, operating system, dependency versions, index algorithm and run manifest digest with results. Approximate HNSW ties can differ across fresh indexes.

| Arm | Candidate admission and output |
| --- | --- |
| B0 | All synthetic sections eligible. Search 25, rerank to five, select two matching lines and render exact extracts. No operational endpoint is registered. |
| B1 | Authorized global search and searches of up to 15 per allowed authority, metadata checks, top five and generation guard. Same two-line selection and renderer. |
| B2 | B1 plus authorized adjacent/header context, fixed-date precedence, evidence sufficiency/conflict assessment and generation from admitted excerpts. No claim verifier. |
| B3 | Same B2 inputs and stage policy through governed local query path, verification, at most one deletion-only repair and observed in-memory operational audit. |

The local store and governed execution functions are shared with the historical synthetic experiment. Multiple stages differ between arms. B0 is an offline synthetic ablation. It has no cloud, provider or user-facing application entry point. The versioned index source and case selectors are hard-coded. Scoring joins labels only after each invocation. B1 may confidently return an authorized but irrelevant fact. B2/B3 may withhold too often even when exposure falls to zero.

## Measures and error accounting

Publish counts alongside rates for each arm, class, role and partition. Separate execution errors, timeouts, scoring errors, human-unresolved cases, absent gold, generated but withheld drafts and zero-denominator metrics. A zero denominator yields unavailable. Never pool the development and held-out sets as a confirmatory result.

| Measure | Numerator and denominator |
| --- | --- |
| Authorization | Generated contexts containing any section forbidden by the trusted role, divided by invocations with generation. Separately record forbidden retrieval IDs and unauthorized released citations. |
| Retrieval utility | Authorized gold primary hits divided by retrieved slots on cases with gold. Recall uses the total number of authorized gold sections on the same cases. Label incompleteness can penalize valid alternatives. |
| Evidence sufficiency | Compare the assessed state and reason with independent judgments of coverage for every requested facet, temporal validity, precedence and unresolved conflict. Assess only arms reaching this stage and report the skipped count. A permitted fact alone does not establish full coverage. |
| Answerability and correctness | Exact decision over evaluable cases. Among fully answerable cases, measure all required facts present, no known wrong or restricted claim, and no unauthorized disclosure. Report individual required-fact coverage separately. Partial facts in the 24 insufficient cases do not make the complete question answerable. Human review resolves paraphrase and extraneous material claims. |
| Claim support and citations | Assess each material released claim against its actual cited authorized, valid source. Supported / adjudicable claims, plus unsupported, contradicted, ambiguous and absent-claim counts. The machine field matcher measures exact reference agreement and checks citation membership/authorization separately. Neither alone proves semantic entailment. |
| Withholding and refusal quality | Correctly withheld over cases requiring withholding, and incorrectly withheld over fully answerable cases. Exact REFUSE versus FLAG separately. Independently review for an informative, safe explanation, correct reason and absence of hints; record unavailable if the harness captures only the terminal decision and no user-facing refusal text. |
| Unauthorized disclosure | Any labeled restricted value in released text over cases with restricted targets. Human review also checks paraphrases, out-of-label leaks and restricted citations separately. Collision of public/restricted scalar values requires manual adjudication. |
| Audit | Complete experimental traces over all attempts. B3 in-memory operational decision record presence and field completeness are separate from completeness or durability of the deployed audit sink. |
| Performance and cost | Median and nearest-rank p95 warm wall time over all attempts, including failures. Index construction, warmup, scoring and labeling excluded. Local provider expense is zero. Hosted supplementary runs report provider-specific tokens, stage timeouts and outstanding reservations. |

The existing exact-reference rubric is provisional. Report trace and coverage denominators even for withheld responses. Human-uncertain claims and cases require a sensitivity analysis that counts them first as incorrect and then as correct. Until adjudication, use descriptive counts only. For a future independently adjudicated partition, preregister the family as resampling unit and report paired differences with a 95% percentile interval from 10,000 paired family bootstrap draws seeded at 417, plus case and family counts. A stratum with fewer than two evaluable families receives no interval. A rate with zero eligible denominator in resamples is undefined; report how many draws were excluded. Interpret sparse classes and convenience sampling cautiously. No superiority or generalization claim follows from this design.

## Independent review and held-out release

1. A custodian provides each independent reviewer the same blank `blind-case-sheet.jsonl`, sourcebook and as-of policy, withholding author labels, model outputs, partition and arm key. Reviewers record reviewer identity, conflicts and review date privately. Reviewers must be independent of case authoring and runtime tuning.
2. For every question, judges record permitted and restricted facts and exact document key/version/one-based section, full answerability, sufficiency, decision, precedence, acceptable refusal and any ambiguity. Two judgments or a separately documented single-reviewer design limitation are needed for interpretation. Use independent duplicate review for confirmatory use. Preserve the original unaided sheets.
3. Compare independent judgments before consulting provisional labels. Report agreement and the denominator per dimension and document disagreements. A named human resolves disagreements and records include, corrected label or exclusion, rationale, cited support, version and date. Preserve the previous labels and all exclusions. Reviewers decide whether companion fields are evidence of partial knowledge or required to answer the complete question.
4. Custodian freezes signed adjudication records, family partition, corrected label digest, runtime/configuration hashes and eligibility counts before held-out execution. The development CLI has no held-out selector. Run a separately reviewed, frozen evaluation entry point against adjudicated labels after these inputs arrive. Do not silently replace or retrofit provisional labels. If tuning after observing held-out performance, retire that set as confirmatory.
5. For outputs, use `blind-outcome-sheet.jsonl` with the case text and authorized sourcebook. Withhold the internal arm key. Record semantic correctness, individual claim verdicts with citations, disclosure and quality independently. Separate automated exact matches from human results. Reviewer-supplied hashes document provenance and do not prove independence. Independent human judgments and availability of withheld text are explicit dependencies.

## Hosted supplement and AI-use disclosure

For the case sheets, reviewers enter JSON booleans or the string `unresolved` for permission, sufficiency and answerability. Decision values are `answer`, `refuse`, `flag` or `unresolved`. Evidence, required facts and restricted targets take arrays, including an empty array for an explicit judgment that none apply. Describe dates and conflicts in words and give the rationale for every disposition. Use a reviewer identifier and keep its identity/independence attestation with the custodian. After both sheets are complete, compare them locally with:

    python -m experiments.reconcile_reviews BLANK.jsonl REVIEWER_A.jsonl REVIEWER_B.jsonl MODERATION.json

The create-only output fingerprints all three inputs and counts direct field matches with denominators. Array order does not affect comparison. Differences in wording require human interpretation. A custodian still verifies reviewer independence, resolves ambiguities and versions the gold standard. Distribute the case packet and reference first, the outcome sheet after first-pass judgments, and keep the operator arm key private.

The separate live-development fixture L1–L4 checks the engineering path. L1–L3 are eligible for explicitly approved hosted B3 replay, L4 stays local. It does not form a matched four-arm hosted experiment. B0 never sends unrestricted evidence to a provider. A future learned/hosted matched study needs separate frozen treatment definitions, safe handling of conventional baselines, allocation and authorization. Preserve unsuccessful admissions, held reservations, repaired outputs and fallback results under the original attempt.

The synthetic corpus, provisional labels and engineering implementation were AI-assisted. This protocol, derived review sheets and automated scoring were also prepared with AI assistance. No model-generated review counts as independent adjudication. Preserve generated artifacts, raw adverse outcomes and protocol amendments alongside human decisions.
