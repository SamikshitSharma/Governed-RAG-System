# Local Linux release and immutable research checkout

## Local application

Use the pinned Linux amd64 release contexts. Keep the checkout, build and cache storage, private runtime, and evidence on D:. Use a Docker Linux backend with its disk image on D:. Preserve existing volumes and build state. Use a dedicated release state directory or volume with catalog, provider ledger snapshot, research projection and release marker. The marker requires the offline-only profile and verifies the snapshot fingerprints.

From the source checkout, with the available release Python environment:

    python -B -m secure_release.stage_contexts D:/path/to/new-private-context
    python -B -m secure_release.state --help

Use the staged Dockerfiles to build changed images with their pinned bases and lockfiles. Verify archive checksums or local OCI image IDs before use. The staging tool records the context file digests. The release `seed` command snapshots an approved catalog and ledger. It accepts the public GOV.UK corpus or the synthetic corpus, each only as its exact approved publication. Before the state becomes eligible for service, `seed` compares every record in its own copy with a pinned identity derived from the frozen source, and rebuilds the retrieval index to check every stored chunk and vector. Any missing, added or changed record, classification, chunk or vector is refused and leaves no state behind. The one extra it tolerates is a deleted operator record in the synthetic catalog. Authorized changes after seeding are not affected. The state records which publication was verified, and only a state with that record is served. Learned vectors in the synthetic catalog are not checked, and the release never reads them. A synthetic release also derives the verified research projection; a public release holds no research results. Keep those inputs and the resulting state private. The `issue` command provisions a role credential in a protected handoff directory, or rotates an enabled principal with its recorded role. Issue or rotate only the needed synthetic role. Seeding holds every copied principal. The `reinstate` command re-enables one held or revoked principal only when given its recorded role, the matching `--basis`, an `--authorization` reference and a `--rationale`. The `revoke` command disables one existing principal and ends its sessions. The API holds the state lock while it runs, so stop it before any of these commands. `issue` and `reinstate` commit identity changes only after the credential is published to a new file that does not already exist, so a failed handoff changes nothing. Operational restore is disabled in this release: no backup is restored into service, because the authoritative current identity state cannot be established reliably. `backup` remains. `recover` builds a permanently quarantined copy, for inspection only, that can never be served or issue credentials. A lost current state returns to service only through a new seed from an approved source catalog, as described in the [private pilot runbook](../infra/private-pilot/README.md). Historical Azure pilot restore evidence describes an earlier candidate, not this one. The authorization reference is audit metadata from a trusted operator, not dual control or an authenticated approval. Verify the isolated state ownership matches the API user before starting Compose.

Set `RAG_EDGE_IMAGE`, `RAG_UI_IMAGE`, `RAG_API_IMAGE` to the verified local images and `RAG_STATE_DIR` to the prepared mounted state. Use `RAG_UI_PORT=3010` and run:

    docker compose -f secure_release/compose.yaml up -d --wait

Check the health endpoint and use `docker compose -f secure_release/compose.yaml port edge 8080` to verify the only published binding is `127.0.0.1:3010`. Check the runtime page for disabled provider dispatch. The service records every decision on a question in the state catalog before it responds, and withholds the response if it cannot. See the [catalog runbook](operation08-runbook.md) for what a record holds and how many are kept. Access the application at [the local workbench](http://127.0.0.1:3010) using the securely issued role token. [Operator authentication](operator-authentication.md)

For evidence, record image/configuration IDs, the exact context manifest, scan database date and scope, and local Docker runtime checks. Use a disposable synthetic state volume for document lifecycle and restart tests. Do not attach an active production or canonical ledger directory to validation containers. Use the reviewed encrypted backup procedure and independent backup verification. Operational restore is disabled in this release. A backup can only be verified and recovered as a quarantined copy for inspection. The server, `issue`, `reinstate`, `revoke` and `backup` run only on a state that this release seeded and verified, so backups and live states made by earlier release tooling or earlier candidates are refused.

## Immutable research checkpoint

Operation 11 was published at `0a49c2f6ff9fde76c526d22178d3e75a79c02a8e`. For future authorized research use a separate private clone under the project on D:, then detach at that exact commit. A sibling clone allows the pinned tool to locate the private `Research_Evidence/Operation_11` tree at its documented location. Keep the research branch/checkpoint separate from the application clone.

    git clone --no-checkout --local ./Governed-RAG-Operation07 ./Governed-RAG-Research
    git -C ./Governed-RAG-Research switch --detach 0a49c2f6ff9fde76c526d22178d3e75a79c02a8e
    git -C ./Governed-RAG-Research status --short

Use the Operation 11 interpreter and dependency environment. Run only the `fingerprint` subcommand before authorization and compare its result with the privately preserved `Operation_11/reviewed-runtime-fingerprint.json`. Investigate a mismatch before any confirmatory dispatch. The archival fingerprint records the reviewed checkout, treatment files, Python, packages and platform. Application presentation changes do not refresh it.

The historical benchmark's exposure requires a separately sourced, genuinely private replacement and independent adjudication. Keep all reviewer materials, labels, raw outputs and approval inputs outside Git. Follow the [replacement evaluation contract](confirmatory-replacement.md) from the detached research checkout.
