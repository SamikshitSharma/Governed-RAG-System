<# open-pilot.ps1  Opens the running pilot: starts the machine if Azure stopped it, opens the SSH tunnel, then a separate Chrome window
   on https://127.0.0.1:3030 that trusts exactly the pilot's certificate. Close with Ctrl+C in this window. It creates nothing in Azure. #>
param([Parameter(Mandatory)][string]$Keys)  # the private folder with the keys, given to pilot.ps1 as -KeyFolder
$ErrorActionPreference = 'Stop'; $Keys = (Resolve-Path $Keys).Path; Set-Location $Keys
$address = ((Get-Content known_hosts -TotalCount 1) -split ' ')[0]; $pin = Get-Content browser-pin.txt -TotalCount 1
$until = [DateTimeOffset]::Parse((& az group show --name rg-governed-rag-pilot --query tags.deleteByUtc -o tsv))
if ($until -lt [DateTimeOffset]::UtcNow) { throw 'The approved time is over. Remove the pilot instead: pilot.ps1 -Step Remove.' }
"The pilot must be deleted before $($until.LocalDateTime.ToString('yyyy-MM-dd HH:mm'))."
$state = & az vm get-instance-view --resource-group rg-governed-rag-pilot --name grag-pilot --query "instanceView.statuses[1].code" -o tsv
if ($state -ne 'PowerState/running') { "The machine is off ($state). Starting it; this takes about two minutes."; & az vm start --resource-group rg-governed-rag-pilot --name grag-pilot --only-show-errors | Out-Null }
if (Get-NetTCPConnection -LocalPort 3030 -State Listen -ErrorAction SilentlyContinue) { throw 'Port 3030 is already in use. A tunnel may be open in another window.' }
$ssh = Start-Process ssh -PassThru -NoNewWindow -ArgumentList '-N', '-i', 'operator-key', '-o', 'UserKnownHostsFile=known_hosts', '-o', 'BatchMode=yes', '-o', 'ExitOnForwardFailure=yes', '-o', 'ServerAliveInterval=15', '-L', '3030:127.0.0.1:3010', "ragoperator@$address"
try {
  for ($i = 0; $i -lt 60; $i++) { if ($ssh.HasExited) { throw 'The machine does not answer. Your home network address may have changed (see README.md).' }; if (Get-NetTCPConnection -LocalPort 3030 -State Listen -ErrorAction SilentlyContinue) { break }; Start-Sleep 1 }
  Start-Process "$env:ProgramFiles\Google\Chrome\Application\chrome.exe" -ArgumentList "--user-data-dir=$Keys\browser", "--ignore-certificate-errors-spki-list=$pin", '--no-first-run', 'https://127.0.0.1:3030'
  'Open: https://127.0.0.1:3030 in the new Chrome window. Press Ctrl+C here to close the tunnel.'
  $ssh.WaitForExit() } finally { if (-not $ssh.HasExited) { $ssh.Kill() } }
