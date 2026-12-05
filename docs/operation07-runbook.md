# Operation 07 local development

Use the Operation 07 worktree on D:. The dissertation checkout and its launchers continue to use ports 3000/8000 and 3002/8002 with their accepted indexes. The new development profile uses ports 3007/8007 and its own credentials and stores.

## Start the no-cost profile

From the Operation 07 worktree in PowerShell:

```powershell
Remove-Item Env:OP07_APPROVED -ErrorAction SilentlyContinue
.\scripts\operation07.ps1 -Action Prepare
.\scripts\operation07.ps1 -Action RenewIdentities
.\scripts\operation07.ps1 -Action BuildUi
```

Run ServeApi and ServeUi in separate PowerShell processes. The script binds both to 127.0.0.1. Open `http://127.0.0.1:3007`. Check `http://127.0.0.1:8007/health` and `http://127.0.0.1:3007/api/health`. Stop each process with Ctrl+C. Development tokens expire after 24 hours. Renew only this profile and restart the API when changing the registry pointer. The runtime's `identity-directory.txt` identifies the private directory. Copy the role's token privately into the masked UI field. The accepted credentials are independent.

The Python launcher reuses the installed packages from the accepted D: environment without changing it. The worktree's frontend uses a separate copy of the resolved modules. Existing Python and Node packages were reused. All generated stores, credentials, logs, caches and build outputs use D: paths.

The first time, Prepare creates a new 39-record signed-hash fallback store from the checked synthetic snapshot. Separate isolated stores prevent a production-looking empty Chroma collection from being created if learned vectors are missing. The semantic profile is immutable. Both upload and delete are denied, including direct Admin requests.

## Controlled live operation

Use only once the operator has confirmed both balances, auto-recharge state, account controls, allocation, and provided private key files on D:. Verify filesystem access for the operator and exclude broad-read permissions. Keep keys outside Git, the accepted backup and the checkout. Set these variables in the process running the launcher, with paths only.

```powershell
$env:OP07_APPROVED = '1'
$env:OP07_OPENAI_KEY_FILE = '<private D: path>'
$env:OP07_ANTHROPIC_KEY_FILE = '<private D: path>'
$env:OP07_OPENAI_CENTS = '50'
$env:OP07_ANTHROPIC_CENTS = '50'
.\scripts\operation07.ps1 -Action Index -OutputFile '<new D: evidence file>'
.\scripts\operation07.ps1 -Action Pilot -OutputFile '<different new D: evidence file>'
.\scripts\operation07.ps1 -Action Ledger
```

Index validates the accepted synthetic corpus digest, accepting Git line-ending conversion only. It publishes an immutable SQLite index after all writes and validates the manifest before use. Document embeddings are cached by content hash, model, dimensions and preprocessing version. Query embeddings are generated on demand for approved role/question pairs. The active 39-document corpus never merges with the accepted Chroma stores. Pilot writes exactly the allowlisted synthetic development cases. Inspect real response and accounting evidence before considering further runs.

API launch with those variables opts in only after checking both key-file metadata entries, a validated semantic index and per-provider caps. Account access is established by a successful paid call. The UI label “configured” describes local prerequisites only. A role/question pair outside the approved engineering list uses independently checked local extraction. The current list contains ordinary synthetic enterprise queries rather than private user text. The file's expected facts are evaluation labels and are never sent to the providers.

## Reading results and recovering

- The one-file SQLite ledger lives under `.operation-07-runtime`. It reserves a request slot and estimated spend before transport. Both pipeline and CLI use the same ledger. Failed or timed-out requests without usage remain conservatively reserved. Settled costs use reported token counts and published rates. Provider invoices remain authoritative.
- Embedding and provider errors select a fresh local draft and exact verification. An unsupported, contradicted or uncertain semantic response is withheld. Only validated claim text is rendered. The browser receives safe stage status and mode metadata, while usage remains in local audit records.
- A malformed or missing semantic index yields the distinct fallback configuration rather than embedding into a different vector space. If an index build fails before publication, inspect the error and reuse completed cache entries. Preserve an invalid published file for inspection and use a separately versioned filename for a future corpus change.
- Legacy B0–B3 experiment code and Operation 04 records remain unchanged. `modern_rag/methodology-v1.json` captures limits and control differences for future matching. Do not treat the engineering pilot as a final comparative study.
- Avoid external deployment. Operation 08 should start with coordinated mutation authorization, document identity and integrity, version/atomicity rules, audited actor attribution, parser isolation and principal lifecycle. This operation only makes the semantic snapshot immutable.
