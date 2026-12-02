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
