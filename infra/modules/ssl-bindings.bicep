param appServiceName string
param customDomainName string
param apexCertificateThumbprint string
param wwwCertificateThumbprint string

resource appService 'Microsoft.Web/sites@2023-12-01' existing = {
  name: appServiceName
}

resource apexSslBinding 'Microsoft.Web/sites/hostNameBindings@2023-12-01' = {
  parent: appService
  name: customDomainName
  properties: {
    siteName: appService.name
    hostNameType: 'Verified'
    sslState: 'SniEnabled'
    thumbprint: apexCertificateThumbprint
  }
}

resource wwwSslBinding 'Microsoft.Web/sites/hostNameBindings@2023-12-01' = {
  parent: appService
  name: 'www.${customDomainName}'
  properties: {
    siteName: appService.name
    hostNameType: 'Verified'
    sslState: 'SniEnabled'
    thumbprint: wwwCertificateThumbprint
  }
  dependsOn: [
    apexSslBinding
  ]
}