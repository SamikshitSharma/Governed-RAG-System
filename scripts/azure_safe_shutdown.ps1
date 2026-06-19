param(
    [string]$SubscriptionId = "43dabece-3692-4083-9c94-80e9ee9593b7",
    [string]$ResourceGroup = "rag-rg",
    [switch]$DeleteProjectResources,
    [string]$ApprovalPhrase = ""
)

$ErrorActionPreference = "Stop"

function Invoke-AzCli {
    param([Parameter(Mandatory = $true)][string[]]$Args)

    Write-Host "`n> az $($Args -join ' ')" -ForegroundColor Cyan
    az @Args
    if ($LASTEXITCODE -ne 0) {
        throw "Azure CLI command failed with exit code $LASTEXITCODE."
    }
}

function Try-AzCli {
    param([Parameter(Mandatory = $true)][string[]]$Args)

    try {
        Invoke-AzCli -Args $Args
    }
    catch {
        Write-Warning $_.Exception.Message
    }
}

Write-Host "Selecting subscription $SubscriptionId"
Invoke-AzCli @("account", "set", "--subscription", $SubscriptionId)

Write-Host "`n== Account and resource inventory =="
Invoke-AzCli @("account", "show", "-o", "table")
Invoke-AzCli @("group", "show", "-n", $ResourceGroup, "-o", "table")
Invoke-AzCli @("resource", "list", "-g", $ResourceGroup, "-o", "table")

Write-Host "`n== Stop/deallocate compute services =="
$vms = az vm list -g $ResourceGroup --query "[].name" -o tsv
foreach ($vm in $vms) {
    Try-AzCli @("vm", "deallocate", "-g", $ResourceGroup, "-n", $vm)
}

$webApps = az webapp list -g $ResourceGroup --query "[].name" -o tsv
foreach ($app in $webApps) {
    Try-AzCli @("webapp", "stop", "-g", $ResourceGroup, "-n", $app)
}

$functionApps = az functionapp list -g $ResourceGroup --query "[].name" -o tsv
foreach ($app in $functionApps) {
    Try-AzCli @("functionapp", "stop", "-g", $ResourceGroup, "-n", $app)
}

$containerApps = az containerapp list -g $ResourceGroup --query "[].name" -o tsv
foreach ($app in $containerApps) {
    Try-AzCli @("containerapp", "update", "-g", $ResourceGroup, "-n", $app, "--min-replicas", "0", "--max-replicas", "1")
}

Write-Host "`n== Optional deletion of persistent project resources =="
if ($DeleteProjectResources) {
    if ($ApprovalPhrase -ne "I APPROVE THE FINAL AZURE TERMINATION PLAN") {
        throw "Deletion blocked. Pass -ApprovalPhrase 'I APPROVE THE FINAL AZURE TERMINATION PLAN' to execute resource deletion."
    }

    Write-Host "DeleteProjectResources is set. Deleting project resources but preserving the resource group." -ForegroundColor Yellow

    foreach ($app in $containerApps) {
        Try-AzCli @("containerapp", "delete", "-g", $ResourceGroup, "-n", $app, "--yes")
    }

    Try-AzCli @("containerapp", "env", "delete", "-g", $ResourceGroup, "-n", "rag-env", "--yes")
    Try-AzCli @("acr", "delete", "-g", $ResourceGroup, "-n", "ragacrmilug0430", "--yes")
    Try-AzCli @("storage", "account", "delete", "-g", $ResourceGroup, "-n", "ragsqzv2rxbkdp3m", "--yes")
    Try-AzCli @("monitor", "log-analytics", "workspace", "delete", "-g", $ResourceGroup, "-n", "rag-law", "--yes")
    Try-AzCli @("keyvault", "delete", "-g", $ResourceGroup, "-n", "ragkvmilug0430")
    Try-AzCli @("identity", "delete", "-g", $ResourceGroup, "-n", "rag-app-identity")
}
else {
    Write-Host "DeleteProjectResources not set. Persistent resources were not deleted." -ForegroundColor Yellow
    Write-Host "To remove project-specific billable resources while preserving the resource group, rerun:"
    Write-Host ".\scripts\azure_safe_shutdown.ps1 -DeleteProjectResources -ApprovalPhrase 'I APPROVE THE FINAL AZURE TERMINATION PLAN'"
}

Write-Host "`n== Completion summary =="
Try-AzCli @("vm", "list", "-g", $ResourceGroup, "-d", "-o", "table")
Try-AzCli @("webapp", "list", "-g", $ResourceGroup, "-o", "table")
Try-AzCli @("functionapp", "list", "-g", $ResourceGroup, "-o", "table")
Try-AzCli @("containerapp", "list", "-g", $ResourceGroup, "-o", "table")
Try-AzCli @("resource", "list", "-g", $ResourceGroup, "-o", "table")

Write-Host "`nDone. Resource group '$ResourceGroup' was preserved."
