param(
    [Parameter(Mandatory)]
    [ValidateSet('Prepare', 'RenewIdentities', 'ServeApi', 'BuildUi', 'ServeUi', 'Status')]
    [string]$Action
)
# Local demonstration profile for the authentic public corpus (UK Government Functional Standards, GOV.UK,
# Open Government Licence v3.0). It runs the Operation 08 catalog engine against its OWN catalog directory, so the
# synthetic Alder Circuit catalog, the Demo and Original profiles and every research input stay untouched.
# Access classes are a simulated overlay over public documents. Local extractive inference only; never hosted.
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$workspace = Split-Path -Parent $repo
$secured = Join-Path $workspace '.operation-08-runtime'
$runtime = Join-Path $secured 'public-corpus-v1'
$python = Join-Path $repo '.venv\Scripts\python.exe'
$ports = @(8005, 3005)
$env:GOVERNED_RAG_PROFILE = 'operation08'
$env:GOVERNED_RAG_CATALOG_RUNTIME = $runtime
$env:GOVERNED_RAG_INFERENCE = 'local'
$env:EMBEDDING_BACKEND = 'local'
$env:PYTHON_DOTENV_DISABLED = '1'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:HF_HUB_OFFLINE = '1'
$env:ANONYMIZED_TELEMETRY = 'False'
$env:CHROMA_PATH = Join-Path $runtime 'legacy-path-placeholder'
$env:GOVERNED_RAG_LOG_DIR = Join-Path $runtime 'audit'
$env:BACKEND_API_BASE_URL = "http://127.0.0.1:$($ports[0])"
$env:TEMP = Join-Path $runtime 'tmp'
$env:TMP = $env:TEMP
$env:NEXT_TELEMETRY_DISABLED = '1'
# A separate frontend build directory keeps the Demo, Original and Operation 08 builds untouched.
$env:GOVERNED_RAG_UI_BUILD = 'public-corpus'
$env:npm_config_cache = Join-Path $runtime 'npm-cache'
Remove-Item Env:OP07_APPROVED,Env:OP08_APPROVED,Env:OP07_MODE,Env:OPENAI_API_KEY,Env:ANTHROPIC_API_KEY -ErrorAction SilentlyContinue
# The frozen synthetic research summary belongs to the dissertation profiles; this profile never projects it.
$env:GOVERNED_RAG_RESEARCH_DIR = Join-Path $runtime 'research-summary-not-applicable'

if ($Action -eq 'Status') {
    foreach ($port in $ports) {
        $listening = netstat.exe -ano -p tcp | Select-String "127\.0\.0\.1:$port\s+\S+\s+LISTENING"
        if ($listening) { "127.0.0.1:$port is listening" } else { "127.0.0.1:$port is offline" }
    }
    return
}

# Token files and the mutable catalog live only under the owner-restricted Operation 08 runtime directory.
$allowed = @([Security.Principal.WindowsIdentity]::GetCurrent().User.Value, 'S-1-5-18', 'S-1-5-32-544')
function Assert-Private([string]$Path, [bool]$RequireProtected) {
    $item = Get-Item -LiteralPath $Path -Force
    $acl = Get-Acl -LiteralPath $Path
    $rules = @($acl.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier]))
    if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or ($RequireProtected -and -not $acl.AreAccessRulesProtected) -or
        @($rules | Where-Object { $_.IdentityReference.Value -notin $allowed }).Count) {
        throw "Secure $Path before running the public corpus profile."
    }
}
Assert-Private $secured $true
if (-not (Test-Path -LiteralPath $runtime)) { New-Item -ItemType Directory -Path $runtime | Out-Null }
Assert-Private $runtime $false
New-Item -ItemType Directory -Path $env:TEMP -Force | Out-Null

function Invoke-Python {
    & $python @args
    if ($LASTEXITCODE -ne 0) { throw "Public corpus Python command failed ($LASTEXITCODE)." }
}

Push-Location -LiteralPath $repo
try {
    switch ($Action) {
        'Prepare' {
            Invoke-Python -m enterprise prepare
            Invoke-Python -m enterprise publish-public --output (Join-Path $runtime ('publication-' + [guid]::NewGuid().ToString('N') + '.json'))
        }
        'RenewIdentities' {
            $directory = Join-Path $runtime ('identity-' + [guid]::NewGuid().ToString('N'))
            New-Item -ItemType Directory -Path $directory | Out-Null
            foreach ($role in @('public','employee','engineering','manager','auditor','executive','admin')) {
                Invoke-Python -m enterprise rotate "op08-public-$role" $role --output (Join-Path $directory "op08-public-$role.token")
            }
            Set-Content -LiteralPath (Join-Path $runtime 'identity-directory.txt') -Value $directory -Encoding ascii
            "Demonstration token files are in $directory"
        }
        'ServeApi' { Invoke-Python -m uvicorn api.main:app --host '127.0.0.1' --port ([string]$ports[0]) --no-access-log }
        'BuildUi' {
            # Windows PowerShell 5.1 turns native stderr into errors under Stop; let the exit code decide.
            $ErrorActionPreference = 'Continue'
            & node 'node_modules/next/dist/bin/next' build
            if ($LASTEXITCODE -ne 0) { throw "Frontend build failed ($LASTEXITCODE)." }
        }
        'ServeUi' {
            & node 'node_modules/next/dist/bin/next' start --hostname '127.0.0.1' --port ([string]$ports[1])
            if ($LASTEXITCODE -ne 0) { throw "Frontend failed ($LASTEXITCODE)." }
        }
    }
} finally {
    Pop-Location
}
