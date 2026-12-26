param(
    [Parameter(Mandatory)]
    [ValidateSet('Prepare','RenewIdentities','ServeApi','BuildUi','ServeUi','Index','Pilot','Ledger')]
    [string]$Action,
    [string]$OutputFile
)

$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$workspace = Split-Path -Parent $repo
$runtime = Join-Path $workspace '.operation-07-runtime'
$python = Join-Path $workspace 'Governed-RAG-System\.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'The accepted Python environment is unavailable.'
}

$env:OP07_MODE = 'semantic'
$env:EMBEDDING_BACKEND = 'local'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:CHROMA_PATH = Join-Path $runtime 'legacy-configuration'
$env:GOVERNED_RAG_LOG_DIR = Join-Path $runtime 'audit'
$env:GOVERNED_RAG_RESEARCH_DIR = Join-Path $workspace 'Research_Evidence'
$env:TEMP = Join-Path $runtime 'tmp'
$env:TMP = $env:TEMP
$env:BACKEND_API_BASE_URL = 'http://127.0.0.1:8007'
$env:NEXT_TELEMETRY_DISABLED = '1'
$env:npm_config_cache = Join-Path $runtime 'npm-cache'
New-Item -ItemType Directory -Path $env:TEMP -Force | Out-Null
$pointer = Join-Path $runtime 'identity-directory.txt'

function Invoke-Python {
    & $python @args
    if ($LASTEXITCODE -ne 0) { throw "Operation 07 Python action failed ($LASTEXITCODE)." }
}

Push-Location -LiteralPath $repo
try {
    switch ($Action) {
        'Prepare' { Invoke-Python -m modern_rag local }
        'RenewIdentities' {
            $directory = Join-Path $runtime ('identities-' + [guid]::NewGuid().ToString('N'))
            Invoke-Python 'scripts/provision_local_identities.py' $directory
            Set-Content -LiteralPath $pointer -Value $directory -Encoding ascii
        }
        'ServeApi' {
            if (-not (Test-Path -LiteralPath $pointer -PathType Leaf)) { throw 'Run RenewIdentities first.' }
            $directory = (Get-Content -LiteralPath $pointer -Raw).Trim()
            $env:GOVERNED_RAG_IDENTITY_FILE = Join-Path $directory 'identities.json'
            Invoke-Python -m uvicorn api.main:app --host '127.0.0.1' --port '8007'
        }
        'BuildUi' {
            & node 'node_modules/next/dist/bin/next' build
            if ($LASTEXITCODE -ne 0) { throw "Operation 07 frontend build failed ($LASTEXITCODE)." }
        }
        'ServeUi' {
            & node 'node_modules/next/dist/bin/next' start --hostname '127.0.0.1' --port '3007'
            if ($LASTEXITCODE -ne 0) { throw "Operation 07 frontend failed ($LASTEXITCODE)." }
        }
        default {
            $command = $Action.ToLowerInvariant()
            if ($OutputFile) {
                Invoke-Python -m modern_rag $command --output $OutputFile
            } else {
                Invoke-Python -m modern_rag $command
            }
        }
    }
} finally {
    Pop-Location
}
