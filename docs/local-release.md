# Local Linux release and immutable research checkout

## Local application

Use the pinned Linux amd64 release contexts. Keep the checkout, build and cache storage, private runtime, and evidence on D:. Use a Docker Linux backend with its disk image on D:. Preserve existing volumes and build state. Use a dedicated synthetic release state directory or volume with catalog, provider ledger snapshot, research projection and release marker. The marker requires the offline-only profile and verifies the snapshot fingerprints.

From the source checkout, with the available release Python environment:

    python -B -m secure_release.stage_contexts D:/path/to/new-private-context
    python -B -m secure_release.state --help

Use the staged Dockerfiles to build changed images with their pinned bases and lockfiles. Verify archive checksums or local OCI image IDs before use. The staging tool records the context file digests. The release `seed` command snapshots an accepted synthetic catalog and ledger and derives the verified research projection. Keep those inputs and the resulting state private. The `issue` command provisions a role credential in a protected handoff directory. Issue or rotate only the needed synthetic role. Verify the isolated state ownership matches the API user before starting Compose.

Set `RAG_EDGE_IMAGE`, `RAG_UI_IMAGE`, `RAG_API_IMAGE` to the verified local images and `RAG_STATE_DIR` to the prepared mounted state. Use `RAG_UI_PORT=3010` and run:

    docker compose -f secure_release/compose.yaml up -d --wait

Check the health endpoint and use `docker compose -f secure_release/compose.yaml port edge 8080` to verify the only published binding is `127.0.0.1:3010`. Check the runtime page for disabled provider dispatch. Access the application at [the local workbench](http://127.0.0.1:3010) using the securely issued role token. [Operator authentication](operator-authentication.md)

For evidence, record image/configuration IDs, the exact context manifest, scan database date and scope, and local Docker runtime checks. Use a disposable synthetic state volume for document lifecycle and restart tests. Do not attach an active production or canonical ledger directory to validation containers. Use the reviewed encrypted backup procedure and independent restore verification for recovery.

## Immutable research checkpoint

Operation 11 was published at `0a49c2f6ff9fde76c526d22178d3e75a79c02a8e`. For future authorized research use a separate private clone under the project on D:, then detach at that exact commit. A sibling clone allows the pinned tool to locate the private `Research_Evidence/Operation_11` tree at its documented location. Keep the research branch/checkpoint separate from the application clone.

    git clone --no-checkout --local ./Governed-RAG-Operation07 ./Governed-RAG-Research
    git -C ./Governed-RAG-Research switch --detach 0a49c2f6ff9fde76c526d22178d3e75a79c02a8e
    git -C ./Governed-RAG-Research status --short

Use the Operation 11 interpreter and dependency environment. Run only the `fingerprint` subcommand before authorization and compare its result with the privately preserved `Operation_11/reviewed-runtime-fingerprint.json`. Investigate a mismatch before any confirmatory dispatch. The archival fingerprint records the reviewed checkout, treatment files, Python, packages and platform. Application presentation changes do not refresh it.

The historical benchmark's exposure requires a separately sourced, genuinely private replacement and independent adjudication. Keep all reviewer materials, labels, raw outputs and approval inputs outside Git. Follow the [replacement evaluation contract](confirmatory-replacement.md) from the detached research checkout.
