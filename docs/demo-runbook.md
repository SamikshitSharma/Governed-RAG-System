# Local Governed RAG demonstration

Run these commands from the Governed-RAG-System repository with the recovered Python virtual environment and npm dependencies. The script uses the sibling D: .operation-05-runtime directory and configures the local inference and temporary-file settings per process. Startup provisions 48-hour demo credentials if the selected profile has no registry.

| Profile | Frontend | Backend | Index |
|---|---|---|---|
| Demo | http://127.0.0.1:3002 | http://127.0.0.1:8002 | Separate writable demo copy of the 39-document synthetic corpus |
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

Use Auditor or Admin to open the research laboratory. Its backend validates the accepted Operation 04 artifact checksums and returns a read-only aggregate projection. Use Admin for synthetic local uploads and deletion by document ID. URL import is disabled. Uploads and deletions affect only the active profile's working index.

## Optional hosted inference

The local extractive backend is the default. The gated adapter uses the OpenAI Responses API with model gpt-5.4-mini-2026-03-17, reasoning effort none, structured excerpts with numeric citations, store=false, a 12-second client timeout, no automatic retries, and at most 512 output tokens. A 4,096-token estimated input gate counts UTF-8 bytes plus framing headroom. The adapter sends only the matching selected excerpts from the versioned synthetic corpus. It does not send the user's query or credentials. Valid-looking drafts still pass the application’s exact-extract verifier. [Official model documentation](https://developers.openai.com/api/docs/models/gpt-5.4-mini)

Live execution requires explicit expenditure approval, an accessible account model, and confirmed provider-side project settings. The official standard rates checked for this snapshot were USD 0.75 per million input tokens and USD 4.50 per million output tokens. Project owners can configure a spend alert and enable enforcement where available. OpenAI notes that tracked spend can overshoot before enforcement takes effect. Account-specific access, balance, and spending settings have not been checked. [Official spending controls](https://help.openai.com/en/articles/9186755-managing-projects-in-the-api-platform)

In an approved operator terminal, set GOVERNED_RAG_HOSTED_APPROVED to 1, GOVERNED_RAG_HOSTED_MODEL to the exact snapshot, GOVERNED_RAG_HOSTED_REQUESTS to an approved integer from 1 through 3, and GOVERNED_RAG_HOSTED_BUDGET_CENTS to the approved amount from 1 through 25. Set GOVERNED_RAG_OPENAI_KEY_FILE to a private server-side key file outside Git on D:. Set GOVERNED_RAG_HOSTED_LEDGER to a private .sqlite file under the D: runtime directory. Reuse the ledger across restarts of the same approved session. Start the Demo profile with -Hosted only after the configuration is in place.

The SQLite ledger reserves estimated cost before sending a request and accounts for reported tokens when available. A timed-out call retains its estimate and consumes one request. Once the request or estimated budget limit is reached, the app uses local extraction and labels the backend used. The ledger is a local guard, and provider billing remains authoritative. Use a separately identified run for any future hosted experiment.