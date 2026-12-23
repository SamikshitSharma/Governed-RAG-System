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
3. Use the verified API image to run **python -m secure_release.state seed CATALOG LEDGER EVIDENCE TARGET** in an isolated local preparation environment. The intended cloud-demonstration release serves the public GOV.UK corpus: use the unmodified catalog that `scripts/public-corpus.ps1 -Action Prepare` published, with the latest authoritative ledger. The tool accepts only the pinned snapshot at its first generation. It also compares every record in its own copy with a pinned identity derived from the frozen source, and rebuilds the retrieval index to check every stored chunk and vector, so an incomplete or edited catalog is refused even when its recorded digest is right. If a seed is refused, publish the corpus again into an empty catalog. The documents travel inside the catalog, with their GOV.UK source, licence, revision dates and simulated access classes. The research results describe the synthetic corpus, so a public release holds none and its Research view reports them as unavailable. The EVIDENCE argument is still required but not read. The authorized synthetic catalog is also accepted, with the same checks. Its learned vectors are not checked, because they cannot be rebuilt offline and this release never reads them. For it, the tool verifies allowed research inputs and projects them to one aggregate artifact. It revokes every copied session, disables every copied identity and records each previously enabled one as held. Issue pilot-specific tokens with **python -m secure_release.state issue ROOT SUBJECT ROLE OUTPUT** to a separate private directory. Issue provisions a new subject or rotates an enabled one with its recorded role. It never re-enables a held or revoked principal. To cut one identity off, stop the API and run **python -m secure_release.state revoke ROOT SUBJECT**. It disables the principal and ends its sessions, and it reports an error for a name that does not exist. No provider keys, SDKs, proof archives or raw evidence are needed.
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
python acceptance-workload.py exercise --corpus public --credentials $fixtureTokens --ca $tlsTrust --receipt $exerciseReceipt
python acceptance-workload.py recheck --corpus public --credentials $fixtureTokens --ca $tlsTrust --earlier-receipt $exerciseReceipt --receipt $containerRestartReceipt
python acceptance-workload.py recheck --corpus public --credentials $fixtureTokens --ca $tlsTrust --earlier-receipt $exerciseReceipt --receipt $vmRestartReceipt
~~~

Collect actual container start timestamps and VM restart evidence separately. Re-run the recheck after each observed restart. Name the corpus that the release must serve: `--corpus public`, or `--corpus synthetic`, which is the default. The workload checks that corpus, its attribution and access classes when it is public, server-assigned fixture roles, governed decisions and their durable records, evidence and audit details that are withheld after their document is deleted, version history, catalog audit and durable deletion. It writes status, IDs and catalog generation without credential or document content. Its disposable document stays in the history and audit as deleted, so seed a fresh state afterwards if the demonstration should start clean.

## Back up, roll back and tear down

- Stop the API for maintenance. Run **python -m secure_release.state backup SOURCE TARGET** inside the verified image with the state and private backup destination mounted. It snapshots the catalog, including its decision records, and the ledger, checks integrity and records their hashes. Run **python backup_archive.py seal BACKUP BACKUP.cms RECIPIENT_CERT** with the operator's RSA recipient certificate. The helper uses OpenSSL 3 CMS with RSA-OAEP SHA-256 and AES-256-GCM. Transfer the ciphertext over the authenticated SSH connection. Keep the recipient private key on the operator workstation.
- Run **python backup_archive.py open BACKUP.cms NEW_DIRECTORY RECIPIENT_CERT PRIVATE_KEY** from the protected operator directory. Verify SQLite integrity, the catalog state and the accounting watermark using the pinned release runtime before attesting to restore verification. Decryption and manifest validation stage in a new protected directory. A failed verification prevents the output directory from being published.
- Roll back to an approved, schema-compatible application image while keeping current catalog and identity state. **Operational restore is disabled in this release.** Restoring a backup into service needs the authoritative current identity state, and this local architecture cannot reliably tell the live state apart from a stale copy of it. A stale copy could reopen revoked or retired identities, so no backup is restored into an operational instance. There is no `restore` command, and the restore function refuses. Backups can be taken and verified, and documents lost since the last good live state must be re-entered through the normal document workflow. Re-enable seeded principals only one at a time, with **python -m secure_release.state reinstate ROOT SUBJECT ROLE OUTPUT --basis recovery-hold --authorization REFERENCE --rationale TEXT**. The role must be the recorded role, research eligibility is not restored and earlier credentials stay revoked. The audit records the basis, authorization reference and rationale. Reinstating a revoked principal requires **--basis administrative-disable** and its own recorded approval. Keep provider dispatch disabled.
- If the current state itself is lost, a backup cannot show the administrative decisions made after it, and nothing in this system can establish them. Backup-only recovery is therefore **unsupported as a return to service**. **python -m secure_release.state recover BACKUP TARGET** builds a quarantined copy from the verified backup for inspection and verification only. It revokes every session, disables every principal, records no recovery holds and removes research eligibility. The quarantine is permanent: issue, rotate and reinstate always refuse, Entra sign-in stays closed, the server refuses to start on it, and seed refuses it as a source. To return to service, seed a new release state from an approved source catalog and provision each identity afresh from the operator's own records. Documents from the backup are not carried into the new state.
- Seed refuses any source catalog that has been release state: a live, backed-up, restored or recovered catalog, or a copy of one taken out of its directory. These are recognised by their backup or quarantine marks, recovery holds or release audit actions. One case cannot be recognised: a catalog seeded by release tooling older than this candidate and then copied out of its state directory. Never use one as a seed source.
- The server, `issue`, `reinstate`, `revoke` and `backup` accept only a state that carries this release's own seed record, which names the publication that `seed` verified. They refuse a backup copy, a quarantined recovery, any directory that holds a `backup-sha256.json`, even a damaged one, and any state without the complete seed record, including one seeded by an earlier candidate that did not verify its content. Backups made by earlier release tooling have no mark inside the catalog, so a copy that lost its manifest looks the same as an earlier live state and both are refused. `bootstrap-guest.sh` stops before touching the disk if `pilot-seed` holds a backup manifest. Earlier backups can still be verified, and `recover` still turns them into a quarantined copy for inspection. To keep using data from an earlier live state, seed a new release state from an approved source catalog. To archive the earlier state first, back it up with the image that created it.
- These checks catch mistakes and stale copies. They don't stop someone who can edit the state files, who is already the trusted operator.
- **Historical recovery evidence is not a current capability.** The Operation 10 Azure pilot backup receipts (**restoreVerified**) and earlier `verify_state.py` runs exercised an earlier candidate's restore path. They attest that an encrypted backup could be decrypted, verified and reopened at that time. For this candidate, **restoreVerified** means only that the backup was opened and verified, for example through a quarantined `recover`. It does not mean the backup was restored into service.
- A role credential is published only if the command exits successfully. Issue, rotate and reinstate prepare every catalog change and the audit row in one uncommitted transaction, write the credential to a new private staging directory beside OUTPUT, sync it, hard-link it to OUTPUT and only then commit. A hard link never replaces an existing OUTPUT, and nothing removes OUTPUT afterwards. A failure before commit leaves the identity state, previous credentials and audit unchanged. If an error is reported after OUTPUT appears, the file is void: discard it and rerun into a new file. The handoff directory must support hard links. Ext4, XFS and NTFS do, and a filesystem without them fails closed. A `.handoff-*.staging` directory left by an interrupted attempt contains no valid credential and can be deleted after inspection.
- The CLI's trusted-operator model records an authorization reference and rationale as audit metadata only. It provides no dual control, no authenticated approver and no personal attribution. Whoever runs the state commands in the verified image with the mounted state is trusted. Keep approvals in the project's own record.
- Public use requires separate Entra OIDC approval and verification, including PKCE, exact TLS redirects, signature, issuer, audience, expiry, nonce and server-owned roles keyed by tenant and immutable object ID. Verify consent, licensing, revoke behavior, and network isolation before exposure.

**GR-DESIGN-001** was independently accepted on 22 December 2026 for the exact local candidate recorded in its evidence. That acceptance does not cover release images or deployment. Keep PR #1 open until engineering acceptance and the owner's integration approval.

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
