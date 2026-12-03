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
