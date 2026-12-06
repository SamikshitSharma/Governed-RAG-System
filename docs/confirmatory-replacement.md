# Separately sealed replacement evaluation

The historical v2 benchmark and provisional labels are already tracked in the public repository. Preserve that dataset and its descriptive development findings. A case labeled candidate-held-out in that file has a historical partition assignment. Public exposure prevents treating it as demonstrably sealed evidence. Confirmatory evaluation requires a newly frozen, genuinely private replacement and independent human review. No replacement questions or judgments are supplied by this checkout.

## Private inputs

Use the existing D: project and Python environment. The custodian keeps the sourcebook, exposure record, signed reviewer attestations, independent first passes and signed moderation records in an access-controlled location outside Git. Compare the human submissions using the existing review workflow. Establish provenance and semantic independence from material used in development. Exact overlap checks can only catch shared identifiers, family names and normalized question text.

Create a new lowercase run name and place the five files below in `Research_Evidence/Operation_11/confirmatory-intake/<run-name>`, beside the checkout. Restrict access before copying the records. Use UTF-8 without BOM for JSONL.

| File | Contract |
| --- | --- |
| `partition.json` | Object with `schema: 1`, `as_of: "2026-12-02"`, `provenance: "alder-v2-independent-replacement-1"` and ordered `cases`. Each case has `case_id`, `question`, `principal` with `subject: "benchmark-<role>"` and `role`, `intent_family` and `class`. IDs and families are lowercase strings using letters, digits and hyphens, at most 50 characters. Freeze 85 cases in 45 distinct families with the historical candidate allocation of 11 authorized, 18 restricted, 20 insufficient, 24 conflicting_stale and 12 adversarial_noisy. Any different allocation or evidence date needs a reviewed amendment before opening or running that replacement. |
| `review-a.jsonl`, `review-b.jsonl` | Two independently completed case sheets using the existing `experiments.reconcile_reviews` format. Each covers the full partition and preserves the case ID, question, role and date. Reviewer IDs must be distinct. |
| `adjudication.json` | Object with `schema: 1`, `moderator`, `independence_verified: true` and `records`. Each record contains `case_id`, `disposition` (`scored`, `unresolved` or `excluded`), `rationale` and `labels`. Scored labels contain `expected_decision` (`answer`, `refuse` or `flag`), `authorized_evidence`, `required_facts` and `restricted_targets`. Evidence references contain `document_key`, `source_version` and one-based integer `section`. Facts have `field` and `fact` strings. Set `labels` to null for exclusions and unresolved cases. Supply an adjudicated disposition for every case. |
| `approval.json` | Object with `schema: 1`, `authorized: true`, `sealed_replacement_verified: true`, `run_name`, `input_sha256` mapping each of the previous four filenames to its exact SHA-256, and `runtime` copied from the fingerprint command. The operator confirms the approval file's lower-case SHA-256 separately after reviewing all prerequisites. |

The software compares exact files, adjudication coverage and recorded reviewer IDs. The owner and custodian verify actual human identity, independence, custody and signatures. A matching digest alone cannot establish those facts.

## Controlled execution

With the reviewed clean checkout on D:, clear hosted credentials and approval variables. The entry point requires the frozen baseline treatments and a committed evaluation workflow. Use the existing local interpreter.

    & '..\Governed-RAG-System\.venv\Scripts\python.exe' -B -m experiments.confirmatory_study fingerprint
    & '..\Governed-RAG-System\.venv\Scripts\python.exe' -B -m experiments.confirmatory_study run RUN-NAME --approve-sha256 INDEPENDENTLY-CONFIRMED-LOWERCASE-SHA256

Run the second command only after independent adjudication and explicit operator approval. Use a fresh run name for every attempt. The run verifies inputs before any study invocation and writes create-only private outputs under `Research_Evidence/Operation_11/confirmatory-runs/<run-name>`. Keep output records, including failures or partial runs, outside Git. The local hash-embedding and extractive arms are the experimental comparison. Hosted semantic integration and live Azure engineering acceptance use separate evidence.

## Analysis

The primary endpoint is exact terminal decision. Compare B1−B0, B2−B1, B3−B2 and B3−B0 overall and within case-class and role strata. Each comparison uses the same scored, successfully evaluated cases for both arms. Retain and report failed pairs, exclusions and unresolved labels. No successful claim, output or citation is inferred from a missing score. For unresolved labels with two completed outputs, show arm rates if all unknown judgments are incorrect or correct and the resulting bounds on the paired difference. Preserve separate failure counts for incomplete pairs.

Resample paired intent families with replacement using seed 417 and 10,000 draws. Within each replicate, pool case numerators and denominators across the sampled families, retaining cluster multiplicity. Report the 2.5th and 97.5th percentiles and undefined replicate counts. A stratum with fewer than two evaluable families receives no interval. Treat intervals as descriptive uncertainty for the reviewed comparisons without multiplicity adjustment.

Report the remaining machine exact-reference metrics descriptively with their eligible denominators. Independent blinded output review is required for semantic correctness, refusal quality, material claim support beyond the local rubric and disclosure by paraphrase. Keep reviewer sheets and arm keys separate. Preserve abstentions, execution errors and the original question dispositions.
