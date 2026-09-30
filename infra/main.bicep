targetScope = 'subscription'

@minLength(1)
@maxLength(64)
param environmentName string

@minLength(1)
param location string

param sessionId string
param deployedBy string
param createdAt string

param resourceGroupName string = 'rg-vertical-prod-da15'
param appServicePlanName string = 'asp-vertical-prod-da15'
param appServiceName string = 'app-vertical-prod-da15'
param logAnalyticsWorkspaceName string = 'log-vertical-prod-da15'
param applicationInsightsName string = 'appi-vertical-prod-da15'
param customDomainName string = 'verticalarts.ro'
param appServiceInboundIpAddress string

@secure()
param flaskSecretKey string

@secure()
param adminPassword string = ''

@secure()
param smtpPassword string = ''

param adminEmail string = ''
param adminFullName string = 'Studio Admin'
param smtpHost string = ''
param smtpPort string = '587'
param smtpUsername string = ''
param smtpFrom string = ''
param smtpUseTls string = 'true'

var tags = {
  'app-onboard-skill': 'true'
  'app-onboard-session-id': sessionId
  'created-at': createdAt
  environment: environmentName
  'deployed-by': deployedBy
}

resource resourceGroup 'Microsoft.Resources/resourceGroups@2023-07-01' = {
  name: resourceGroupName
  location: location
  tags: tags
}

module dnsZone './modules/dns-zone.bicep' = {
  name: 'dns-zone'
  scope: resourceGroup
  params: {
    tags: tags
    domainName: customDomainName
    appServiceInboundIpAddress: appServiceInboundIpAddress
    appServiceDefaultHostName: appService.outputs.defaultHostName
    customDomainVerificationId: appService.outputs.customDomainVerificationId
  }
}

module logAnalytics './modules/log-analytics.bicep' = {
  name: 'log-analytics'
  scope: resourceGroup
  params: {
    location: location
    tags: tags
    workspaceName: logAnalyticsWorkspaceName
  }
}

module applicationInsights './modules/application-insights.bicep' = {
  name: 'application-insights'
  scope: resourceGroup
  params: {
    location: location
    tags: tags
    applicationInsightsName: applicationInsightsName
    workspaceResourceId: logAnalytics.outputs.workspaceId
  }
}

module appService './modules/app-service.bicep' = {
  name: 'app-service'
  scope: resourceGroup
  params: {
    location: location
    tags: tags
    appServicePlanName: appServicePlanName
    appServiceName: appServiceName
    customDomainName: customDomainName
    applicationInsightsConnectionString: applicationInsights.outputs.connectionString
    flaskSecretKey: flaskSecretKey
    adminEmail: adminEmail
    adminPassword: adminPassword
    adminFullName: adminFullName
    smtpHost: smtpHost
    smtpPort: smtpPort
    smtpUsername: smtpUsername
    smtpPassword: smtpPassword
    smtpFrom: smtpFrom
    smtpUseTls: smtpUseTls
  }
}

module roleAssignments './modules/role-assignments.bicep' = {
  name: 'role-assignments'
  scope: resourceGroup
  params: {
    appPrincipalId: appService.outputs.principalId
  }
}

module managedCertificates './modules/managed-certificates.bicep' = {
  name: 'managed-certificates'
  scope: resourceGroup
  params: {
    location: location
    appServicePlanId: appService.outputs.appServicePlanId
    customDomainName: customDomainName
  }
  dependsOn: [
    dnsZone
  ]
}

module sslBindings './modules/ssl-bindings.bicep' = {
  name: 'ssl-bindings'
  scope: resourceGroup
  params: {
    appServiceName: appService.outputs.appServiceName
    customDomainName: customDomainName
    apexCertificateThumbprint: managedCertificates.outputs.apexCertificateThumbprint
    wwwCertificateThumbprint: managedCertificates.outputs.wwwCertificateThumbprint
  }
}

output resourceGroupName string = resourceGroup.name
output appServiceName string = appService.outputs.appServiceName
output appServiceUrl string = 'https://${appService.outputs.defaultHostName}'
output appPrincipalId string = roleAssignments.outputs.appPrincipalId
output customDomainName string = customDomainName
output dnsNameServers array = dnsZone.outputs.nameServers
