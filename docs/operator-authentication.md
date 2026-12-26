# Local operator sign-in

Open the verified loopback candidate at [127.0.0.1:3010](http://127.0.0.1:3010). The edge routes the browser to the private service. The server validates the operator-issued role token and derives the authenticated role from the catalog.

## Paste an issued role token securely

Use PowerShell 7 on the workstation with clipboard history and cross-device clipboard sync disabled. Substitute the protected credential path supplied by the workstation operator:

~~~powershell
$reviewToken = 'D:\path\to\protected\role.token'
Set-Clipboard -Value ([IO.File]::ReadAllText($reviewToken).Trim())
~~~

Paste into **Access token**, select **Sign in**, and clear the clipboard immediately afterward.

~~~powershell
Set-Clipboard -Value ' '
~~~

The local release displays the validated role. Credential values belong only in the protected file and sign-in form. An invalid or expired response can mean that the token expired, was revoked, or was issued for a different release state. Tokens are case-sensitive. Sign-out revokes the current catalog session. Ask the local operator to rotate the needed role if the current credential is inactive. Rotation revokes that principal's previous tokens. Rotation keeps the recorded role and research eligibility and never re-enables a disabled principal. Re-enabling one requires an explicit, authorized reinstatement. A new credential becomes valid only when the operator's command completes. If the command reports an error, the previous credential is unchanged and any new file is void.

## Microsoft Entra sign-in for the private Linux pilot

The optional Entra profile adds the authorization-code flow and secure browser session to the existing catalog API. It keeps the default catalog-token profile available. For Entra, the browser returns only an authorization code and state to a trusted private HTTPS callback. The API verifies the browser binding and one-use state, then exchanges the code with the original PKCE S256 verifier and a server-held certificate assertion. It validates the ID token signature, pinned tenant issuer, exact audience, immutable object ID, nonce and lifetime. Signing keys come from the pinned Microsoft discovery authority, with a bounded refresh on key changes. [Microsoft authorization code flow](https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-auth-code-flow) · [Certificate credentials](https://learn.microsoft.com/en-us/entra/identity-platform/certificate-credentials) · [Microsoft signing key rollover](https://learn.microsoft.com/en-us/entra/identity-platform/signing-key-rollover)

An approved tenant and object ID map to one enabled catalog principal. The catalog assigns the role and provides the same document authorization and revocation checks used by local tokens. Research principals are ineligible. The API stores the opaque session's digest and issues a Secure, HttpOnly, SameSite=Strict cookie that expires within 15 minutes or at the earlier identity-token expiry. It checks Origin and a custom header on state-changing cookie requests. A non-credential session tag binds each authenticated request to the identity displayed in that tab. The app cancels work when the session is rejected or the user signs out. Sign-out revokes the catalog session and records an audit event. Provider tokens are never delivered to the browser. Microsoft session lifetime and directory disablement remain distinct from local expiry. An operator can revoke the local principal when immediate cut-off is needed: stop the API, run `python -m secure_release.state revoke ROOT SUBJECT` in the verified image, and start the API again. The account may stay in `bindings` or be taken out, even if it is the only one: the API starts, that account stays blocked, and the other accounts keep working. The log gives only the number of blocked accounts. A list with an unknown account, a research account or a conflicting binding still stops the start. An unknown name in the `revoke` command is an error. Re-enabling the principal then needs a reinstatement with the `administrative-disable` basis. [Microsoft identity claims guidance](https://learn.microsoft.com/en-us/entra/identity-platform/claims-validation)

### Private topology and approval

1. Confirm an eligible existing workforce directory, app-registration rights and the tenant's user-consent policy for basic OpenID Connect sign-in. Microsoft lists Entra ID Free as included with Azure. The profile requests only `openid profile`. An assigned user, the approved catalog subject and certificate credential are sufficient for the application design. Remove any unused default API permission such as `User.Read` from the proposed registration. The operator must approve any necessary tenant-side consent. Student subscription access alone does not establish those directory rights. [Registration prerequisites](https://learn.microsoft.com/en-us/entra/identity-platform/quickstart-register-app) · [Entra licensing](https://learn.microsoft.com/en-us/entra/fundamentals/licensing)
2. Obtain approval to register a single-tenant confidential **Web** application with the exact redirect URI `https://127.0.0.1:3030/auth/entra/callback`. Register only the approved HTTPS callback. The operator browser uses `https://127.0.0.1:3030` through SSH local forwarding `-L 127.0.0.1:3030:127.0.0.1:3010`. The VM publishes its TLS listener on 127.0.0.1:3010 only. Its edge proxy checks the exact external Host, and Next.js and FastAPI listen inside the private container network namespace. Use a trusted certificate with IP SAN `127.0.0.1` in the operator browser. [Microsoft redirect URI rules](https://learn.microsoft.com/en-us/entra/identity-platform/reply-url)
3. Approve the immutable Entra tenant, application and user object IDs, the enabled catalog principal and certificate handling. Upload only the public Entra client certificate to the approved application registration. On the VM, stage separate protected directories for the assertion and TLS credentials. Supply the directory paths as `RAG_ENTRA_API_DIR` and `RAG_ENTRA_TLS_DIR`. Set ownership and permissions so the Entra files can be read only by the operator and API identity (UID/GID 10001) and the TLS files only by the operator and edge identity (UID/GID 101). Keep the directories outside the checkout, release archives, research evidence and backups that do not explicitly cover this material.
4. The API directory contains `config.json`, `client-cert.pem` and `client-key.pem`. Its JSON fields are `tenant_id`, `client_id` and `bindings`. The `bindings` object maps approved immutable Entra user GUIDs to enabled local catalog subject names. The client key must be a matching RSA PEM of at least 2048 bits. The TLS directory contains `tls-cert.pem` and `tls-key.pem`. Use a separate TLS key and certificate.
5. Merge `secure_release/compose.entra.yaml` with the checksummed base `compose.yaml`. For the private guest systemd deployment, install the reviewed overlay as `compose.override.yaml` beside `compose.yaml` and the reviewed `nginx-entra.conf` in the same directory. Keep the approved loopback port at 3010. The TLS edge's health probe runs on an internal loopback listener. The API checks its read-only configuration at startup without contacting Microsoft.
6. Before activating the profile, apply and verify the scoped identity egress policy in the private pilot runbook. The application accesses only pinned HTTPS endpoints at `login.microsoftonline.com`. It ignores proxy environment settings and disallows HTTP redirects. Inference stays local. Use one broker process for browser-bound, one-use pending state.

The operator must accept the exact callback, existing directory eligibility and rights, registration and consent, approved binding, TLS trust, certificate handling and live Azure pilot together before tenant changes or provisioning. Live acceptance includes browser callback and session expiry, catalog role enforcement, revocation and recovery, constrained inbound and outbound connectivity, and redacted logs. Include the dedicated client's certificate revocation and application and service-principal cleanup with the pilot lifecycle. The temporary December 2026 pilot verified live session issuance and expiry. It also recorded an unexpected tenant-wide consent grant that was removed and verified absent, and a disk/IP retention breach. The pilot was torn down. This optional profile requires separate approval and review before future tenant use.

### Run the local mock verification

The optional hash-pinned Windows amd64 Python 3.11 identity lock installs to the private D: runtime. From the repository root:

~~~powershell
$ragIdentityRuntime = (Resolve-Path '..\.engineering-runtime').Path
$ragIdentityDeps = Join-Path $ragIdentityRuntime 'identity-dependencies'
$ragPython = '..\Governed-RAG-System\.venv\Scripts\python.exe'
$env:TMP = Join-Path $ragIdentityRuntime 'tmp'
$env:TEMP = $env:TMP
& $ragPython -m pip install --require-hashes --only-binary=:all: --target $ragIdentityDeps --cache-dir (Join-Path $ragIdentityRuntime 'identity-pip-cache') -r requirements-identity.lock
$env:PYTHONPATH = $ragIdentityDeps
$env:PYTHON_DOTENV_DISABLED = '1'
$env:EMBEDDING_BACKEND = 'local'
& $ragPython -B -m unittest discover -s tests -p 'test_entra*.py' -v
~~~

The fixtures exercise real RSA signing and a mocked Microsoft HTTP transport, including code exchange, signing-key rotation, origin checks, stale-session rejection and audited revocation. They use generated fixture keys and synthetic catalog data.
