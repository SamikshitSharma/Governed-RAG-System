# Local Governed RAG demonstration

Run these commands from the Governed-RAG-System repository with the recovered Python virtual environment and npm dependencies. The script uses the sibling D: .operation-05-runtime directory and configures the local inference and temporary-file settings per process. Startup provisions 48-hour demo credentials if the selected profile has no registry.

| Profile | Frontend | Backend | Index |
|---|---|---|---|
| Demo | http://127.0.0.1:3002 | http://127.0.0.1:8002 | Separate validated, immutable index of the 39-document synthetic corpus |
| Original | http://127.0.0.1:3000 | http://127.0.0.1:8000 | Original vector_db with nine documents and 142 chunks |

## Start, verify, and stop

    .\scripts\local-workspace.ps1 -Action Status -Profile Demo
    .\scripts\local-workspace.ps1 -Action Start -Profile Demo
    .\scripts\local-workspace.ps1 -Action Status -Profile Demo
    .\scripts\local-workspace.ps1 -Action Stop -Profile Demo

Use Original for the original profile. Stop both profiles before a shared build. Build uses:

    .\scripts\local-workspace.ps1 -Action Build -Profile Demo

After restarting Windows, check Status and run Start for each needed profile. Start reuses its existing index, saved credential directory, installed dependencies, and production build. If the build is missing, run Build first. If a port is occupied by an unrelated process, the script reports it. Stop checks the locally saved listener identity and process creation time. Startup logs are in the corresponding demo or original runtime directory.

## Demonstration identities

Open the directory printed by Start in a local editor or Explorer. Paste the appropriate demo-ROLE.token value into the dashboard's password field. Keep the files private. Sign out before switching identities. The browser keeps the active token in memory and discards the session's queries and data on sign-out.

To renew, stop the affected profile and run:

    .\scripts\local-workspace.ps1 -Action Renew -Profile Demo
    .\scripts\local-workspace.ps1 -Action Start -Profile Demo

Renew chooses a new local directory and points the next launch at its new registry. It does not change the role policy. Use the new directory printed by Start. An already running service keeps the registry selected at its own startup.

| Required role | Exact question | Expected local decision |
|---|---|---|
| Executive | What is the cash review cycle? | ANSWER |
| Public | What is the cash review cycle? | REFUSE |
| Public | What are the visitor badge desk and visitor badge fee? | REFUSE |
| Public | What is the gauge tolerance? | FLAG |
| Engineering | What is the cache eviction grace? | ANSWER with resolved precedence |

Use Auditor or Admin to open the research laboratory. Its backend validates the accepted Operation 04 artifact checksums and returns a read-only aggregate projection. Demo rejects document mutations, including requests made with an Admin credential. The separate Original profile supports local Admin uploads and deletion by document ID. URL import is disabled.

## Inference and isolated Demo index

The development launcher runs local extractive inference. Its retired \`-Hosted\` option returns an error. Approved hosted research uses the separate metered profiles in the Operation 07 and 08 runbooks and the cumulative provider ledger.

Demo uses the dedicated `synthetic-demo-v1-snapshot-metadata` directory. The index builder derives creation and update timestamps from the declared snapshot date in UTC. The API validates indexed IDs, bodies and full metadata before accepting requests. The previous Demo cache remains available as historical evidence.
