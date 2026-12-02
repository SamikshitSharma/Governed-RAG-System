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

Hosting requires OP08_APPROVED=1 in the server process, -Hosted on the Operation 08 API launcher, an active principal with the local operator research grant, a short question, and affirmative synthetic attestation on each request. The fixed approved synthetic snapshot is the only eligible document source. Evidence permission and the current generation are checked at provider admission and again before the client release. Provider responses cannot edit either check. The browser uses a same-origin proxy. Ordinary Public access and the default runtime use local extraction. There is no guarantee that an arbitrary user question is confidential-data free: operators must keep the profile limited to authorized synthetic research users. A provider request admitted before revocation cannot be recalled.

Use `python -m enterprise ledger` for attributable provider usage, including conservatively held failures. The backend is restored to no-cost local mode after controlled validation. The Operation 07 eight-pair fixture remains separate and unchanged.

The operational catalog admits at most 1,024 active chunks. Capacity rejection rolls back the complete candidate mutation. Retired data requires an operator retention policy.
