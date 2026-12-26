#!/usr/bin/env bash
# entra-app.sh KEY_FOLDER -- the pilot's app registration with the least rights, and the five sign-in files in KEY_FOLDER/entra. Prints no ID.
# Rights: none. No permission to Microsoft Graph, no client secret, no token by the implicit flow, this directory only, one exact return address,
# and sign-in only for users that are assigned to the app. "pilot.ps1 -Step Remove" deletes it for good.
set -euo pipefail; umask 077; export MSYS_NO_PATHCONV=1; name="Governed RAG pilot"; k=$1; here=$(cd "$(dirname "$0")" && pwd)
az() { command az "$@" --only-show-errors | tr -d '\r'; }
[ "$(az ad app list --display-name "$name" --query 'length(@)' -o tsv)" = 0 ] || { echo "STOP | an app with this name exists"; exit 1; }
app=$(az ad app create --display-name "$name" --sign-in-audience AzureADMyOrg --web-redirect-uris https://127.0.0.1:3030/auth/entra/callback --enable-access-token-issuance false --enable-id-token-issuance false --query appId -o tsv); echo "app registered"
for i in 1 2 3 4 5 6; do sp=$(az ad sp create --id "$app" --query id -o tsv 2>/dev/null) && [ -n "$sp" ] && break; sleep 5; done; [ -n "$sp" ]
az ad sp update --id "$sp" --set appRoleAssignmentRequired=true
me=$(az ad signed-in-user show --query id -o tsv); tenant=$(az account show --query tenantId -o tsv)
printf '{"principalId":"%s","resourceId":"%s","appRoleId":"00000000-0000-0000-0000-000000000000"}' "$me" "$sp" > "$k/assign.json"
az rest --method post --url "https://graph.microsoft.com/v1.0/servicePrincipals/$sp/appRoleAssignedTo" --headers Content-Type=application/json --body "@$k/assign.json" -o none; rm "$k/assign.json"; echo "only the owner is assigned"
bash "$here/entra-files.sh" "$k/entra" "$tenant" "$app" "$me"
az ad app credential reset --id "$app" --cert "@$k/entra/client-cert.pem" -o none; echo "the app knows the public certificate only"
az ad app show --id "$app" --query '{audience:signInAudience,returnAddresses:web.redirectUris,implicit:web.implicitGrantSettings,permissions:requiredResourceAccess,secrets:length(passwordCredentials),certificates:length(keyCredentials),publicClient:isFallbackPublicClient,exposedApi:length(api.oauth2PermissionScopes)}' -o json
echo "assignment required: $(az ad sp show --id "$app" --query appRoleAssignmentRequired -o tsv); assigned: $(az rest --method get --url "https://graph.microsoft.com/v1.0/servicePrincipals/$sp/appRoleAssignedTo" --query 'length(value)' -o tsv); granted permissions: $(az rest --method get --url "https://graph.microsoft.com/v1.0/servicePrincipals/$sp/oauth2PermissionGrants" --query 'length(value)' -o tsv)"
echo ENTRA_APP_COMPLETE
