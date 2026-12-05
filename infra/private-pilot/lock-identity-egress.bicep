targetScope = 'resourceGroup'

// Apply after Ubuntu bootstrap and SSH host-key verification, before mounting Entra credentials.
resource nsg 'Microsoft.Network/networkSecurityGroups@2024-05-01' existing = {
  name: 'grag-pilot-nsg'
}

resource identity 'Microsoft.Network/networkSecurityGroups/securityRules@2024-05-01' = {
  parent: nsg
  name: 'entra-authority-https'
  properties: {
    direction: 'Outbound'
    priority: 100
    access: 'Allow'
    protocol: 'Tcp'
    sourceAddressPrefix: '*'
    sourcePortRange: '*'
    destinationAddressPrefix: 'AzureActiveDirectory'
    destinationPortRange: '443'
  }
}

resource dns 'Microsoft.Network/networkSecurityGroups/securityRules@2024-05-01' = {
  parent: nsg
  name: 'azure-platform-dns'
  properties: {
    direction: 'Outbound'
    priority: 110
    access: 'Allow'
    protocol: '*'
    sourceAddressPrefix: '*'
    sourcePortRange: '*'
    destinationAddressPrefix: 'AzurePlatformDNS'
    destinationPortRange: '53'
  }
}

resource metadata 'Microsoft.Network/networkSecurityGroups/securityRules@2024-05-01' = {
  parent: nsg
  name: 'deny-platform-metadata'
  properties: {
    direction: 'Outbound'
    priority: 120
    access: 'Deny'
    protocol: '*'
    sourceAddressPrefix: '*'
    sourcePortRange: '*'
    destinationAddressPrefix: 'AzurePlatformIMDS'
    destinationPortRange: '*'
  }
}

resource deny 'Microsoft.Network/networkSecurityGroups/securityRules@2024-05-01' = {
  parent: nsg
  name: 'deny-other-egress'
  dependsOn: [
    identity
    dns
    metadata
  ]
  properties: {
    direction: 'Outbound'
    priority: 200
    access: 'Deny'
    protocol: '*'
    sourceAddressPrefix: '*'
    sourcePortRange: '*'
    destinationAddressPrefix: '*'
    destinationPortRange: '*'
  }
}
