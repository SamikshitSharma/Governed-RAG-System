# Operation 09 local application

The development launcher serves the UI on 127.0.0.1:3009 and the API on 127.0.0.1:8009. It uses the active Operation 08 catalog and runs local inference. The separate build, logs and caches live on D:. Historical launchers and snapshots use their own locations.

Use the pinned environment on Windows x64 and CPython 3.11.9. Set temporary and package cache paths on D: before installation. From the checkout:

```powershell
py -3.11 -m venv ..\.operation-09-runtime\venv
& '..\.operation-09-runtime\venv\Scripts\python.exe' -m pip install -r requirements-test.txt -c constraints-win-py311.txt
& '..\.operation-09-runtime\venv\Scripts\python.exe' -m pip check
npm ci
.\scripts\operation09.ps1 -Action BuildUi
```

In separate PowerShell terminals, run:

```powershell
.\scripts\operation09.ps1 -Action ServeApi
.\scripts\operation09.ps1 -Action ServeUi
```

Use the private Operation 08 token provisioned for your role. Renew expired identities with the Operation 08 launcher. Sign-out in the mutable profile requests server revocation and reports whether it was confirmed. When the backend is unavailable the browser still clears its session, and the operator can revoke the token through the catalog CLI.

Use **Knowledge Base** to search active documents and open a row for its stable identity and current version. Admin can upload fictional UTF-8 TXT or explicitly replace, reclassify or delete a selected version. A version conflict refreshes the inventory and requires a fresh selection. Deletion removes the document from retrieval. The restricted catalog retains historical data. Admin and Auditor can read authorized version metadata and the administrative mutation audit.

The **Research Laboratory** reads digest-verified aggregates and is read-only. It displays the frozen exploratory comparison, completed live development samples, and the provisional expanded benchmark. Query results show the actual inference and verification mode. The Operation 09 launcher starts with the hosted provider path disabled.

The Windows constraints pin the application and test dependency graph. The Anthropic SDK uses HTTPX2, and the OpenAI adapter uses HTTPX. Both transport packages are declared in the manifests where the project requires them. Linux container dependency resolution and deployment require separate validation.
