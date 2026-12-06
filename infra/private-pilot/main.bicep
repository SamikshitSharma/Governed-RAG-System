targetScope = 'resourceGroup'

@description('Exact public IPv4 address for operator SSH without a CIDR suffix.')
@minLength(7)
@maxLength(15)
param operatorIpv4 string

@description('SSH public key only.')
@secure()
param sshPublicKey string

@allowed([
  '2'
  '3'
])
param zone string = '2'

param prefix string = 'grag-pilot'
param deleteByUtc string
@description('Validated plan deallocateUtc in YYYY-MM-DDTHH:mm:ssZ format.')
@minLength(20)
@maxLength(20)
param deallocateUtc string
param pilotRunId string
@allowed(['centralindia'])
param location string = 'centralindia'
param adminUsername string = 'ragoperator'
param platformImageVersion string = '24.04.202611301'

var tags = {
  workload: 'governed-rag-private-pilot'
  deleteByUtc: deleteByUtc
  pilotRunId: pilotRunId
}

// Create the single regional watcher inside the pilot group before Azure creates a VNet.
// No Network Watcher diagnostic jobs or flow logs are configured.
resource watcher 'Microsoft.Network/networkWatchers@2024-05-01' = {
  name: '${prefix}-watcher'
  location: location
  tags: tags
}

resource nsg 'Microsoft.Network/networkSecurityGroups@2024-05-01' = {
  name: '${prefix}-nsg'
  location: location
  tags: tags
  properties: {
    securityRules: [
      {
        name: 'operator-ssh'
        properties: {
          priority: 100
          protocol: 'Tcp'
          sourcePortRange: '*'
          destinationPortRange: '22'
          sourceAddressPrefix: '${operatorIpv4}/32'
          destinationAddressPrefix: '*'
          access: 'Allow'
          direction: 'Inbound'
        }
      }
      {
        name: 'deny-other-inbound'
        properties: {
          priority: 200
          protocol: '*'
          sourcePortRange: '*'
          destinationPortRange: '*'
          sourceAddressPrefix: '*'
          destinationAddressPrefix: '*'
          access: 'Deny'
          direction: 'Inbound'
        }
      }
    ]
  }
}

resource vnet 'Microsoft.Network/virtualNetworks@2024-05-01' = {
  name: '${prefix}-net'
  location: location
  tags: tags
  dependsOn: [
    watcher
  ]
  properties: {
    addressSpace: {
      addressPrefixes: [
        '10.71.0.0/24'
      ]
    }
    subnets: [
      {
        name: 'private-pilot'
        properties: {
          addressPrefix: '10.71.0.0/27'
          defaultOutboundAccess: false
          networkSecurityGroup: {
            id: nsg.id
          }
        }
      }
    ]
  }
}

resource ip 'Microsoft.Network/publicIPAddresses@2024-05-01' = {
  name: '${prefix}-ssh'
  location: location
  zones: [
    zone
  ]
  sku: {
    name: 'Standard'
    tier: 'Regional'
  }
  tags: tags
  properties: {
    publicIPAllocationMethod: 'Static'
    publicIPAddressVersion: 'IPv4'
  }
}

resource nic 'Microsoft.Network/networkInterfaces@2024-05-01' = {
  name: '${prefix}-nic'
  location: location
  tags: tags
  properties: {
    ipConfigurations: [
      {
        name: 'private-pilot'
        properties: {
          primary: true
          privateIPAllocationMethod: 'Dynamic'
          publicIPAddress: {
            id: ip.id
            properties: {
              deleteOption: 'Delete'
            }
          }
          subnet: {
            id: resourceId('Microsoft.Network/virtualNetworks/subnets', vnet.name, 'private-pilot')
          }
        }
      }
    ]
  }
}

resource vm 'Microsoft.Compute/virtualMachines@2024-11-01' = {
  name: prefix
  location: location
  zones: [
    zone
  ]
  tags: tags
  properties: {
    hardwareProfile: {
      vmSize: 'Standard_B2as_v2'
    }
    osProfile: {
      computerName: prefix
      adminUsername: adminUsername
      linuxConfiguration: {
        disablePasswordAuthentication: true
        ssh: {
          publicKeys: [
            {
              path: '/home/${adminUsername}/.ssh/authorized_keys'
              keyData: sshPublicKey
            }
          ]
        }
      }
    }
    securityProfile: {
      securityType: 'TrustedLaunch'
      uefiSettings: {
        secureBootEnabled: true
        vTpmEnabled: true
      }
    }
    storageProfile: {
      imageReference: {
        publisher: 'Canonical'
        offer: 'ubuntu-24_04-lts'
        sku: 'server'
        version: platformImageVersion
      }
      osDisk: {
        name: '${prefix}-os'
        createOption: 'FromImage'
        diskSizeGB: 64
        deleteOption: 'Delete'
        managedDisk: {
          storageAccountType: 'StandardSSD_LRS'
        }
      }
      dataDisks: [
        {
          lun: 0
          name: '${prefix}-state'
          createOption: 'Empty'
          caching: 'None'
          deleteOption: 'Delete'
          diskSizeGB: 32
          managedDisk: {
            storageAccountType: 'StandardSSD_LRS'
          }
        }
      ]
    }
    networkProfile: {
      networkInterfaces: [
        {
          id: nic.id
          properties: {
            primary: true
            deleteOption: 'Delete'
          }
        }
      ]
    }
    diagnosticsProfile: {
      bootDiagnostics: {
        enabled: false
      }
    }
  }
}

resource shutdown 'Microsoft.DevTestLab/schedules@2018-09-15' = {
  name: 'shutdown-computevm-${vm.name}'
  location: location
  tags: tags
  properties: {
    targetResourceId: vm.id
    taskType: 'ComputeVmShutdownTask'
    status: 'Enabled'
    timeZoneId: 'UTC'
    dailyRecurrence: {
      time: '${substring(deallocateUtc, 11, 2)}${substring(deallocateUtc, 14, 2)}'
    }
    notificationSettings: {
      status: 'Disabled'
      timeInMinutes: 30
    }
  }
}

output vmName string = vm.name
output sshAddress string = ip.properties.ipAddress
