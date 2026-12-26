param(
    [Parameter(Mandatory)]
    [ValidateSet('BuildUi', 'ServeApi', 'ServeUi')]
    [string]$Action,
    [switch]$Atelier
)

$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$workspace = Split-Path -Parent $repo
$build = if ($Atelier) { 'operation09d' } else { 'operation09' }
$dist = ".next-$build"
$runtime = Join-Path $workspace $(if ($Atelier) { '.operation-09d-runtime' } else { '.operation-09-runtime' })
$apiPort = if ($Atelier) { '8010' } else { '8009' }
$uiPort = if ($Atelier) { '3010' } else { '3009' }
$python = Join-Path $workspace '.operation-09-runtime\venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    $python = Join-Path $workspace 'Governed-RAG-System\.venv\Scripts\python.exe'
}
$env:GOVERNED_RAG_UI_BUILD = $build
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
$env:BACKEND_API_BASE_URL = "http://127.0.0.1:$apiPort"
Remove-Item Env:OP07_MODE,Env:OP07_APPROVED,Env:OP08_APPROVED,Env:OPENAI_API_KEY,Env:ANTHROPIC_API_KEY -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force -Path $env:TEMP | Out-Null

Push-Location -LiteralPath $repo
try {
    switch ($Action) {
        'BuildUi' {
            & node 'node_modules/next/dist/bin/next' build
            if ($LASTEXITCODE -ne 0) { throw 'Operation 09 frontend build failed.' }
            $assets = Join-Path $repo "$dist\standalone\$dist\static"
            New-Item -ItemType Directory -Path $assets -Force | Out-Null
            Copy-Item -Path "$dist\static\*" -Destination $assets -Recurse -Force
            $publicAssets = Join-Path $repo "$dist\standalone\public"
            New-Item -ItemType Directory -Path $publicAssets -Force | Out-Null
            Copy-Item -Path 'public\*' -Destination $publicAssets -Recurse -Force
        }
        'ServeApi' { & $python -m uvicorn api.main:app --host '127.0.0.1' --port $apiPort }
        'ServeUi' {
            $env:HOSTNAME = '127.0.0.1'
            $env:PORT = $uiPort
            & node "$dist/standalone/server.js"
        }
    }
    if ($LASTEXITCODE -ne 0) { throw "Operation 09 $Action failed ($LASTEXITCODE)." }
} finally {
    Pop-Location
}
