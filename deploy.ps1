$ErrorActionPreference = "Stop"

# Historical script: it creates paid Azure resources and has no cost or approval check. It stops here, before it reads any key or calls Azure.
# There is no switch to get past this on purpose. The maintained pilot is in infra/student-pilot.
throw "deploy.ps1 is retired and did nothing. It would create paid Azure resources without an approval. See infra/README.md."

function Get-DeploymentValue {
    param(
        [Parameter(Mandatory = $true)][string]$Name,
        [Parameter(Mandatory = $true)][string]$Default
    )

    $value = [Environment]::GetEnvironmentVariable($Name)
    if ($value) {
        return $value
    }
    return $Default
}

$ResourceGroup = Get-DeploymentValue "AZURE_RESOURCE_GROUP" "rag-rg"
$Location = Get-DeploymentValue "AZURE_LOCATION" "eastus"
$AcrName = Get-DeploymentValue "AZURE_ACR_NAME" "ragacr$((Get-Random -Minimum 10000 -Maximum 99999))"
$KvName = Get-DeploymentValue "AZURE_KEY_VAULT_NAME" "rag-kv-$((Get-Random -Minimum 10000 -Maximum 99999))"
$ApiImage = "$AcrName.azurecr.io/rag-api:latest"
$UiImage = "$AcrName.azurecr.io/rag-ui:latest"

function Get-ProjectEnvValue {
    param([Parameter(Mandatory = $true)][string]$Name)

    $value = [Environment]::GetEnvironmentVariable($Name)
    if ($value) {
        return $value
    }

    $envPath = Join-Path $PSScriptRoot ".env"
    if (-not (Test-Path $envPath)) {
        return ""
    }

    foreach ($line in Get-Content $envPath) {
        if ($line -match "^\s*#" -or $line -notmatch "=") {
            continue
        }

        $parts = $line.Split("=", 2)
        if ($parts[0].Trim() -eq $Name) {
            return $parts[1].Trim().Trim('"').Trim("'")
        }
    }

    return ""
}

$OpenAiApiKey = Get-ProjectEnvValue "OPENAI_API_KEY"
$AnthropicApiKey = Get-ProjectEnvValue "ANTHROPIC_API_KEY"

if (-not $OpenAiApiKey) {
    throw "OPENAI_API_KEY must be set in the environment or .env before deployment."
}

if (-not $AnthropicApiKey) {
    throw "ANTHROPIC_API_KEY must be set in the environment or .env before deployment."
}

az group create -n $ResourceGroup -l $Location
az deployment group create -g $ResourceGroup -f infra/main.bicep --parameters acrName=$AcrName keyVaultName=$KvName apiImage=$ApiImage uiImage=$UiImage openAiApiKey="$OpenAiApiKey" anthropicApiKey="$AnthropicApiKey"
az acr build -r $AcrName -t rag-api:latest -f api/Dockerfile .
az acr build -r $AcrName -t rag-ui:latest -f Dockerfile .
az containerapp update -n rag-api -g $ResourceGroup --image $ApiImage
az containerapp update -n rag-ui -g $ResourceGroup --image $UiImage
$ApiUrl = az containerapp show -n rag-api -g $ResourceGroup --query properties.configuration.ingress.fqdn -o tsv
$UiUrl = az containerapp show -n rag-ui -g $ResourceGroup --query properties.configuration.ingress.fqdn -o tsv
Write-Host "API URL: https://$ApiUrl"
Write-Host "UI URL: https://$UiUrl"
