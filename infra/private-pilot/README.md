# Governed RAG private Linux pilot

The Phase 2 checkpoint covers local release readiness and read-only Azure checks. Azure provisioning, scheduling and pilot execution require separate owner authorization.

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

1. Verify student credit, spending limit, exact region, current capacity and the current owner-approved dollar limit. Record the deadlines and owner before any resource creation. The [Bicep template](main.bicep) fixes Central India, Standard_B2as_v2, standard Ubuntu 24.04 LTS, a 64 GiB OS disk, a 32 GiB LRS data disk and operator-address-only SSH. Start with zone 2. Check zone 3 if necessary.
2. Verify the actual Azure LUN 0 device and filesystem on the guest. Only format the explicitly authorized empty disk. Mount ext4 or XFS by filesystem UUID at **/srv/governed-state**. Use a private **live** directory owned by UID/GID **10001:10001**, and a separate private handoff directory. Keep SQLite WAL sidecars with their databases.
3. Use the verified API image to run **python -m secure_release.state seed CATALOG LEDGER EVIDENCE TARGET** in an isolated local preparation environment. Use the authorized synthetic catalog and latest authoritative ledger. The tool verifies allowed research inputs and projects them to one aggregate artifact. It disables and revokes copied identities. Issue pilot-specific tokens with **python -m secure_release.state issue ROOT SUBJECT ROLE OUTPUT** to a separate private directory. No provider keys, SDKs, proof archives or raw evidence are needed.
4. Transfer the three verified image archives over SSH, verify SHA-256 and load them locally. Put Compose and the host verification script in **/opt/governed-rag**. Keep **/etc/governed-rag/private-pilot.env** root-owned and mode 0600. Set **RAG_STATE_DIR=/srv/governed-state/live**, RAG_STATE_UUID to the data disk filesystem UUID, and RAG_API_IMAGE, RAG_UI_IMAGE and RAG_EDGE_IMAGE to the verified local tags. Set RAG_API_ID, RAG_UI_ID and RAG_EDGE_ID to the corresponding image IDs reported by docker image inspect. Compare them with the recorded index and config digests. The systemd unit checks the volume and images before startup.
5. Verify the SSH host key before opening the tunnel. Use a different local port if 3010 is taken.

~~~text
ssh -N -o ExitOnForwardFailure=yes -L 3030:127.0.0.1:3010 approved-operator@approved-address
~~~

Open http://127.0.0.1:3030. Nginx is reachable on VM loopback only. The edge, Next.js and FastAPI share a Docker namespace. Next.js talks to the API on namespace loopback. Nginx bounds bodies, API requests and connections. Compose bounds CPU, memory, process counts and logs. Application tokens are still required inside the tunnel.

### Private Entra validation

Use `bootstrap-guest.sh HANDOFF --prepare-only` for the separately approved guest bootstrap. The Ubuntu package install and Azure VM Run Command SSH host-key readback require temporary egress. Verify the SSH host key before using SSH or copying the release. This mode installs the stack without enabling or starting it. Complete package installation and image loading before applying the compiled [identity egress template](lock-identity-egress.bicep) in incremental mode to the exact tagged pilot resource group. Wait for the deployment to succeed and verify both directions on the effective NIC NSG.

~~~powershell
az network nic list-effective-nsg --subscription $pilot.subscriptionId --resource-group $pilot.group --name "$($pilot.vm)-nic" --output json
~~~

Expected custom ingress is TCP 22 from the approved operator /32 and deny all other inbound. Expected routed egress is TCP 443 to the AzureActiveDirectory tag, explicit IMDS denial and deny all other destinations. Azure-provided DNS keeps its built-in platform path. Azure rejects an explicit Allow on AzurePlatformDNS. The app pins `login.microsoftonline.com` over certificate-verified HTTPS. The Azure service tag also covers other Microsoft identity addresses. Confirm tenant discovery from the guest and failure to connect to an unrelated public HTTPS endpoint before mounting identity credentials. Record status only and omit tokens and identity secrets. Cloud-init can wait for a metadata timeout on reboot under the IMDS deny. Leave the approved network rules in force and wait for the pinned SSH endpoint and application health to recover before recording restart results. [Microsoft identity service tags](https://learn.microsoft.com/en-us/azure/virtual-network/service-tags-overview) · [Azure platform IP](https://learn.microsoft.com/en-us/azure/virtual-network/what-is-ip-address-168-63-129-16)

Install the reviewed Entra Compose overlay as `/opt/governed-rag/compose.override.yaml` with the TLS Nginx config beside it. Set the two private bind-directory paths in the root-only pilot environment file. The API certificate and key belong in the API-only mount and the TLS certificate and key in the edge-only mount. Grant the required container UID read access and verify the private key files are readable only by their owner. Run `systemctl enable --now governed-rag-private-pilot` after verifying egress, configuration and permissions so the override persists across service and VM restarts. Keep the backup recipient private key on the workstation.

Reuse the authenticated tunnel forwarding local port 3030 to guest loopback port 3010. For the identity overlay open `https://127.0.0.1:3030`, with the IP SAN certificate trusted by the operator's test browser. Register exactly `https://127.0.0.1:3030/auth/entra/callback` as the Web redirect. Check that the browser validates TLS before signing in. Verify an explicitly mapped operator and lower-privilege principal through Microsoft sign-in, including role filtering, expiry, local revocation, sign-out and returning from an in-flight action after identity changes. The Azure pilot keeps inference local and uses Microsoft Entra network connectivity for sign-in.

Run [the acceptance workload](acceptance-workload.py) through the approved TLS tunnel with the verified public trust file and the short-lived fixture token directory. An isolated local base-stack rehearsal on loopback port 3010 can use `--local-rehearsal`.

~~~powershell
python acceptance-workload.py exercise --credentials $fixtureTokens --ca $tlsTrust --receipt $exerciseReceipt
python acceptance-workload.py recheck --credentials $fixtureTokens --ca $tlsTrust --earlier-receipt $exerciseReceipt --receipt $containerRestartReceipt
python acceptance-workload.py recheck --credentials $fixtureTokens --ca $tlsTrust --earlier-receipt $exerciseReceipt --receipt $vmRestartReceipt
~~~

Collect actual container start timestamps and VM restart evidence separately. Re-run the recheck after each observed restart. The workload checks the supported synthetic corpus, server-assigned fixture roles, governed decisions, version history, catalog audit and durable deletion. It writes status, IDs and catalog generation without credential or document content.

## Back up, roll back and tear down

- Stop the API for maintenance. Run **python -m secure_release.state backup SOURCE TARGET** inside the verified image with the state and private backup destination mounted. It snapshots the catalog and ledger, checks integrity and records their hashes. Run **python backup_archive.py seal BACKUP BACKUP.cms RECIPIENT_CERT** with the operator's RSA recipient certificate. The helper uses OpenSSL 3 CMS with RSA-OAEP SHA-256 and AES-256-GCM. Transfer the ciphertext over the authenticated SSH connection. Keep the recipient private key on the operator workstation.
- Run **python backup_archive.py open BACKUP.cms NEW_DIRECTORY RECIPIENT_CERT PRIVATE_KEY** from the protected operator directory. Verify SQLite integrity, the catalog state and the accounting watermark using the pinned release runtime before attesting to restore verification. Decryption and manifest validation stage in a new protected directory. A failed verification prevents the output directory from being published.
- Roll back to an approved, schema-compatible application image while keeping current catalog and identity state. For data recovery use **python -m secure_release.state restore BACKUP CURRENT TARGET**. It prepares a separate directory, carries forward the current ledger, preserves the later catalog separately for audit and revokes all restored sessions. Verify integrity and issue fresh tokens before activating restored data. Resolve loss of the current ledger against the authoritative project record before promotion. Keep provider dispatch disabled.
- Public use requires separate Entra OIDC approval and verification, including PKCE, exact TLS redirects, signature, issuer, audience, expiry, nonce and server-owned roles keyed by tenant and immutable object ID. Verify consent, licensing, revoke behavior, and network isolation before exposure.

**GR-DESIGN-001 remains open and mandatory.** Operation 09D is the functional interface baseline. After the remaining engineering operations, implement the owner-approved creative and experiential redesign using the previously supplied twelve references and the [owner's portfolio](https://samikshit-sharma-software-systems-a2or4eac1.vercel.app/). Keep PR #1 open until engineering and owner-approved visual acceptance.

## Pilot window and independent lifecycle controls

Use the exact approved plan stored privately on D:. The staged proposal uses resource group **rg-governed-rag-private-pilot-20261207** and VM **grag-pilot** in **Central India**, zone **2** with zone **3** as fallback. Its illustrative UTC times are 7 December 2026 09:00 start, 13:00 deallocate, 13:30 verify deallocated, and 8 December 08:00 start teardown and 09:00 verify deletion. Treat any new start window as a new plan with matching group date, run ID and deadlines. Tag the dedicated group with workload **governed-rag-private-pilot**, its unique **pilotRunId**, and **deleteByUtc** equal to the approved deletion verification time. Pass the matching tags to Bicep. Keep the approved group isolated and leave snapshots out of the default inventory.

Before provisioning is authorized, [pilot-lifecycle.ps1](pilot-lifecycle.ps1) can validate the local plan with **-Mode Plan**, which does no Azure work. **-Mode Inspect** uses read-only calls. Once authorized, use an operator-owned Windows Task Scheduler task on an always-on workstation under the current Azure CLI identity. Set a recurring trigger every 10 minutes for each stage, starting at the deallocation and teardown times converted from UTC, with missed-run recovery, wake, network availability, and overlapping executions disabled. Use the full PowerShell 7.5 or newer executable path, the script on D:, and an execution limit shorter than the repetition interval. Dry-run **Inspect** under that identity first. Configure task history and check results from the operator workstation. A nonzero exit means a pending action or failed prerequisite. Repeated runs poll the observed state. End task repetition after confirmed completion. The Bicep template deploys the Azure compute shutdown schedule using the same plan's **deallocateUtc**. Verify the schedule's enabled status, UTC time and target VM after ARM returns. The schedule covers compute only. The operator or cleanup task verifies group deletion, including disks and public IP.

Use these commands only after approving the exact scope and time window. Keep the plan, backup receipt and encrypted archive in a protected directory on D:.

~~~powershell
$pilot = Get-Content -Raw -LiteralPath $approvedPlan | ConvertFrom-Json
& $lifecycle -PlanFile $approvedPlan -Mode Inspect
& $lifecycle -PlanFile $approvedPlan -Mode Deallocate -ApprovedRunId $pilot.runId
& $lifecycle -PlanFile $approvedPlan -Mode Teardown -ApprovedRunId $pilot.runId -BackupReceipt $receiptPath
~~~

The teardown command verifies the exact group ID, ownership tags, approved resource IDs, VM deallocation and checksum of the verified encrypted backup on the operator workstation. The receipt is an operator attestation with fields **runId**, **archive** (absolute path to ciphertext), **sha256**, **encrypted**, **restoreVerified**, and **verifiedUtc** in UTC. Transfer the checksummed backup off the VM over SSH, preserve the existing approved encryption procedure, and validate the recovered SQLite files before signing the receipt. Keep the encryption key separate. A missing backup or unexpected resource stops automated deletion and requires manual review before the deadline. If a later snapshot is specifically approved, record its purpose, billable retention and exact ID. It requires a separately reviewed inventory and teardown path.

When the approved plan permits early completion, pass **-Early -BackupReceipt $receiptPath** to the guarded deallocation and teardown commands after external restore verification. Teardown still requires observed deallocation. For a failed deployment that never started the application, the owner checks the exact group, deployment history and inventory before authorizing disposal of the failed allocation.

The template creates the Central India Network Watcher inside the pilot resource group before creating the VNet. This keeps the regional instance within the tagged lifecycle inventory when automatic enablement is active and there is no existing watcher in the region. It creates no diagnostic jobs or flow logs. Compare subscription inventory before and after the pilot. [Microsoft Network Watcher enablement](https://learn.microsoft.com/en-us/azure/network-watcher/network-watcher-create)

### Manual fallback

After explicit authorization, use these commands from an authenticated operator shell if the scheduled task fails or if an early shutdown is needed. Confirm the exact subscription ID, resource group, ownership tags and inventory before acting. Verify the backup receipt before manual deletion.

~~~powershell
$sub = $pilot.subscriptionId
$rg = $pilot.group
$vm = $pilot.vm
az group show --subscription $sub --name $rg --query "{id:id,tags:tags,location:location}" -o json
az resource list --subscription $sub --resource-group $rg --query "[].{id:id,type:type}" -o table
az vm deallocate --subscription $sub --resource-group $rg --name $vm --no-wait
az vm get-instance-view --subscription $sub --resource-group $rg --name $vm --query "instanceView.statuses[].code" -o tsv
az group delete --subscription $sub --name $rg --yes --no-wait
az group exists --subscription $sub --name $rg
az resource list --subscription $sub --tag "pilotRunId=$($pilot.runId)" --query "[].id" -o tsv
~~~

Confirm **PowerState/deallocated** before group deletion, then poll until the exact group is absent and no inventory remains with the run ID. Inspect for retained unattached disks, IPs or schedules in the subscription. Capture verification output and delayed billing records. When there is no scheduled execution, use the manual check at 13:30 UTC and 09:00 UTC on the applicable days. Escalate failed automation to the pilot owner before the time limits. The normal run aims for about four hours, with a five-hour compute estimate for retries. The 40 allocated hours and 72 retained hours are upper bounds. Cost alerts and Azure's student spending limit are separate controls.
