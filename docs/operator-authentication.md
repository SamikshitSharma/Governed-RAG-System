# Local operator sign-in

Open [the local Atelier](http://127.0.0.1:3010). The UI forwards sign-in to the local API on 127.0.0.1:8010. It requires the role token referenced by the secured identity-directory pointer. The server derives the role from the token. The token is case-sensitive and has no prefix.

## Paste an issued role token securely

Use PowerShell 7 on the workstation with Windows clipboard history and cross-device clipboard sync off. The example uses the issued Admin role token. Use the filename for your issued role.

~~~powershell
$ragRoot = 'D:\All_Projects\Project-1 (Governed RAG)'
$ragRuntime = (Resolve-Path -LiteralPath (Join-Path $ragRoot '.operation-08-runtime')).Path
$ragPointer = Join-Path $ragRuntime 'identity-directory.txt'
$ragIdentity = (Resolve-Path -LiteralPath ([IO.File]::ReadAllText($ragPointer).Trim())).Path
if (-not $ragIdentity.StartsWith($ragRuntime + '\', [StringComparison]::OrdinalIgnoreCase)) {
    throw 'Unexpected Governed RAG identity directory.'
}
$ragTokenFile = Join-Path $ragIdentity 'op08-admin.token'
Set-Clipboard -Value ([IO.File]::ReadAllText($ragTokenFile).Trim())
~~~

Paste into **Access token** and select **Sign in**. Overwrite the local clipboard after use.

~~~powershell
Set-Clipboard -Value ' '
~~~

An invalid or expired response can mean that the token has expired, was revoked at sign-out, or came from an earlier identity directory. Recheck the pointer and make sure the page uses port 3010. A status-only check keeps the bearer value out of the console.

~~~powershell
$ragHeaders = @{ Authorization = 'Bearer ' + [IO.File]::ReadAllText($ragTokenFile).Trim() }
try {
    $ragReply = Invoke-WebRequest -NoProxy -Uri 'http://127.0.0.1:3010/api/session' -Headers $ragHeaders -SkipHttpErrorCheck -TimeoutSec 5
    [int]$ragReply.StatusCode
} finally {
    Remove-Variable ragHeaders -ErrorAction SilentlyContinue
}
~~~

A 200 confirms the token currently maps to an active principal. A 401 requires checking the current token or requesting an operator renewal. Sign-out revokes the current session, so that same token cannot sign in again. Operator-issued catalog tokens expire after at most eight hours. When only one role needs renewal, use the catalog operator's role-scoped rotation after confirming that it has no valid session that must be retained. Rotation revokes all prior tokens for that principal. The bulk identity renewal launcher rotates all its provisioned roles and is appropriate only when all those roles need renewal.

## Local Microsoft Entra identity implementation

`enterprise.entra_identity.EntraIdentity` implements the provider-independent part of single-tenant Entra sign-in. It keeps up to 128 browser-bound authorization attempts in memory for five minutes. The caller obtains the state, nonce and PKCE S256 challenge from `begin()` and passes the callback state, browser binding and code to `complete()`. The broker consumes state once and passes the code, original verifier and configured HTTPS redirect URI to the injected server-side exchange adapter.

The broker checks the ID token signature with a configured RS256 key and validates issuer, exact audience, tenant, nonce, lifetime and immutable object ID. A trusted operator explicitly binds the tenant/object pair to an existing enabled catalog principal. Role assignment comes from the catalog and research-enabled principals are ineligible. The broker saves only an opaque session's digest, caps its lifetime at 15 minutes and at the identity token's expiry, and commits issuance with an audit record. The normal catalog API checks the session, including expiry and revocation, on each request. [Microsoft ID token claims](https://learn.microsoft.com/en-us/entra/identity-platform/id-token-claims-reference)

The optional Windows amd64 Python 3.11 lock installs the fixture dependencies in a separate D: directory. Run the commands from the repository root.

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
& $ragPython -B -m unittest discover -s tests -p test_entra_identity.py -v
~~~

The fixtures simulate the exchange, sign identity tokens with temporary local RSA keys and exercise the normal API endpoints with the resulting catalog sessions. The Linux pilot continues to use catalog-issued operator tokens. It excludes the optional identity package and exchange adapter.

## Requirements for live Microsoft Entra sign-in

The current pilot accepts catalog-issued credentials. Entra sign-in requires a separately approved application registration, a browser callback and an integration with the local session issuer. The following design preserves the private SSH tunnel and the catalog's document authorization rules.

1. Register a single-tenant confidential Web application in the operator's workforce directory. First confirm app-registration rights, an approved user object and the tenant's policy for consent. Microsoft lists Entra ID Free as included with Azure. This design requests basic sign-in and specifies no premium feature, paid tenant or Microsoft Graph permission. The student subscription alone does not establish directory privileges. [Registration prerequisites](https://learn.microsoft.com/en-us/entra/identity-platform/quickstart-register-app) · [Entra licensing](https://learn.microsoft.com/en-us/entra/fundamentals/licensing)
2. Use a trusted TLS endpoint on the workstation that forwards the callback through the SSH tunnel. Register one explicit Web redirect URI, for example `https://127.0.0.1:3030/auth/entra/callback`. The existing HTTP edge needs this TLS termination and a certificate trusted by the operator before use. Only the browser follows the redirect. The VM needs outbound HTTPS access to the pinned Microsoft tenant authority for code exchange and signing-key discovery. [Redirect URI rules](https://learn.microsoft.com/en-us/entra/identity-platform/reply-url) · [OpenID Connect endpoints](https://learn.microsoft.com/en-us/entra/identity-platform/v2-protocols-oidc)
3. Supply the confidential-client code exchange with a supported identity library and configure signing-key rotation from the trusted single-tenant authority. Keep the certificate private key server-side. Connect the TLS callback to the broker, deliver its browser binding in a protected cookie and keep codes and tokens out of access logs. The local pending-attempt store requires a single broker process unless replaced with a shared atomic store. [Microsoft authorization code flow](https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-auth-code-flow) · [Certificate credentials](https://learn.microsoft.com/en-us/entra/identity-platform/certificate-credentials)
4. Confirm the tenant directory policy and operator-authorized identity bindings. The broker issues a session only for an enabled mapped catalog principal and leaves catalog permissions unchanged. [Microsoft identity claims guidance](https://learn.microsoft.com/en-us/entra/identity-platform/claims-validation)
5. Keep provider tokens and the internal API bearer on the server. The browser receives an opaque, session-scoped HttpOnly, Secure, SameSite cookie. Apply CSRF protection and origin checks to state-changing operations. Revoke the catalog session on sign-out and enforce its existing maximum lifetime. Direct API routes continue to require the catalog principal. The UI must discard in-flight responses when changing identities. Account disablement in Entra may precede local expiry, so live acceptance must measure that interval and verify the operator's local revocation path.

Live sign-in acceptance requires separately authorized tenant registration, approved consent, certificate configuration, a browser callback and validation through the tunnel. Check tenant disablement propagation and the absence of credentials in browser storage and logs. Record the tenant's license and consent decision privately.
