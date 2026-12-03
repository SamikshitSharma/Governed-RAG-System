# Governed RAG private Linux pilot

Phase 1 covers local release engineering. The Azure steps below require separate Phase 2 authorization.

## Build the local release

Verify the Docker Desktop Linux daemon and D: data store. Stage the release contexts outside the checkout. The staging helper emits hashes for the explicit Python and frontend inputs.

~~~powershell
$workspace = 'D:\All_Projects\Project-1 (Governed RAG)'
$repo = Join-Path $workspace 'Governed-RAG-Operation07'
$out = Join-Path $workspace '.operation-10b-runtime\rebuild'
New-Item -ItemType Directory -Path $out | Out-Null
python -B (Join-Path $repo 'secure_release\stage_contexts.py') (Join-Path $out 'contexts')
foreach ($svc in 'api','ui','edge') {
    $tag = "governed-rag-10b/$($svc):candidate"
    docker --context desktop-linux buildx build --builder desktop-linux --platform linux/amd64 --load --tag $tag --metadata-file (Join-Path $out "$svc-build.json") (Join-Path $out "contexts/$svc")
    if ($LASTEXITCODE) { throw "Build failed for $svc" }
    docker --context desktop-linux image save --output (Join-Path $out "$svc.tar") $tag
    if ($LASTEXITCODE) { throw "Export failed for $svc" }
}
Get-FileHash -Algorithm SHA256 -Path (Join-Path $out '*.tar')
~~~

Compare each image's immutable image ID, archive hash, SBOM and advisory results against the approved receipts. Signed distribution repositories can retire a package pin. A missing version should fail the build until a reviewed lock update. The accepted Windows operator runtime linked SQLite 3.45.1. Keep it isolated. Use an Online Backup with updates paused to rehearse migration in a patched parallel runtime before switching. For a future native Windows update, verify Python's actual SQLite binding and source ID. Preserve the accepted Windows environment until recovery checks pass.

## Prepare the future pilot

1. Verify student credit, spending limit, exact region, current capacity and USD 8 envelope. Record the deadlines and owner before any resource creation. The [Bicep template](main.bicep) fixes Central India, Standard_B2as_v2, standard Ubuntu 24.04 LTS, a 64 GiB OS disk, a 32 GiB LRS data disk and operator-address-only SSH. Start with zone 2. Check zone 3 if necessary.
2. Verify the actual Azure LUN 0 device and filesystem on the guest. Only format the explicitly authorized empty disk. Mount ext4 or XFS by filesystem UUID at **/srv/governed-state**. Use a private **live** directory owned by UID/GID **10001:10001**, and a separate private handoff directory. Keep SQLite WAL sidecars with their databases.
3. Use the verified API image to run **python -m secure_release.state seed CATALOG LEDGER EVIDENCE TARGET** in an isolated local preparation environment. Use the authorized synthetic catalog and latest authoritative ledger. The tool verifies allowed research inputs and projects them to one aggregate artifact. It disables and revokes copied identities. Issue pilot-specific tokens with **python -m secure_release.state issue ROOT SUBJECT ROLE OUTPUT** to a separate private directory. No provider keys, SDKs, proof archives or raw evidence are needed.
4. Transfer the three verified image archives over SSH, verify SHA-256 and load them locally. Put Compose and the host verification script in **/opt/governed-rag**. Keep **/etc/governed-rag/private-pilot.env** root-owned and mode 0600. Set **RAG_STATE_DIR=/srv/governed-state/live**, RAG_STATE_UUID to the data disk filesystem UUID, and RAG_API_IMAGE, RAG_UI_IMAGE and RAG_EDGE_IMAGE to the verified local tags. Set RAG_API_ID, RAG_UI_ID and RAG_EDGE_ID to the corresponding image IDs reported by docker image inspect. Compare them with the recorded index and config digests. The systemd unit checks the volume and images before startup.
5. Verify the SSH host key before opening the tunnel. Use a different local port if 3010 is taken.

~~~text
ssh -N -o ExitOnForwardFailure=yes -L 3030:127.0.0.1:3010 approved-operator@approved-address
~~~

Open http://127.0.0.1:3030. Nginx is reachable on VM loopback only. The edge, Next.js and FastAPI share a Docker namespace. Next.js talks to the API on namespace loopback. Nginx bounds bodies, API requests and connections. Compose bounds CPU, memory, process counts and logs. Application tokens are still required inside the tunnel.

## Back up, roll back and tear down

- Stop the API for maintenance. Run **python -m secure_release.state backup SOURCE TARGET** inside the verified image with the state and private backup destination mounted. It snapshots the catalog and ledger, checks integrity and records their hashes. Transfer the encrypted backup off the guest before teardown.
- Roll back to an approved, schema-compatible application image while keeping current catalog and identity state. For data recovery use **python -m secure_release.state restore BACKUP CURRENT TARGET**. It prepares a separate directory, carries forward the current ledger, preserves the later catalog separately for audit and revokes all restored sessions. Verify integrity and issue fresh tokens before activating restored data. Resolve loss of the current ledger against the authoritative project record before promotion. Keep provider dispatch disabled.
- Limit the pilot to 40 allocated compute hours and 72 hours of resource retention. Start deallocation before 36 allocated hours and verify **Stopped (deallocated)**. Begin approved cleanup by hour 60 after backup transfer. Verify deletion of the dedicated resource group, including both disks, IPv4 and any optional incremental snapshot, before hour 72. Inspect for remaining tagged resources and reconcile delayed meter data. The expiry tag and cost alerts are operational reminders. Keep the subscription spending limit On.
- Public use requires separate Entra OIDC approval and verification, including PKCE, exact TLS redirects, signature, issuer, audience, expiry, nonce and server-owned roles keyed by tenant and immutable object ID. Verify consent, licensing, revoke behavior, and network isolation before exposure.

**GR-DESIGN-001 remains open and mandatory.** Operation 09D is the functional interface baseline. After the remaining engineering operations, implement the owner-approved creative and experiential redesign using the previously supplied twelve references and the [owner's portfolio](https://samikshit-sharma-software-systems-a2or4eac1.vercel.app/). Keep PR #1 open until engineering and owner-approved visual acceptance.
