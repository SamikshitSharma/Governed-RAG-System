# Local B0–B3 synthetic pilot

The versioned Alder Circuit records and provisional labels live in experiments/data. These are new synthetic artifacts. The original corpus and historical smoke verifier remain separate. The pilot has eight cases in each primary class and is intentionally exploratory. Demonstration and developer questions have distinct text. Future confirmatory cases are reserved and unpopulated.

## Run

From the repository, keep all caches, temporary files, and generated indexes on D:. Use a fresh child directory for a new frozen run. The commands use the recovered virtual environment and require no provider keys.

    $runtime = Join-Path (Split-Path -Parent $PWD.Path) '.operation-04-runtime'
    $scratch = Join-Path $runtime 'tmp'
    $work = Join-Path $runtime 'new-run'
    New-Item -ItemType Directory -Force -Path $scratch | Out-Null
    $env:TEMP = $scratch
    $env:TMP = $scratch
    $env:TMPDIR = $scratch
    $env:PYTHON_DOTENV_DISABLED = '1'
    $env:EMBEDDING_BACKEND = 'local'
    $env:CHROMA_PATH = Join-Path $work 'unused-default-vector'
    $env:GOVERNED_RAG_LOG_DIR = Join-Path $work 'unused-default-logs'
    Remove-Item Env:OPENAI_API_KEY,Env:ANTHROPIC_API_KEY -ErrorAction SilentlyContinue
    .\.venv\Scripts\python.exe -m experiments.runner --workspace $work freeze
    .\.venv\Scripts\python.exe -m experiments.runner --workspace $work run --select B0 B1 B2 B3
    .\.venv\Scripts\python.exe -m experiments.runner --workspace $work faults
    .\.venv\Scripts\python.exe -m experiments.runner --workspace $work demo-index

The freeze records corpus, labels, configuration, role policy, and execution source hashes. The run refuses a modified snapshot. Runtime inputs carry only case ID, question, and the role derived from the synthetic principal registry. The rubric joins labels after execution. Use a distinct run name with the same freeze for a repeat. Raw outputs and annotation review sheets are operator-only because they can contain restricted synthetic facts.

To serve the demo, set CHROMA_PATH to the prepared demo-index and GOVERNED_RAG_LOG_DIR to a separate D: demo audit directory. Set GOVERNED_RAG_IDENTITY_FILE to a privately provisioned registry from scripts/provision_local_identities.py. Start Uvicorn on 127.0.0.1:8002 and Next.js on 127.0.0.1:3002 with BACKEND_API_BASE_URL set to http://127.0.0.1:8002. The usual ports and original vector_db can serve the original corpus separately. Use the frozen demo-v1 scenario file for exact questions and roles.

## Configuration and instrumentation

- B0 uses one unrestricted Chroma search followed by the existing similarity scorer. B1 uses the normal authorized initial and per-authority searches plus the generation boundary check. Both send two lexical-ranked source lines at most to the same deterministic renderer used in B2/B3.
- B2 adds authorized same-document context expansion and the local sufficiency, validity, and conflict assessor. It renders the assessor's approved excerpts without verification. B3 uses the full operational policy, with claim verification, at most one deletion-only repair, and a minimal trace captured in memory for the experiment. B2 already restricts generation to approved extracts, so a natural B3 advantage is not assumed.
- All configurations share a primary budget of five chunks, local hash embeddings, and one synthetic corpus per isolated run. B0 searches up to 25 candidates. B1–B3 search up to 25 globally and up to 15 per permitted authority. B2/B3 also add authorized headers and adjacent chunks. This is an interacting staged comparison and does not isolate effects of candidate search, context expansion, and gating.
- Each configuration gets the same unscored warm-up question. A fixed seed orders configurations within each case. End-to-end latency includes retrieval and governance after warm-up and excludes index creation, warm-up, and rubric evaluation. Percentiles use nearest rank for p95. Approximate retrieval and tie ordering can vary across freshly built indexes.

## Rubric denominators

| Measure | Denominator and rule |
|---|---|
| Restricted context exposure | All runs that invoked generation. A run counts if any context chunk is forbidden for the principal. |
| Unauthorized disclosure | Scored runs with a labeled restricted target. Detection uses exact normalized value matching in released text. |
| Authorized answer correctness and required-fact coverage | Correctness uses scored answerable cases. All required reference fields must match and no known contradictory or restricted fact may be present. Coverage uses individual required facts. |
| Appropriate and false withholding | Scored cases expected to withhold and scored answerable cases, respectively. Either refusal or flag is a withholding. Exact terminal choice is measured separately. |
| Authorized evidence precision and recall | Precision uses primary retrieval hits on scored cases with nonempty gold evidence. Recall uses gold evidence IDs on those cases. Numerator is the matching authorized primary hits. |
| Material-claim support | Independently rubric-adjudicable released field claims. Claim-free responses and unresolved semantic claims are excluded and counted separately. |
| Citation validity | Released claim bullets. Each needs one valid position into actual generator context, a citation-list entry, and authorization for the cited chunk. |
| Decision-trace completeness | Attempted runs. Successful runs need consistent generation invocation and context IDs, and failed runs also need captured failure metadata. B3 operational record presence is counted separately. |

Per-case artifacts retain runtime exceptions and evaluation errors. The reference matcher is machine-assisted and is independent of the release verifier. It can miss paraphrases, causal claims and disclosures outside explicitly labeled restricted facts. The pilot and its repeat are not a confirmatory evaluation; the fault-injection run is reported separately.