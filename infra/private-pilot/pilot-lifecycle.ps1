#requires -Version 7.5
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$PlanFile,
    [ValidateSet('Plan','Inspect','Deallocate','Teardown')][string]$Mode = 'Plan',
    [guid]$ApprovedRunId,
    [string]$BackupReceipt,
    [switch]$Early
)
$ErrorActionPreference = 'Stop'

function Utc-Time([string]$text) {
    [DateTimeOffset]::ParseExact($text, "yyyy-MM-dd'T'HH:mm:ss'Z'",
        [Globalization.CultureInfo]::InvariantCulture, [Globalization.DateTimeStyles]::AssumeUniversal)
}

function Read-Azure {
    $result = & az @args --only-show-errors --output json
    if ($LASTEXITCODE -ne 0) { throw "Azure CLI failed for $($args[0]) $($args[1])." }
    $result | Out-String | ConvertFrom-Json -DateKind String
}

function Invoke-AzureAction {
    & az @args --only-show-errors --output none
    if ($LASTEXITCODE -ne 0) { throw "Azure CLI action failed for $($args[0]) $($args[1])." }
}

$plan = Get-Content -LiteralPath $PlanFile -Raw | ConvertFrom-Json -DateKind String
$subscription = ([guid]$plan.subscriptionId).ToString()
$run = ([guid]$plan.runId).ToString()
if ($run -eq [guid]::Empty.ToString() -or $subscription -eq [guid]::Empty.ToString()) {
    throw 'The plan requires the exact student subscription and a unique run ID.'
}
if ($plan.group -notmatch '^rg-governed-rag-private-pilot-\d{8}$' -or $plan.vm -ne 'grag-pilot') {
    throw 'Unexpected private pilot group or VM name.'
}
$start = Utc-Time $plan.startUtc
$deallocate = Utc-Time $plan.deallocateUtc
$confirmDeallocated = Utc-Time $plan.verifyDeallocatedByUtc
$cleanup = Utc-Time $plan.cleanupUtc
$finish = Utc-Time $plan.verifyTeardownByUtc
if ($plan.group -ne ('rg-governed-rag-private-pilot-' + $start.ToString('yyyyMMdd')) -or
    $start -ge $deallocate -or $deallocate -ge $confirmDeallocated -or
    $confirmDeallocated -ge $cleanup -or $cleanup -ge $finish -or
    $confirmDeallocated -gt $start.AddHours(40) -or $finish -gt $start.AddHours(72)) {
    throw 'The UTC plan is inconsistent or exceeds the 40-hour compute or 72-hour retention limits.'
}
if ($Mode -eq 'Plan') {
    $plan | ConvertTo-Json
    return
}
$state = Read-Azure account show --subscription $subscription
if ($state.id -ne $subscription -or $state.state -ne 'Enabled' -or $state.name -ne 'Azure for Students') {
    throw 'The planned Azure for Students account is unavailable in this operator session.'
}
$present = Read-Azure group exists --subscription $subscription --name $plan.group
if (-not $present) {
    if ($Mode -eq 'Teardown' -and @(Read-Azure resource list --subscription $subscription --tag "pilotRunId=$run").Count) {
        throw 'The group is absent but the subscription still contains resources tagged for this run.'
    }
    [pscustomobject]@{ group = $plan.group; exists = $false; mode = $Mode } | ConvertTo-Json
    return
}
$group = Read-Azure group show --subscription $subscription --name $plan.group
$groupId = "/subscriptions/$subscription/resourceGroups/$($plan.group)"
if ($group.id -ne $groupId -or $group.location -ne 'centralindia' -or
    $group.tags.workload -ne 'governed-rag-private-pilot' -or $group.tags.pilotRunId -ne $run -or
    $group.tags.deleteByUtc -ne $plan.verifyTeardownByUtc) {
    throw 'Group identity, region or ownership tags differ from the approved plan.'
}
$vm = $plan.vm
$inventory = @(Read-Azure resource list --subscription $subscription --resource-group $plan.group)
$allowed = @(
    "$groupId/providers/Microsoft.Compute/virtualMachines/$vm",
    "$groupId/providers/Microsoft.Compute/disks/$vm-os",
    "$groupId/providers/Microsoft.Compute/disks/$vm-state",
    "$groupId/providers/Microsoft.Network/networkInterfaces/$vm-nic",
    "$groupId/providers/Microsoft.Network/networkSecurityGroups/$vm-nsg",
    "$groupId/providers/Microsoft.Network/networkSecurityGroups/$vm-nsg/securityRules/entra-authority-https",
    "$groupId/providers/Microsoft.Network/networkSecurityGroups/$vm-nsg/securityRules/azure-platform-dns",
    "$groupId/providers/Microsoft.Network/networkSecurityGroups/$vm-nsg/securityRules/deny-platform-metadata",
    "$groupId/providers/Microsoft.Network/networkSecurityGroups/$vm-nsg/securityRules/deny-other-egress",
    "$groupId/providers/Microsoft.Network/publicIPAddresses/$vm-ssh",
    "$groupId/providers/Microsoft.Network/virtualNetworks/$vm-net",
    "$groupId/providers/Microsoft.Network/networkWatchers/$vm-watcher",
    "$groupId/providers/Microsoft.DevTestLab/schedules/shutdown-computevm-$vm"
)
if (@($inventory | Where-Object { $_.id -notin $allowed }).Count) {
    throw 'The group contains resources outside the approved inventory. Review it manually.'
}
$existsVm = @($inventory | Where-Object { $_.id -eq $allowed[0] }).Count -eq 1
function Get-PowerState {
    if ($existsVm) {
        $view = Read-Azure vm get-instance-view --subscription $subscription --resource-group $plan.group --name $vm
        @($view.instanceView.statuses.code | Where-Object { $_ -like 'PowerState/*' }) | Select-Object -First 1
    }
}
$power = Get-PowerState
if ($Mode -eq 'Inspect') {
    [pscustomobject]@{ group = $plan.group; exists = $true; power = $power; resources = @($inventory.id) } | ConvertTo-Json
    return
}
if ($ApprovedRunId -ne [guid]$run -or [DateTimeOffset]::UtcNow -lt $start) {
    throw 'A matching explicitly authorized run ID and an active pilot window are required.'
}
function Assert-VerifiedBackup {
    if (-not $BackupReceipt) { throw 'A verified off-guest backup receipt is required before early deallocation or teardown.' }
    $backup = Get-Content -LiteralPath $BackupReceipt -Raw | ConvertFrom-Json -DateKind String
    if (-not [System.IO.Path]::IsPathFullyQualified($backup.archive) -or $backup.archive -notmatch '^[Dd]:[\\/]') {
        throw 'Use the verified absolute D: path to the off-guest backup.'
    }
    $archive = Get-Item -LiteralPath $backup.archive
    $verified = Utc-Time $backup.verifiedUtc
    if ($backup.runId -ne $run -or $backup.encrypted -isnot [bool] -or -not $backup.encrypted -or
        $backup.restoreVerified -isnot [bool] -or -not $backup.restoreVerified -or
        $archive.PSIsContainer -or $archive.Length -le 0 -or $archive.Attributes.HasFlag([IO.FileAttributes]::ReparsePoint) -or
        $verified -lt $start -or $verified -gt [DateTimeOffset]::UtcNow -or
        $backup.sha256 -notmatch '^[a-fA-F0-9]{64}$' -or
        (Get-FileHash -LiteralPath $archive.FullName -Algorithm SHA256).Hash -ne $backup.sha256) {
        throw 'The backup receipt does not match this pilot or its off-guest ciphertext.'
    }
}
if ($Mode -eq 'Deallocate') {
    if ([DateTimeOffset]::UtcNow -lt $deallocate) {
        if (-not $Early) { throw 'The scheduled deallocation time has not arrived.' }
        Assert-VerifiedBackup
    }
    if ($existsVm -and $power -ne 'PowerState/deallocated') {
        if ($power -ne 'PowerState/deallocating') {
            Invoke-AzureAction vm deallocate --subscription $subscription --resource-group $plan.group --name $vm --no-wait
        }
        throw 'VM deallocation has not been confirmed. Retry and verify PowerState/deallocated.'
    }
    [pscustomobject]@{group=$plan.group;power=$power;vmExists=$existsVm} | ConvertTo-Json
    return
}
if ([DateTimeOffset]::UtcNow -lt $cleanup -and -not $Early) { throw 'The approved teardown time has not arrived.' }
if ($existsVm -and $power -ne 'PowerState/deallocated') { throw 'Verify the VM is deallocated before teardown.' }
Assert-VerifiedBackup
if ($group.properties.provisioningState -ne 'Deleting') {
    Invoke-AzureAction group delete --subscription $subscription --name $plan.group --yes --no-wait
}
throw 'Deletion has not been confirmed. Retry until the exact group is absent and inspect subscription inventory.'
