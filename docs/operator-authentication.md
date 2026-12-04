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

## Proposed Microsoft Entra sign-in for the private pilot

The current pilot accepts catalog-issued credentials. Entra sign-in requires a separately approved application registration, a browser callback and an integration with the local session issuer. The following design preserves the private SSH tunnel and the catalog's document authorization rules.

1. Register a single-tenant confidential Web application in the operator's workforce directory. First confirm app-registration rights, an approved user object and the tenant's policy for consent. Microsoft lists Entra ID Free as included with Azure. This design requests basic sign-in and specifies no premium feature, paid tenant or Microsoft Graph permission. The student subscription alone does not establish directory privileges. [Registration prerequisites](https://learn.microsoft.com/en-us/entra/identity-platform/quickstart-register-app) · [Entra licensing](https://learn.microsoft.com/en-us/entra/fundamentals/licensing)
2. Use a trusted TLS endpoint on the workstation that forwards the callback through the SSH tunnel. Register one explicit Web redirect URI, for example `https://127.0.0.1:3030/auth/entra/callback`. The existing HTTP edge needs this TLS termination and a certificate trusted by the operator before use. Only the browser follows the redirect. The VM needs outbound HTTPS access to the pinned Microsoft tenant authority for code exchange and signing-key discovery. [Redirect URI rules](https://learn.microsoft.com/en-us/entra/identity-platform/reply-url) · [OpenID Connect endpoints](https://learn.microsoft.com/en-us/entra/identity-platform/v2-protocols-oidc)
3. Implement authorization code flow with PKCE S256 in a supported identity library. Store one-use state, nonce, verifier and expiry on the server. Bind them to the initiating browser and consume them on callback. Keep the confidential-client certificate private key server-side. Verify the ID token's signature through the expected authority and its issuer, audience, lifetime and nonce. Keep codes and tokens out of access logs. [Microsoft authorization code flow](https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-auth-code-flow) · [ID tokens](https://learn.microsoft.com/en-us/entra/identity-platform/id-tokens) · [Certificate credentials](https://learn.microsoft.com/en-us/entra/identity-platform/certificate-credentials)
4. Join the verified immutable tenant ID and user object ID to an explicitly provisioned, enabled catalog principal. Read its application role and research entitlement from the catalog. A new session issuer must check that mapping atomically without changing roles, enabling disabled principals or granting research eligibility. The operator-only `Catalog.rotate` changes provisioning state and is unsuitable for this callback. Unknown identities receive no application session. [Microsoft identity claims guidance](https://learn.microsoft.com/en-us/entra/identity-platform/claims-validation)
5. Keep provider tokens and the internal API bearer on the server. The browser receives an opaque, session-scoped HttpOnly, Secure, SameSite cookie. Apply CSRF protection and origin checks to state-changing operations. Revoke the catalog session on sign-out and enforce its existing maximum lifetime. Direct API routes continue to require the catalog principal. The UI must discard in-flight responses when changing identities. Account disablement in Entra may precede local expiry, so live acceptance must measure that interval and verify the operator's local revocation path.

Before enabling this integration, verify a real approved sign-in through the tunnel, a wrong or unmapped identity, expired and reused callbacks, revocation across restart, and the absence of tokens in browser storage and logs. Record the tenant's actual license and consent decision privately. Entra sign-in remains unimplemented pending that authorization and deployment work.
