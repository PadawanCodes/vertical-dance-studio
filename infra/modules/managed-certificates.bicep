param location string
param appServicePlanId string
param customDomainName string

resource apexCertificate 'Microsoft.Web/certificates@2023-12-01' = {
  name: 'cert-${replace(customDomainName, '.', '-')}'
  location: location
  properties: {
    canonicalName: customDomainName
    hostNames: [
      customDomainName
    ]
    serverFarmId: appServicePlanId
  }
}

resource wwwCertificate 'Microsoft.Web/certificates@2023-12-01' = {
  name: 'cert-www-${replace(customDomainName, '.', '-')}'
  location: location
  properties: {
    canonicalName: 'www.${customDomainName}'
    hostNames: [
      'www.${customDomainName}'
    ]
    serverFarmId: appServicePlanId
  }
  dependsOn: [
    apexCertificate
  ]
}

output apexCertificateThumbprint string = apexCertificate.properties.thumbprint
output wwwCertificateThumbprint string = wwwCertificate.properties.thumbprint