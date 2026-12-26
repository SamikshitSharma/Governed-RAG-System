<# deadline-task.ps1 -KeyFolder FOLDER | -Remove   The fallback for the time limit: a one-time Windows task that runs "pilot.ps1 -Step Remove -Expired" 55 minutes before the deadline.
   It works only if this computer is on or can wake up, the user is signed in to Windows and the Azure CLI is still signed in. It is a safety net, not a guarantee.
   -Remove deletes the task again after the pilot is gone. #>
param([switch]$Remove, [string]$KeyFolder)
$ErrorActionPreference = 'Stop'; $name = 'Governed RAG pilot - delete at deadline'
if ($Remove) { Unregister-ScheduledTask -TaskName $name -Confirm:$false; 'the task is gone'; return }
if (-not $KeyFolder -or -not (Test-Path $KeyFolder)) { throw 'STOP | Give the existing private folder with -KeyFolder. The log of the task goes there.' }
$Log = Join-Path (Resolve-Path $KeyFolder).Path 'remove-at-deadline.txt'; if ($Log.Contains("'") -or $PSScriptRoot.Contains("'")) { throw "STOP | A path with ' does not work here." }
$until = [DateTimeOffset]::Parse((& az group show --name rg-governed-rag-pilot --query tags.deleteByUtc -o tsv)).LocalDateTime
$run = "& '$PSScriptRoot\pilot.ps1' -Step Remove -Expired *>&1 | Out-File -Append -Encoding utf8 '$Log'"
$a = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -EncodedCommand $([Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes("Get-Date | Out-File -Append -Encoding utf8 '$Log'; $run")))"
$s = New-ScheduledTaskSettingsSet -StartWhenAvailable -WakeToRun -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 50)
Register-ScheduledTask -TaskName $name -Action $a -Trigger (New-ScheduledTaskTrigger -Once -At $until.AddMinutes(-55)) -Settings $s -Description 'Deletes only the Azure group rg-governed-rag-pilot, its rule and its app registration. Made by deadline-task.ps1.' | Out-Null
"task registered for $((Get-ScheduledTaskInfo -TaskName $name).NextRunTime.ToString('yyyy-MM-dd HH:mm')) local time; the deadline is $($until.ToString('yyyy-MM-dd HH:mm'))"
