param(
    [Parameter(Mandatory)]
    [ValidateSet('BuildUi', 'ServeApi', 'ServeUi')]
    [string]$Action
)

$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$workspace = Split-Path -Parent $repo
$runtime = Join-Path $workspace '.operation-09-runtime'
$python = Join-Path $runtime 'venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    $python = Join-Path $workspace 'Governed-RAG-System\.venv\Scripts\python.exe'
}
$env:GOVERNED_RAG_UI_BUILD = 'operation09'
$env:GOVERNED_RAG_PROFILE = 'operation08'
$env:PYTHON_DOTENV_DISABLED = '1'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:EMBEDDING_BACKEND = 'local'
$env:ANONYMIZED_TELEMETRY = 'False'
$env:NEXT_TELEMETRY_DISABLED = '1'
$env:TEMP = Join-Path $runtime 'tmp'
$env:TMP = $env:TEMP
$env:TMPDIR = $env:TEMP
$env:NPM_CONFIG_CACHE = Join-Path $runtime 'npm-cache'
$env:CHROMA_PATH = Join-Path $runtime 'unused-legacy-store'
$env:GOVERNED_RAG_LOG_DIR = Join-Path $runtime 'logs'
$env:GOVERNED_RAG_RESEARCH_DIR = Join-Path $workspace 'Research_Evidence'
$env:BACKEND_API_BASE_URL = 'http://127.0.0.1:8009'
Remove-Item Env:OP07_MODE,Env:OP07_APPROVED,Env:OP08_APPROVED,Env:OPENAI_API_KEY,Env:ANTHROPIC_API_KEY -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force -Path $env:TEMP | Out-Null

Push-Location -LiteralPath $repo
try {
    switch ($Action) {
        'BuildUi' {
            & node 'node_modules/next/dist/bin/next' build
            if ($LASTEXITCODE -ne 0) { throw 'Operation 09 frontend build failed.' }
            $assets = Join-Path $repo '.next-operation09\standalone\.next-operation09\static'
            New-Item -ItemType Directory -Path $assets -Force | Out-Null
            Copy-Item -Path '.next-operation09\static\*' -Destination $assets -Recurse -Force
        }
        'ServeApi' { & $python -m uvicorn api.main:app --host '127.0.0.1' --port '8009' }
        'ServeUi' {
            $env:HOSTNAME = '127.0.0.1'
            $env:PORT = '3009'
            & node '.next-operation09/standalone/server.js'
        }
    }
    if ($LASTEXITCODE -ne 0) { throw "Operation 09 $Action failed ($LASTEXITCODE)." }
} finally {
    Pop-Location
}
