<# Governed RAG pilot in Azure. Windows PowerShell 5.1, Azure CLI signed in.
   -Step Check    validates everything with throwaway keys. Creates nothing.
   -Step Rules    creates the resource group and the refusing rules (no billable resource).
   -Step Machine  creates the machine. Stops unless the rules are proven active.
   -Step Lock     closes the way out of the machine, except to Microsoft sign-in. Run it after the installation.
   -Step Inventory  compares the pilot group with the approved list of resources. Creates nothing.
   -Step Costs    reads the bill of the pilot group and works out the highest possible use of credit. Creates nothing.
   -Step Remove   deletes the pilot group, the rule definition and the app registration. -Expired skips the typed word, but only from one hour before the deadline on.
   Rules and Machine need a new approval file of the owner for exactly this run, its SHA-256 and a typed confirmation. No approval is stored here,
   and approval.example.json is refused. An approval is good for one run: it names the release, the subscription, the amount and the time, it must be used
   within two days, and Rules records its use. The owner's decision D29 covered one run in December 2026 and is refused here. #>
param(
  [Parameter(Mandatory)][ValidateSet('Check','Rules','Machine','Lock','Inventory','Costs','Remove')][string]$Step,
  [string]$Approval,            # the owner's approval file, outside Git
  [string]$ApprovalSha256,      # its SHA-256, given separately, so that a changed file is noticed
  [switch]$Expired,             # only with -Step Remove
  [string]$KeyFolder,           # private folder outside Git
  [string]$ValidationGroup = 'NetworkWatcherRG',  # with -Step Check: any existing resource group; nothing is created in it
  [string]$Group = 'rg-governed-rag-pilot'
)
$ErrorActionPreference = 'Stop'
$env:AZURE_CORE_COLLECT_TELEMETRY = 'no'; $env:AZURE_EXTENSION_USE_DYNAMIC_INSTALL = 'no'
$approvalFile = if ($Approval) { (Resolve-Path $Approval).Path }
$hourly = 0.00615 + 10.207 / 730  # USD, list price of machine and disk together, if neither were free. Microsoft price list, 25 December 2026: read it again before a run
$maxCredit = 2.0; $maxHours = 72; $usedDecisions = '^D29(\D|$)'  # Upper limits of this mode; an approval can only be smaller. Then the decisions that are used up.

Set-Location $PSScriptRoot

function Read-Az { $o = & az @args --only-show-errors -o json; if ($LASTEXITCODE) { throw "Azure CLI failed: az $($args[0..2] -join ' ')" }; $j = ($o -join "`n") | ConvertFrom-Json; $j }  # through a variable, so that Windows PowerShell unrolls lists
function Read-AzError { $ErrorActionPreference = 'Continue'; $o = & az @args --only-show-errors -o json 2>&1 | Out-String; @{ code = $LASTEXITCODE; text = ($o -replace '\s+', ' ') } }
function Assert-That([bool]$ok, [string]$text) { if ($ok) { "pass | $text" } else { throw "STOP | $text" } }
function Confirm-Typed([string]$word) { if ((Read-Host "Type $word to continue, anything else stops") -cne $word) { throw 'Stopped by the operator. Nothing further was done.' } }
function Get-OperatorPrefix {  # the /64 network this computer uses for IPv6; a UDP socket picks the address without sending anything
  $s = New-Object Net.Sockets.Socket ([Net.Sockets.AddressFamily]::InterNetworkV6), ([Net.Sockets.SocketType]::Dgram), ([Net.Sockets.ProtocolType]::Udp)
  try { $s.Connect([Net.IPAddress]'2606:4700:4700::1111', 53); $b = $s.LocalEndPoint.Address.GetAddressBytes() } finally { $s.Close() }
  if (($b[0] -band 0xE0) -ne 0x20) { throw 'STOP | This computer has no public IPv6 address.' }
  for ($i = 8; $i -lt 16; $i++) { $b[$i] = 0 }; "$((New-Object Net.IPAddress (,$b)).ToString())/64" }
function New-SecretParameters([string]$folder, [string]$prefix, [string]$operatorKey, [string]$hostKey) {
  $p = @{ operatorIpv6Prefix = $prefix; sshPublicKey = [IO.File]::ReadAllText("$operatorKey.pub").Trim(); hostPublicKey = [IO.File]::ReadAllText("$hostKey.pub").Trim(); hostPrivateKey = [IO.File]::ReadAllText($hostKey) }
  $v = @{}; foreach ($k in $p.Keys) { $v[$k] = @{ value = $p[$k] } }
  $f = Join-Path $folder 'secret.parameters.json'
  [IO.File]::WriteAllText($f, (@{ '$schema' = 'https://schema.management.azure.com/schemas/2019-04-01/deploymentParameters.json#'; contentVersion = '1.0.0.0'; parameters = $v } | ConvertTo-Json -Depth 5)); $f }
function New-Key([string]$file, [string]$name) { cmd /c "ssh-keygen -q -t ed25519 -N `"`" -C $name -f `"$file`""; if ($LASTEXITCODE) { throw 'ssh-keygen failed' } }
function Test-Account {
  $a = Read-Az account show; $s = Read-Az rest --method get --url "https://management.azure.com/subscriptions/$($a.id)?api-version=2022-12-01"
  Assert-That ($s.subscriptionPolicies.quotaId -like 'AzureForStudents*') 'the subscription is Azure for Students'
  Assert-That ($s.subscriptionPolicies.spendingLimit -eq 'On') 'the spending limit is on'
  Assert-That (@(Read-Az vm list).Count -eq 0) 'no other machine uses the free hours'
  Assert-That (@(Read-Az resource list --resource-type Microsoft.Compute/disks).Count -eq 0) 'no other disk uses the free disks' }
function Get-Utc([string]$t) { [DateTimeOffset]::Parse($t, [Globalization.CultureInfo]::InvariantCulture, 'AssumeUniversal').UtcDateTime }
function Get-Sha([string]$t) { ([BitConverter]::ToString([Security.Cryptography.SHA256]::Create().ComputeHash([Text.Encoding]::UTF8.GetBytes($t))) -replace '-').ToLower() }
function Test-InGit([string]$folder) { $ErrorActionPreference = 'Continue'; & git -C $folder rev-parse --git-dir 2>&1 | Out-Null; $LASTEXITCODE -eq 0 }
function Read-Git { $o = & git -C $PSScriptRoot @args; if ($LASTEXITCODE) { throw "STOP | git $($args[0]) failed" }; $o -join "`n" }
function Test-Release([string]$gitTree) {
  Assert-That ($gitTree -match '^[0-9a-f]{40}$' -and (Read-Git rev-parse 'HEAD^{tree}') -eq $gitTree) 'the approved release is the one that is checked out'
  Assert-That (-not (Read-Git status --porcelain --untracked-files=all -- ':/infra' ':/secure_release')) 'infra and secure_release are unchanged' }
function Test-Approvals {  # The amount is a limit for this plan, not a cap that Azure enforces.
  Assert-That ($approvalFile -and $ApprovalSha256 -match '^[0-9a-fA-F]{64}$' -and (Get-FileHash $approvalFile -Algorithm SHA256).Hash -eq $ApprovalSha256) 'the approval file is unchanged'
  $o = Get-Content $approvalFile -Raw -Encoding UTF8 | ConvertFrom-Json
  Assert-That ($o.purpose -ceq 'governed-rag-student-pilot' -and $o.decision -is [string] -and $o.decision -match '^[A-Za-z0-9][A-Za-z0-9._-]{1,39}$' -and $o.decision -notmatch '^EXAMPLE') 'the approval names its purpose and the decision of the owner'
  Assert-That ($o.decision -notmatch $usedDecisions) 'the decision was not used up by an earlier run'
  Assert-That ($o.creditUsd -is [ValueType] -and $o.creditUsd -gt 0 -and $o.creditUsd -le $maxCredit) ('the approved credit is above zero and at most USD {0:n2}' -f $maxCredit)
  Assert-That ($o.maxHours -is [ValueType] -and $o.maxHours -gt 0 -and $o.maxHours -le $maxHours) "the approved time is at most $maxHours hours"
  $from = Get-Utc $o.approvedUtc; $to = Get-Utc $o.createBeforeUtc; $now = [DateTime]::UtcNow
  Assert-That ($from -le $now -and $to -gt $from -and ($to - $from).TotalHours -le 48) 'the approval is not older than two days'
  Assert-That ($now -lt $to) 'the approval has not expired'
  Assert-That ($o.corpus -ceq 'public' -and $o.testAccounts -is [ValueType] -and $o.testAccounts -ge 1 -and $o.testAccounts -le 3) 'only the public corpus and at most three test accounts are approved'
  Assert-That ((Get-Utc $o.riskAcceptedUntilUtc) -ge $now.AddHours($o.maxHours)) 'the acceptance of the known security findings lasts longer than the run'
  Test-Release $o.release.gitTree
  Assert-That ((Get-Sha (Read-Az account show).id.ToLower()) -eq $o.subscriptionSha256) 'the subscription is the approved one'
  Assert-That ($o.maxHours * $hourly -le $o.creditUsd) ('highest possible use in {0} hours: USD {1:n2}, inside the approved USD {2:n2}' -f $o.maxHours, ($o.maxHours * $hourly), $o.creditUsd)
  $m = 'https://management.azure.com'; $b = @((Read-Az rest --method get --url "$m/providers/Microsoft.Billing/billingAccounts?api-version=2024-04-01").value); Assert-That ($b.Count -eq 1) 'one billing account'
  $p = @((Read-Az rest --method get --url "$m$($b[0].id)/billingProfiles?api-version=2024-04-01").value); Assert-That ($p.Count -eq 1 -and $p[0].properties.spendingLimit -eq 'On') 'the spending limit of the billing profile is on'
  $c = (Read-Az rest --method get --url "$m$($p[0].id)/providers/Microsoft.Consumption/credits/balanceSummary?api-version=2021-10-01").properties.balanceSummary.estimatedBalance
  Assert-That ($c.currency -eq 'USD' -and $c.value -ge $o.creditUsd) ('student credit left: USD {0:n2}' -f $c.value)
  $script:approved = $o; $script:usedFile = "$approvalFile.used" }
$allowed = 'Microsoft.Compute/disks 1; Microsoft.Compute/virtualMachines 1; Microsoft.DevTestLab/schedules 1; Microsoft.Network/networkInterfaces 1; Microsoft.Network/networkSecurityGroups 1; Microsoft.Network/networkWatchers 1; Microsoft.Network/publicIPAddresses 1; Microsoft.Network/virtualNetworks 1'
function Test-Inventory {
  $have = (@(Read-Az resource list --resource-group $Group) | Group-Object { $_.type } | Sort-Object Name | ForEach-Object { "$($_.Name) $($_.Count)" }) -join '; '
  Assert-That ($have -eq $allowed) "only the approved resources exist: $have"
  $d = @(Read-Az disk list --resource-group $Group); $i = @(Read-Az network public-ip list --resource-group $Group); $v = Read-Az vm show --resource-group $Group --name grag-pilot
  Assert-That ($d.Count -eq 1 -and $d[0].sku.name -eq 'Premium_LRS' -and $d[0].diskSizeGB -eq 64 -and $d[0].tier -eq 'P6' -and -not $d[0].burstingEnabled) 'one 64 GiB P6 disk without paid bursting'
  Assert-That ($i.Count -eq 1 -and $i[0].publicIPAddressVersion -eq 'IPv6') 'one public IPv6 address and no public IPv4 address'
  Assert-That ($v.hardwareProfile.vmSize -eq 'Standard_B2ats_v2' -and ($v.zones -join ',') -eq '2' -and $v.location -eq 'centralindia') 'one B2ats v2 in Central India, zone 2'
  $others = @(Read-Az resource list | Where-Object { $_.resourceGroup -ne $Group }); Assert-That ($others.Count -eq 0) 'nothing exists outside the pilot group'
  $script:address = $i[0].ipAddress }
function Get-Deadline { $t = (Read-Az group show --name $Group).tags; if ($t.workload -ne 'governed-rag-private-pilot') { throw 'STOP | The group is not the pilot.' }; Get-Utc $t.deleteByUtc }
function Show-Deadline([DateTime]$d) { 'delete before: {0:yyyy-MM-dd HH:mm} UTC = {1:yyyy-MM-dd HH:mm} IST' -f $d, $d.AddMinutes(330) }

function Remove-EntraApp {  # the app registration of the pilot, its service principal, and both in the recycle bin of the directory
  $name = 'Governed RAG pilot'; $g = 'https://graph.microsoft.com/v1.0/directory/deletedItems'
  foreach ($x in @(Read-Az ad app list --display-name $name | Where-Object { $_.displayName -ceq $name })) { & az ad app delete --id $x.appId --only-show-errors; if ($LASTEXITCODE) { throw 'STOP | The app registration is still there.' } }
  foreach ($k in 'application', 'servicePrincipal') {
    $find = { @((Read-Az rest --method get --url "$g/microsoft.graph.$k").value | Where-Object { $_.displayName -ceq $name }) }
    for ($i = 0; $i -lt 6; $i++) { $d = @(& $find); if (-not $d.Count) { break }; foreach ($x in $d) { & az rest --method delete --url "$g/$($x.id)" --only-show-errors 2>$null }; Start-Sleep 2 }
    Assert-That (@(& $find).Count -eq 0) "no pilot $k is left, also not in the recycle bin" }
  Assert-That (@(Read-Az ad app list --display-name $name | Where-Object { $_.displayName -ceq $name }).Count -eq 0) 'the app registration is gone' }

switch ($Step) {
  'Check' {
    Test-Account
    $stamp = [DateTime]::UtcNow.AddHours(72).ToString('yyyy-MM-ddTHH:mm:ssZ')
    $t = Join-Path ([IO.Path]::GetTempPath()) ([IO.Path]::GetRandomFileName()); New-Item -ItemType Directory $t | Out-Null
    try {
      New-Key "$t\k" 'throwaway'; $f = New-SecretParameters $t '2001:db8:1:2::/64' "$t\k" "$t\k"
      $r = Read-Az deployment sub validate --location centralindia --template-file azure/guardrails.json --parameters '@azure/guardrails.parameters.json' "deleteByUtc=$stamp"
      Assert-That ($r.properties.provisioningState -eq 'Succeeded') 'Azure accepts the rules template'
      $r = Read-Az deployment group validate --resource-group $ValidationGroup --template-file azure/main.json --parameters '@azure/main.parameters.json' "@$f" "deleteByUtc=$stamp"
      Assert-That ($r.properties.provisioningState -eq 'Succeeded' -and $r.properties.parameters.zone.value -eq '2') 'Azure accepts the machine template in zone 2'
      Assert-That (((Get-Content azure/lock-egress.json -Raw | ConvertFrom-Json).resources.properties | ForEach-Object { "$($_.priority) $($_.access) $($_.destinationAddressPrefix)" }) -join '; ' -eq '100 Allow AzureActiveDirectory; 120 Deny AzurePlatformIMDS; 200 Deny *') 'the lock template has its three rules'
      $r = Read-AzError deployment group validate --resource-group $ValidationGroup --template-file azure/policy-probe.json --parameters location=westeurope
      Assert-That ($r.code -ne 0 -and $r.text -match 'RequestDisallowedBy') 'validation reports a policy refusal (control: a region that the account forbids)'
      Get-OperatorPrefix | ForEach-Object { Assert-That ($_ -match '^[23][0-9a-f:]+::/64$') 'the IPv6 network of this computer can be read' }
      Assert-That (-not (Read-Az group exists --name $Group)) 'the pilot group does not exist'
    } finally { foreach ($n in 'k', 'k.pub', 'secret.parameters.json') { if (Test-Path "$t\$n") { Remove-Item "$t\$n" } }; Remove-Item $t }
    'CHECK_COMPLETE, nothing was created' }
  'Rules' {
    Test-Approvals; Assert-That (-not (Test-Path $usedFile)) 'the approval was not used before'; Test-Account
    Assert-That (-not (Read-Az group exists --name $Group)) 'the pilot group does not exist'
    $until = [DateTime]::UtcNow.AddHours($approved.maxHours); $stamp = $until.ToString('yyyy-MM-ddTHH:mm:ssZ')
    & az deployment sub what-if --location centralindia --template-file azure/guardrails.json --parameters '@azure/guardrails.parameters.json' "deleteByUtc=$stamp"; if ($LASTEXITCODE) { throw 'what-if failed' }
    Confirm-Typed 'CREATE-RULES'
    [IO.File]::WriteAllText($usedFile, "$stamp`n")  # Before the first change, so that a failed run needs a new approval too.
    $r = Read-Az deployment sub create --name governed-rag-rules --location centralindia --template-file azure/guardrails.json --parameters '@azure/guardrails.parameters.json' "deleteByUtc=$stamp"
    Assert-That ($r.properties.provisioningState -eq 'Succeeded') 'rules created'
    Assert-That ([Math]::Abs(((Get-Deadline) - $until).TotalSeconds) -lt 2) 'the group carries the deadline'; Show-Deadline $until
    'Wait up to 30 minutes, then run -Step Machine. It stops by itself while the rules are not active.' }
  'Machine' {
    Test-Approvals; Assert-That (Test-Path $usedFile) 'the rules were created with this approval'; Test-Account
    if (-not $KeyFolder -or -not (Test-Path $KeyFolder)) { throw 'STOP | Give an existing private folder with -KeyFolder.' }
    $KeyFolder = (Resolve-Path $KeyFolder).Path; Assert-That (-not (Test-InGit $KeyFolder)) 'the key folder is outside Git'
    $until = Get-Deadline; $stamp = $until.ToString('yyyy-MM-ddTHH:mm:ssZ'); $left = ($until - [DateTime]::UtcNow).TotalHours
    Assert-That ($stamp -eq [IO.File]::ReadAllText($usedFile).Trim()) 'the deadline of the group is the one of this approval'
    Assert-That ($left -gt 0 -and $left -le $approved.maxHours) 'the group is the pilot and its deadline is inside the approved time'; Show-Deadline $until
    $r = Read-AzError deployment group validate --resource-group $Group --template-file azure/policy-probe.json --parameters location=centralindia
    Assert-That ($r.code -ne 0 -and $r.text -match 'RequestDisallowedByPolicy' -and $r.text -match 'grag-free-shape') 'the rules are active: a paid IPv4 address is refused'
    $r = Read-AzError deployment group validate --resource-group $Group --template-file azure/policy-probe-types.json --parameters location=centralindia
    Assert-That ($r.code -ne 0 -and $r.text -match 'RequestDisallowedByPolicy' -and $r.text -match 'grag-types') 'the rules are active: a storage account is refused'
    foreach ($k in 'operator-key', 'host-key') { if (-not (Test-Path "$KeyFolder\$k")) { New-Key "$KeyFolder\$k" $k } }
    $f = New-SecretParameters $KeyFolder (Get-OperatorPrefix) "$KeyFolder\operator-key" "$KeyFolder\host-key"
    try {
      & az deployment group what-if --resource-group $Group --template-file azure/main.json --parameters '@azure/main.parameters.json' "@$f" "deleteByUtc=$stamp"; if ($LASTEXITCODE) { throw 'what-if failed' }
      Confirm-Typed 'CREATE-MACHINE'
      $r = Read-AzError deployment group create --name governed-rag-machine --resource-group $Group --template-file azure/main.json --parameters '@azure/main.parameters.json' "@$f" "deleteByUtc=$stamp"
    } finally { Remove-Item $f }
    if ($r.code) { $r.text; throw 'STOP | The deployment failed. A disk may exist already. Run -Step Remove now.' }
    try { Test-Inventory } catch { "$_"; throw 'STOP | The result is not the approved shape. Run -Step Remove now.' }
    $key = (([IO.File]::ReadAllText("$KeyFolder\host-key.pub").Trim()) -split ' ')[0..1] -join ' '
    [IO.File]::WriteAllText("$KeyFolder\known_hosts", "$address $key`n"); "address: $address" }
  'Inventory' { Test-Inventory; Show-Deadline (Get-Deadline) }
  'Lock' {
    Assert-That ([DateTime]::UtcNow -lt (Get-Deadline)) 'the group is the pilot and its deadline is not over'
    Confirm-Typed 'LOCK'
    $r = Read-Az deployment group create --name governed-rag-lock --resource-group $Group --template-file azure/lock-egress.json
    Assert-That ($r.properties.provisioningState -eq 'Succeeded') 'rules sent'
    $out = @(Read-Az network nsg rule list --resource-group $Group --nsg-name grag-pilot-nsg | Where-Object { $_.direction -eq 'Outbound' } | Sort-Object priority | ForEach-Object { "$($_.access) $($_.destinationAddressPrefix) $($_.destinationPortRange)" })
    Assert-That (($out -join '; ') -eq 'Allow AzureActiveDirectory 443; Deny AzurePlatformIMDS *; Deny * *') 'the way out is closed, except to Microsoft sign-in' }
  'Costs' {
    $id = (Read-Az account show).id; $from = (Get-Date).AddDays(-60).ToString('yyyy-MM-dd'); $to = (Get-Date).ToString('yyyy-MM-dd')
    $url = "https://management.azure.com/subscriptions/$id/providers/Microsoft.Consumption/usageDetails"; $rows = @()
    $r = Read-Az rest --method get --url $url --url-parameters 'api-version=2023-05-01' '$top=1000' "startDate=$from" "endDate=$to"
    if ($r.nextLink) { throw 'STOP | The bill has more than one page. Read it in the portal.' }
    $rows = @($r.value | ForEach-Object { $_.properties } | Where-Object { $_.resourceGroup -eq $Group })
    if (Read-Az group exists --name $Group) { $until = Get-Deadline; $h = [Math]::Max(0.0, $maxHours - ($until - [DateTime]::UtcNow).TotalHours); 'highest possible use so far, if nothing were free: USD {0:n2} after {1:n1} hours' -f ($h * $hourly), $h; Show-Deadline $until
      if ([DateTime]::UtcNow -ge $until) { 'OVERDUE. Run -Step Remove now.'; exit 1 } }
    if (-not $rows) { "No usage of $Group on the bill yet. That is not proof of zero cost: it can take one to three days."; return }
    $rows | Group-Object meterName | ForEach-Object { '{0} | quantity {1:n4} | USD {2:n4}' -f $_.Name, ($_.Group | Measure-Object quantity -Sum).Sum, ($_.Group | Measure-Object costInUSD -Sum).Sum }
    $sum = ($rows | Measure-Object costInUSD -Sum).Sum
    if ($sum -ge 0.75 * $maxCredit) { 'CHARGED: USD {0:n4}. Too close to the limit of USD {1:n2}. Run -Step Remove now.' -f $sum, $maxCredit; exit 1 }
    if ($sum -gt 0) { 'CHARGED: USD {0:n4}. The limit of this mode is USD {1:n2}. The bill can be three days late.' -f $sum, $maxCredit } else { 'ZERO so far, up to the last day on the bill' } }
  'Remove' {
    if (Read-Az group exists --name $Group) {
      Assert-That ((Read-Az group show --name $Group).tags.workload -eq 'governed-rag-private-pilot') 'the group is the pilot'
      Read-Az resource list --resource-group $Group | ForEach-Object { "will be deleted: $($_.type) $($_.name)" }
      'All records on the machine are lost.'
      if ($Expired) { Assert-That ([DateTime]::UtcNow -ge (Get-Deadline).AddHours(-1)) 'the deadline is reached or less than one hour away' } else { Confirm-Typed $Group }
      & az group delete --name $Group --yes --only-show-errors; if ($LASTEXITCODE) { throw 'STOP | Deletion failed. Run this step again.' } }
    Assert-That (-not (Read-Az group exists --name $Group)) 'the pilot group is gone'
    if (@(Read-Az policy definition list | Where-Object { $_.name -eq 'governed-rag-free-shape' }).Count) { & az policy definition delete --name governed-rag-free-shape --only-show-errors; if ($LASTEXITCODE) { throw 'STOP | The rule definition is still there.' } }
    if (@(Read-Az deployment sub list | Where-Object { $_.name -eq 'governed-rag-rules' }).Count) { & az deployment sub delete --name governed-rag-rules --only-show-errors; if ($LASTEXITCODE) { throw 'STOP | The record of the rules deployment is still there.' } }
    Assert-That (@(Read-Az policy definition list | Where-Object { $_.name -eq 'governed-rag-free-shape' }).Count -eq 0) 'the rule definition is gone'
    Assert-That (@(Read-Az deployment sub list | Where-Object { $_.name -eq 'governed-rag-rules' }).Count -eq 0) 'the deployment record is gone'
    Assert-That (@(Read-Az resource list --tag workload=governed-rag-private-pilot).Count -eq 0) 'no pilot resource is left'
    Assert-That (@(Read-Az resource list --resource-type Microsoft.Compute/disks).Count -eq 0) 'no disk is left'
    Remove-EntraApp
    'REMOVED. Read the bill again after three days with -Step Costs.' }
}
