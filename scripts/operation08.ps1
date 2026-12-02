param(
    [Parameter(Mandatory)]
    [ValidateSet('Prepare', 'RenewIdentities', 'ServeApi', 'BuildUi', 'ServeUi')]
    [string]$Action,
    [switch]$Hosted
)
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$workspace = Split-Path -Parent $repo
$runtime = Join-Path $workspace '.operation-08-runtime'
$python = Join-Path $workspace 'Governed-RAG-System\.venv\Scripts\python.exe'
$env:GOVERNED_RAG_PROFILE = 'operation08'
$env:EMBEDDING_BACKEND = 'local'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:CHROMA_PATH = Join-Path $runtime 'legacy-path-placeholder'
$env:GOVERNED_RAG_LOG_DIR = Join-Path $runtime 'audit'
$env:GOVERNED_RAG_RESEARCH_DIR = Join-Path $workspace 'Research_Evidence'
$env:BACKEND_API_BASE_URL = 'http://127.0.0.1:8008'
$env:TEMP = Join-Path $runtime 'tmp'
$env:TMP = $env:TEMP
$env:NEXT_TELEMETRY_DISABLED = '1'
$env:npm_config_cache = Join-Path $runtime 'npm-cache'
if (-not $Hosted) { Remove-Item Env:OP08_APPROVED -ErrorAction SilentlyContinue }
Remove-Item Env:OP07_APPROVED -ErrorAction SilentlyContinue

# Refuse to place token files or the mutable trust catalog in a broadly readable/writable directory.
$item = Get-Item -LiteralPath $runtime -Force
$allowed = @([Security.Principal.WindowsIdentity]::GetCurrent().User.Value, 'S-1-5-18', 'S-1-5-32-544')
$acl = Get-Acl -LiteralPath $runtime
$rules = @($acl.GetAccessRules($true,$true,[Security.Principal.SecurityIdentifier]))
if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
    -not $acl.AreAccessRulesProtected -or
    @($rules | Where-Object { $_.IdentityReference.Value -notin $allowed }).Count) {
    throw 'Secure the dedicated Operation 08 runtime directory before running this profile.'
}
New-Item -ItemType Directory -Path $env:TEMP -Force | Out-Null
function Invoke-Python {
    & $python @args
    if ($LASTEXITCODE -ne 0) { throw "Operation 08 Python command failed ($LASTEXITCODE)." }
}

Push-Location -LiteralPath $repo
try {
    switch ($Action) {
        'Prepare' { Invoke-Python -m enterprise prepare }
        'RenewIdentities' {
            $directory = Join-Path $runtime ('identity-' + [guid]::NewGuid().ToString('N'))
            New-Item -ItemType Directory -Path $directory | Out-Null
            foreach ($role in @('public','employee','manager','auditor','engineering','executive','admin')) {
                $options = @('-m','enterprise','rotate',"op08-$role",$role,'--output',(Join-Path $directory "op08-$role.token"))
                if ($role -in @('engineering','manager','auditor','admin')) { $options += '--research' }
                Invoke-Python @options
            }
            Set-Content -LiteralPath (Join-Path $runtime 'identity-directory.txt') -Value $directory -Encoding ascii
        }
        'ServeApi' { Invoke-Python -m uvicorn api.main:app --host '127.0.0.1' --port '8008' }
        'BuildUi' {
            & node 'node_modules/next/dist/bin/next' build
            if ($LASTEXITCODE -ne 0) { throw "Operation 08 frontend build failed ($LASTEXITCODE)." }
        }
        'ServeUi' {
            & node 'node_modules/next/dist/bin/next' start --hostname '127.0.0.1' --port '3008'
            if ($LASTEXITCODE -ne 0) { throw "Operation 08 frontend failed ($LASTEXITCODE)." }
        }
    }
} finally {
    Pop-Location
}
