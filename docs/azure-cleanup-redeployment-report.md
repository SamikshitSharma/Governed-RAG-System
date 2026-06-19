# Azure Cleanup and Redeployment Report

Generated: 2026-06-15  
Scope: Governed RAG Azure resources in subscription `43dabece-3692-4083-9c94-80e9ee9593b7`

## Approval Gate

No Azure resources were deleted during this audit.

Per the governing PDF plan, destructive cleanup must not run unless the user explicitly states:

```text
I APPROVE THE FINAL AZURE TERMINATION PLAN
```

## Executive Summary

| Question | Verified answer |
| --- | --- |
| Is the Azure free tier still active? | Not directly exposed as active through the CLI data available. Billing shows `Microsoft Azure Plan`, spending limit `On`, billing profile `Active`, and billing subscription `Disabled`. |
| Is the Azure subscription still active? | ARM account state is `Enabled`; billing subscription status is `Disabled`. These are different Azure control planes and both values are verified. |
| Are any resources deployed? | Yes. One resource group, `rag-rg`, contains eight project resources. |
| Is any compute running? | No VMs, App Services, or Function Apps exist. Container Apps `rag-api` and `rag-ui` exist but have provisioning state `Failed` and zero revisions. |
| Are any resources capable of charges? | While billing subscription remains `Disabled`, new charges should be blocked and Azure currently rejects write actions as read-only disabled. If billing is re-enabled, persistent resources can create cost exposure. |
| Immediate billing risk? | Low in the current verified state, but persistent resources should be deleted before any billing reactivation. |
| Will Azure clean everything up on June 29? | Not verified. No Azure CLI field available in this audit confirmed a scheduled June 29 deletion. |
| What should happen now? | Preserve this report, then approve deletion of project-specific resources if the goal is maximum billing safety. |

## Subscription and Billing Audit

| Field | Value |
| --- | --- |
| Subscription name | `Azure subscription 1` |
| Subscription ID | `43dabece-3692-4083-9c94-80e9ee9593b7` |
| ARM subscription state | `Enabled` |
| Billing account status | `Active` |
| Billing account type | `Individual` |
| Agreement type | `MicrosoftCustomerAgreement` |
| Billing profile status | `Active` |
| Spending limit | `On` |
| Billing plan | `Microsoft Azure Plan` |
| Billing subscription status | `Disabled` |
| Month-to-date charges | `null` in billing subscription output |
| Consumption usage records | Empty result from `az consumption usage list --top 20` |
| Latest invoice found | `G163497784`, status `Paid` |
| Latest invoice period | 2026-05-01 through 2026-05-31 |
| Latest invoice amount due | `0.0 INR` |
| Latest invoice billed amount | `2881.83 INR`, offset by `-2881.83 INR` credit |

Conclusion: **BILLING RISK EXISTS IF BILLING IS RE-ENABLED**. In the current verified state, the billing subscription is `Disabled`, spending limit is `On`, and Azure rejects write actions with `ReadOnlyDisabledSubscription`, so immediate charge risk appears low. However, persistent deployed resources remain in `rag-rg`; if the subscription/billing is reactivated, these resources could resume cost exposure.

Non-destructive scale-down verification:

- `.\scripts\azure_safe_shutdown.ps1` was run without deletion flags.
- It confirmed no VMs, Web Apps, or Function Apps.
- It attempted to set Container Apps to `--min-replicas 0 --max-replicas 1`.
- Azure rejected those write operations with `ReadOnlyDisabledSubscription`, confirming the subscription is currently disabled/read-only for writes.
- No persistent resources were deleted.

## Full Azure Inventory

### Resource Groups

| Name | Region | Provisioning state | Tags |
| --- | --- | --- | --- |
| `rag-rg` | `eastus` | `Succeeded` | none |

### Resources

| Name | Type | Region | Provisioning / operational state | Tags | Governed RAG? | Billing risk |
| --- | --- | --- | --- | --- | --- | --- |
| `rag-app-identity` | `Microsoft.ManagedIdentity/userAssignedIdentities` | `eastus` | `Succeeded` | `{}` | Yes | Low |
| `rag-law` | `Microsoft.OperationalInsights/workspaces` | `eastus` | `Succeeded`; ingestion status `SubscriptionSuspended`; retention 30 days | none | Yes | Medium if billing resumes |
| `ragkvmilug0430` | `Microsoft.KeyVault/vaults` | `eastus` | `Succeeded`; Standard SKU | `{}` | Yes | Low |
| `ragacrmilug0430` | `Microsoft.ContainerRegistry/registries` | `eastus` | `Succeeded`; Standard SKU; public network enabled; admin disabled | `{}` | Yes | Medium if billing resumes |
| `ragsqzv2rxbkdp3m` | `Microsoft.Storage/storageAccounts` | `eastus` | ARM `Succeeded`; primary status `available`; file-share operation returned `AccountIsDisabled` | `{}` | Yes | Medium if billing resumes |
| `rag-env` | `Microsoft.App/managedEnvironments` | East US | `Succeeded`; default domain `proudpebble-8567eb99.eastus.azurecontainerapps.io`; static IP `40.88.228.221` | none | Yes | Medium if billing resumes |
| `rag-ui` | `Microsoft.App/containerApps` | East US | Container Apps API reports `Failed`; zero revisions | none | Yes | Low currently |
| `rag-api` | `Microsoft.App/containerApps` | East US | Container Apps API reports `Failed`; zero revisions | none | Yes | Low currently |

### Verified Empty Service Categories

- Virtual Machines: none
- App Services / Web Apps: none
- Azure Functions: none
- Azure OpenAI / Cognitive Services: none
- Azure AI Search: none
- Azure SQL: none
- Cosmos DB: none
- PostgreSQL Flexible Server: none
- MySQL Flexible Server: none

## Governed RAG Archival

### Azure Services Used

- Azure Resource Group: `rag-rg`
- Azure Container Apps: `rag-api`, `rag-ui`
- Azure Container Apps Environment: `rag-env`
- Azure Container Registry: `ragacrmilug0430`
- Azure Storage Account: `ragsqzv2rxbkdp3m`
- Azure Files share: `chroma-data` from deployment metadata
- Azure Key Vault: `ragkvmilug0430`
- Azure Key Vault secrets: `OPENAI-API-KEY`, `ANTHROPIC-API-KEY` from deployment metadata
- Log Analytics Workspace: `rag-law`
- User-assigned Managed Identity: `rag-app-identity`

### Container Images

Deployment metadata lists:

- API image: `ragacrmilug0430.azurecr.io/rag-api:latest`
- UI image: `ragacrmilug0430.azurecr.io/rag-ui:latest`

ACR data-plane repository listing failed with a registry access/connectivity error, so repository contents could not be independently listed.

### Environment Variables and Configuration References

From the repository and deployment template:

- `OPENAI_API_KEY`: sourced from Key Vault secret `OPENAI-API-KEY`
- `ANTHROPIC_API_KEY`: sourced from Key Vault secret `ANTHROPIC-API-KEY`
- `CHROMA_PATH`: `/mnt/chroma`
- `BACKEND_API_BASE_URL`: UI points to the API Container App URL
- `NEXT_PUBLIC_API_URL`: UI compatibility variable for the API URL

### Networking Components

- Container Apps environment default domain: `proudpebble-8567eb99.eastus.azurecontainerapps.io`
- Container Apps environment static IP: `40.88.228.221`
- Container Apps outbound IP: `20.84.32.245`
- No VNet integration was reported.
- Storage account public endpoints exist, but file-share operations reported `AccountIsDisabled`.

### Deployment Dependencies

Resource creation order:

1. Resource group `rag-rg`
2. Log Analytics workspace `rag-law`
3. Azure Container Registry `ragacrmilug0430`
4. Storage account `ragsqzv2rxbkdp3m`
5. File service and Azure Files share `chroma-data`
6. Managed identity `rag-app-identity`
7. Key Vault `ragkvmilug0430`
8. Key Vault secrets `OPENAI-API-KEY`, `ANTHROPIC-API-KEY`
9. Container Apps environment `rag-env`
10. Container Apps environment storage mount `chroma-data`
11. API Container App `rag-api`
12. UI Container App `rag-ui`

Deletion order:

1. Container Apps `rag-ui`, `rag-api`
2. Container Apps environment storage binding
3. Container Apps environment `rag-env`
4. Azure Container Registry `ragacrmilug0430`
5. Storage account `ragsqzv2rxbkdp3m`
6. Log Analytics workspace `rag-law`
7. Key Vault `ragkvmilug0430`
8. Managed identity `rag-app-identity`
9. Resource group `rag-rg` only if explicitly desired; current plan preserves it

## Governed RAG Redeployment Checklist

1. Confirm Azure subscription is active and billing/spending limits are acceptable.
2. Confirm local repository is intact.
3. Create or select a resource group.
4. Set environment variables:

```powershell
$env:AZURE_RESOURCE_GROUP="rag-rg"
$env:AZURE_LOCATION="eastus"
$env:AZURE_ACR_NAME="<globally-unique-acr-name>"
$env:AZURE_KEY_VAULT_NAME="<globally-unique-keyvault-name>"
$env:OPENAI_API_KEY="<openai-key>"
$env:ANTHROPIC_API_KEY="<anthropic-key>"
```

5. Build and deploy with:

```powershell
.\deploy.ps1
```

6. Verify resources:

```powershell
az resource list -g $env:AZURE_RESOURCE_GROUP -o table
az containerapp list -g $env:AZURE_RESOURCE_GROUP -o table
az containerapp logs show -n rag-api -g $env:AZURE_RESOURCE_GROUP --tail 100
```

7. Re-ingest private corpus only from controlled storage; do not commit private data.
8. Run application-level verification:

```powershell
py -3.11 runtime_http_verify.py
```

## Redeployment Automation

The repository contains these redeployment assets:

- `infra/main.bicep`
- `deploy.ps1`
- `api/Dockerfile`
- root `Dockerfile` for the UI
- `.env.example`
- `scripts/azure_safe_shutdown.ps1`

The environment can be recreated through `deploy.ps1` after supplying fresh resource names and API keys.

## Cleanup Plan

| Resource | Billing risk if left after billing reactivation | Recommendation | Rationale |
| --- | --- | --- | --- |
| `rag-ui` | Low | DELETE | Failed Container App with no revisions; not needed for archival. |
| `rag-api` | Low | DELETE | Failed Container App with no revisions; not needed for archival. |
| `rag-env` | Medium | DELETE | Platform environment remains deployed and owns domain/static IP/log integration. |
| `ragacrmilug0430` | Medium | DELETE | Standard ACR can incur registry/storage costs if billing resumes. Rebuild images later. |
| `ragsqzv2rxbkdp3m` | Medium | DELETE | Storage account persists; may contain Azure Files/Chroma data. Recreate from script later. |
| `rag-law` | Medium | DELETE | Log Analytics workspace persists with 30-day retention. |
| `ragkvmilug0430` | Low | DELETE | Key Vault only stores deployment secrets; preserve original provider keys outside Azure before deletion. |
| `rag-app-identity` | Low | DELETE | Identity is only useful with deployed apps. |
| `rag-rg` | None/Low | KEEP | Preserving the resource group keeps redeployment target/config continuity. Delete only if you want a fully empty subscription. |

Expected Azure state after approved cleanup:

- `rag-rg` remains.
- No Governed RAG Container Apps remain.
- No Container Apps environment remains.
- No ACR, Storage Account, Key Vault, Log Analytics workspace, or managed identity remains.
- Code and deployment knowledge remain in the repository.

Expected billing conclusion after approved cleanup:

```text
NO BILLING RISK DETECTED
```

This conclusion must be verified after deletion with `az resource list -g rag-rg -o table` and subscription/billing checks.

## Guarded Termination Script

Prepared script:

```powershell
.\scripts\azure_safe_shutdown.ps1
```

This default mode audits and attempts non-destructive stop/deallocate/scale-down actions.
For Container Apps, it sets `--min-replicas 0 --max-replicas 1`, which allows scale-to-zero while satisfying Azure's requirement that max replicas be at least 1.

Approved deletion mode:

```powershell
.\scripts\azure_safe_shutdown.ps1 -DeleteProjectResources -ApprovalPhrase "I APPROVE THE FINAL AZURE TERMINATION PLAN"
```

The script refuses deletion unless the exact approval phrase is supplied.

If Azure continues to report `ReadOnlyDisabledSubscription`, even the approved deletion mode will not be able to delete resources until the subscription is re-enabled or Azure support/portal cleanup becomes available.

## API Key Reuse

OpenAI and Anthropic API keys are provider-level credentials, not Azure-project-locked credentials. Deleting Azure resources or Key Vault copies does not invalidate the original OpenAI/Anthropic keys. They remain reusable in future builds if they are still valid in the OpenAI and Anthropic accounts.

Before deleting Key Vault, ensure the keys are stored somewhere secure outside Azure if you need them later.
