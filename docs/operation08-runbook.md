# Operation 08 operational profile

The Operation 08 launcher uses the existing Python environment and frontend modules from D:. It binds the UI and API to 127.0.0.1 on ports 3008 and 8008. The Operation 07 and dissertation launchers are separate profiles.

Protect the dedicated `.operation-08-runtime` directory on NTFS before creating its catalog or token files. Its intended principals are the current operator, SYSTEM and local Administrators. Keep the original credentials, corpus, indexes and ledger locations intact. The launcher checks the dedicated root and stops if unexpected access rules remain. This is a single-workstation trust boundary. Local administrators can still tamper with storage.

```powershell
.\scripts\operation08.ps1 -Action Prepare
.\scripts\operation08.ps1 -Action RenewIdentities
.\scripts\operation08.ps1 -Action BuildUi
```

Run ServeApi and ServeUi in separate PowerShell terminals. The identity pointer leads to private, expiring token files. The CLI issues tokens for at most eight hours. Issuing a replacement revokes prior tokens for that principal. Operator CLI revocation disables the principal and invalidates its sessions. Sign out in the UI issues a session revocation request and clears the local state. For guaranteed revocation after a connectivity failure, use the operator CLI and verify the session endpoint returns 401.

The mutable profile accepts synthetic UTF-8 TXT up to 24 KiB with at most 20 paragraphs and 1,500 UTF-8 bytes per paragraph. Blank lines delimit chunks. The API caps JSON bytes and read time before decoding. The parser uses bounded, in-process text operations with no temp files, decompression, URL fetching, PDF/DOCX parsing, or execution. Uploads remain local. Use the form's current version when replacing, reclassifying or deleting a record. Refresh after a stale-version conflict.

SQLite WAL and a single transaction protect version insertion, chunk/index representation writes, version activation and success audit. Failed or interrupted transactions leave the earlier version active. The catalog uses only active document/version rows. Deletion is an active tombstone. Retired bodies remain in the restricted catalog for traceability. A query holds an authorized snapshot, and the server rechecks the generation and session while serializing the final bounded ASGI response. A mutation or revocation that commits first prevents old results from being released. Bytes already handed to the network cannot be recalled.

Admin and Auditor can inspect the bounded mutation audit. It contains no source bodies or tokens. The audit is transactionally consistent with document mutations and has no tamper-proof guarantee. Rate controls use per-principal and global one-minute counters on the local database.

## Expanded synthetic research

The corpus source and benchmark live under enterprise/data. The source contains only invented Alder Circuit records. The embedded public and restricted roles are exercise classifications. The held-out candidate questions are provisional and have not been executed. Do not use them for tuning. The four smoke prompts are separate development inputs.

The operator imports the verified snapshot once into the dedicated catalog with the metered publish command. Administrative uploads and reclassifications are marked local-only, including reclassification of former curated content. Both views read the same current versions. If an authorized view contains a local-only record, the complete query uses independently verified local extraction, which avoids presenting an incomplete hosted view as authoritative. A published snapshot cannot replace a modified catalog. The semantic index and its eligibility metadata are committed in the catalog transaction with the same generation and audit event. The content-addressed cache is staging only; successful paid batches can be reused after a publish failure.

Before publishing, inspect `python -m enterprise plan` using the D: interpreter from the repo. The ledger remains in the Operation 07 runtime and records the new spend in a separate op08 scope. Existing held reservations stay in place. Scope limits are 80 OpenAI attempts and USD 0.25, and 10 Anthropic attempts and USD 0.10, under the shared USD 4 cumulative cutoff per provider. No purchase or billing change is part of these commands.

The interactive provider path requires a valid time-limited engineering replay approval pinned to the cumulative ledger history. It admits only the exact L1–L3 question and role pairs with an active local research grant and synthetic confirmation. L4 runs locally. The replay reads the approved synthetic source, compares the active document bytes and classifications, and works through an isolated catalog copy. Each admitted case is recorded once in the authoritative ledger before any provider reservation. The legacy OP08 approval is for corpus publication accounting. Linux release mode keeps hosted dispatch disabled.

Evidence permission and the current catalog generation are checked before provider transport and again at final release. The adapters use the official HTTPS endpoints with SDK retries disabled and reserve separate per-phase budgets before dispatch. Import warmup precedes query timing. The bounded worker can finish a request already sent after the application deadline. The application discards late results and preserves conservative accounting when usage is unknown. A request admitted before revocation cannot be recalled.

The replay runner is `python -m enterprise.completion_replay OUTPUT`. Its default mode makes no provider calls. A separately approved live execution uses `--live`, the digest of a short-lived approval file and the original accounting database. The `completion-v1` scope permits at most nine OpenAI and six Anthropic calls. It caps gross reservations at 77,112 and 73,728 input tokens respectively and 4,608 output tokens each. The incremental financial limits are USD 0.08 and USD 0.01 under the existing USD 4 cumulative ceiling per provider. Preserve all reservations and usage, including requests with unknown provider cost. A new attempt requires a new expressly approved allocation. Keep the live receipt private.

The operational catalog admits at most 1,024 active chunks. Capacity rejection rolls back the complete candidate mutation. Retired data requires an operator retention policy.
