param(
    [ValidateSet('Start','Stop','Status','Renew','Build')][string]$Action = 'Status',
    [ValidateSet('Demo','Original')][string]$Profile = 'Demo',
    [switch]$Hosted
)

$ErrorActionPreference = 'Stop'
if ($Hosted) { throw 'Hosted inference is retired for this launcher. Use local mode or an explicitly approved, metered research profile.' }
$repository = Split-Path -Parent $PSScriptRoot
$parent = Split-Path -Parent $repository
$runtime = Join-Path $parent '.operation-05-runtime'
$profileDir = Join-Path $runtime $Profile.ToLowerInvariant()
$temp = Join-Path $runtime 'tmp'
$py = Join-Path $repository '.venv\Scripts\python.exe'
$node = (Get-Command node.exe).Source
$ports = if ($Profile -eq 'Demo') { @(8002, 3002) } else { @(8000, 3000) }
$pidFile = Join-Path $profileDir 'listeners.json'
$credentialPointer = Join-Path $profileDir 'credentials-directory.txt'
# Health checks address 127.0.0.1 only. PowerShell 7 can exclude them from a configured proxy explicitly.
# Windows PowerShell 5.1 has no -NoProxy, and .NET Framework never routes loopback requests through a
# proxy, so the process-wide proxy configuration of a shared host is deliberately left untouched.
$loopback = @{}
if ((Get-Command Invoke-RestMethod).Parameters.ContainsKey('NoProxy')) { $loopback.NoProxy = $true }

function Get-Listener([int]$Port) {
    $record = netstat.exe -ano -p tcp | Select-String "127\.0\.0\.1:$Port\s+\S+\s+LISTENING\s+\d+\s*$" | Select-Object -First 1
    if ($record) { return [int](($record.Line.Trim() -split '\s+')[-1]) }
}

function New-Credentials {
    $directory = Join-Path $profileDir ('identities-' + [guid]::NewGuid().ToString('N'))
    & $py scripts/provision_local_identities.py $directory --hours 48
    if ($LASTEXITCODE) { throw 'Credential provisioning failed.' }
    Set-Content -LiteralPath $credentialPointer -Value $directory
    "Private demo token files are in $directory"
}

function Stop-OwnedListeners {
    if (-not (Test-Path -LiteralPath $pidFile)) { return }
    # Windows PowerShell 5.1 emits a JSON array as one object; wrapping the pipeline in @() would nest it.
    $records = Get-Content -LiteralPath $pidFile -Raw | ConvertFrom-Json
    foreach ($item in @($records)) {
        $bound = Get-Listener $item.port
        if ($bound -ne $item.id) { continue }
        $current = Get-Process -Id $bound -ErrorAction SilentlyContinue
        if ($current -and $current.StartTime.ToUniversalTime().Ticks.ToString() -eq $item.started) {
            Stop-Process -Id $bound
        }
    }
}

if ($Action -eq 'Status') {
    foreach ($port in $ports) {
        $active = Get-Listener $port
        if (-not $active) { "127.0.0.1:$port is offline"; continue }
        $path = if ($port -eq $ports[0]) { '/health' } else { '/api/health' }
        try {
            $status = Invoke-RestMethod "http://127.0.0.1:$port$path" -TimeoutSec 5 @loopback
            "127.0.0.1:$port reports $($status.status)"
        } catch { "127.0.0.1:$port is listening but the health check failed" }
    }
    return
}
if ($Action -eq 'Stop') { Stop-OwnedListeners; return }

New-Item -ItemType Directory -Force -Path $profileDir,$temp | Out-Null
Set-Location -LiteralPath $repository
$env:TEMP = $temp
$env:TMP = $temp
$env:TMPDIR = $temp
$env:NEXT_TELEMETRY_DISABLED = '1'
$env:NPM_CONFIG_CACHE = Join-Path $runtime 'npm-cache'
$env:PYTHON_DOTENV_DISABLED = '1'
$env:EMBEDDING_BACKEND = 'local'
$env:GOVERNED_RAG_PROFILE = if ($Profile -eq 'Demo') { 'synthetic-demo' } else { 'original' }
Remove-Item Env:OP07_MODE,Env:OP07_APPROVED,Env:OP08_APPROVED -ErrorAction SilentlyContinue
$env:ANONYMIZED_TELEMETRY = 'False'
Remove-Item Env:OPENAI_API_KEY,Env:ANTHROPIC_API_KEY -ErrorAction SilentlyContinue
if ($Action -eq 'Renew') { New-Credentials; return }
if ($Action -eq 'Build') {
    if ((Get-Listener 3000) -or (Get-Listener 3002)) { throw 'Stop tracked frontend listeners before replacing the standalone build.' }
    & $node .\node_modules\next\dist\bin\next build
    if ($LASTEXITCODE) { throw 'Frontend production build failed.' }
    return
}
if (Get-Listener $ports[0]) { throw 'Backend port is already in use.' }
if (Get-Listener $ports[1]) { throw 'Frontend port is already in use.' }
if (-not (Test-Path -LiteralPath '.next\standalone\server.js')) { throw 'Run the Build action first.' }

$env:GOVERNED_RAG_INFERENCE = 'local'
if (-not (Test-Path -LiteralPath $credentialPointer)) { New-Credentials }
$credentialDirectory = (Get-Content -LiteralPath $credentialPointer -Raw).Trim()
$env:GOVERNED_RAG_IDENTITY_FILE = Join-Path $credentialDirectory 'identities.json'
& $py -c "import json,os,time; from pathlib import Path; rows=json.loads(Path(os.environ['GOVERNED_RAG_IDENTITY_FILE']).read_bytes()); raise SystemExit(0 if rows and all(r['expires_at']>time.time() for r in rows) else 1)"
if ($LASTEXITCODE) { throw 'The credential registry needs renewal.' }
$env:GOVERNED_RAG_LOG_DIR = Join-Path $profileDir 'audit'
$env:GOVERNED_RAG_RESEARCH_DIR = Join-Path $parent 'Research_Evidence'
$env:CHROMA_PATH = Join-Path $repository 'vector_db'
if ($Profile -eq 'Demo') {
    # Keep historical caches intact. Build the snapshot-timestamp format alongside them.
    $env:CHROMA_PATH = Join-Path $profileDir 'synthetic-demo-v1-snapshot-metadata'
    $inventory = Join-Path $env:CHROMA_PATH 'synthetic-inventory.json'
    if (-not (Test-Path -LiteralPath $inventory)) {
        & $py -c "from experiments.corpus import DATA,read,build_index; import os; from pathlib import Path; build_index(Path(os.environ['CHROMA_PATH']),read(DATA/'corpus-v1.json'))"
        if ($LASTEXITCODE) { throw 'Could not initialize the separate demonstration index.' }
    }
}

$destination = Join-Path $repository '.next\standalone\.next\static'
New-Item -ItemType Directory -Force -Path $destination | Out-Null
Copy-Item -Path '.next\static\*' -Destination $destination -Recurse -Force
$env:HOSTNAME = '127.0.0.1'
$env:PORT = [string]$ports[1]
$env:BACKEND_API_BASE_URL = "http://127.0.0.1:$($ports[0])"
$api = Start-Process -FilePath $py -ArgumentList '-m','uvicorn','api.main:app','--host','127.0.0.1','--port',([string]$ports[0]),'--no-access-log' -WorkingDirectory $repository -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $profileDir 'backend.stdout.log') -RedirectStandardError (Join-Path $profileDir 'backend.stderr.log')
$ui = Start-Process -FilePath $node -ArgumentList 'server.js' -WorkingDirectory (Join-Path $repository '.next\standalone') -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $profileDir 'frontend.stdout.log') -RedirectStandardError (Join-Path $profileDir 'frontend.stderr.log')
$listeners = [System.Collections.Generic.List[object]]::new()
foreach ($port in $ports) {
    $bound = $null
    for ($attempt = 0; $attempt -lt 35; $attempt++) {
        $bound = Get-Listener $port
        if ($bound) { break }
        Start-Sleep -Milliseconds 350
    }
    if ($bound) {
        $launcher = if ($port -eq $ports[0]) { $api.Id } else { $ui.Id }
        $process = Get-Process -Id $bound
        $owned = $bound -eq $launcher
        if (-not $owned -and $port -eq $ports[0]) {
            # On Windows the venv executable may launch a child server.
            $server = Select-String -LiteralPath (Join-Path $profileDir 'backend.stderr.log') -Pattern 'Started server process \[(\d+)\]' | Select-Object -Last 1
            $owned = $server -and [int]$server.Matches[0].Groups[1].Value -eq $bound
        }
        if (-not $owned) { continue }
        $listeners.Add(@{port=$port; id=$bound; started=$process.StartTime.ToUniversalTime().Ticks.ToString()})
    }
}
ConvertTo-Json -InputObject @($listeners.ToArray()) | Set-Content -LiteralPath $pidFile
if ($listeners.Count -ne 2) { Stop-OwnedListeners; throw 'One or more services failed to listen. Check the local runtime logs.' }
try {
    $status = Invoke-RestMethod "http://127.0.0.1:$($ports[1])/api/health" -TimeoutSec 15 @loopback
    if ($status.status -ne 'ok') { throw 'Unexpected health status.' }
} catch { Stop-OwnedListeners; throw 'The frontend-to-backend health check failed.' }
"Frontend http://127.0.0.1:$($ports[1]) and backend http://127.0.0.1:$($ports[0]) are healthy."
"Operator credential directory $credentialDirectory"
