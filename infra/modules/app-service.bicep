param location string
param tags object
param appServicePlanName string
param appServiceName string
param customDomainName string
param applicationInsightsConnectionString string

@secure()
param flaskSecretKey string

@secure()
param adminPassword string

@secure()
param smtpPassword string

param adminEmail string
param adminFullName string
param smtpHost string
param smtpPort string
param smtpUsername string
param smtpFrom string
param smtpUseTls string

resource appServicePlan 'Microsoft.Web/serverfarms@2026-08-01' = {
  name: appServicePlanName
  location: location
  kind: 'linux'
  tags: tags
  sku: {
    name: 'S1'
    tier: 'Standard'
    size: 'S1'
    capacity: 1
  }
  properties: {
    reserved: true
  }
}

resource appService 'Microsoft.Web/sites@2026-08-01' = {
  name: appServiceName
  location: location
  kind: 'app,linux'
  tags: tags
  identity: {
    type: 'SystemAssigned'
  }
  properties: {
    serverFarmId: appServicePlan.id
    httpsOnly: true
    clientAffinityEnabled: false
    publicNetworkAccess: 'Enabled'
    siteConfig: {
      appCommandLine: 'gunicorn --bind=0.0.0.0 --timeout 120 app:app'
      alwaysOn: true
      ftpsState: 'Disabled'
      http20Enabled: true
      linuxFxVersion: 'PYTHON|3.12'
      minTlsVersion: '1.2'
      numberOfWorkers: 1
      appSettings: [
        {
          name: 'SCM_DO_BUILD_DURING_DEPLOYMENT'
          value: 'true'
        }
        {
          name: 'ENABLE_ORYX_BUILD'
          value: 'true'
        }
        {
          name: 'ORYX_DISABLE_COMPRESSION'
          value: 'true'
        }
        {
          name: 'WEBSITES_CONTAINER_START_TIME_LIMIT'
          value: '1800'
        }
        {
          name: 'WEBSITES_ENABLE_APP_SERVICE_STORAGE'
          value: 'true'
        }
        {
          name: 'STUDIO_DB_PATH'
          value: '/home/data/studio.db'
        }
        {
          name: 'STUDIO_UPLOADS_PATH'
          value: '/home/data/pole_move_uploads'
        }
        {
          name: 'CANONICAL_HOST'
          value: customDomainName
        }
        {
          name: 'FLASK_SECRET_KEY'
          value: flaskSecretKey
        }
        {
          name: 'ADMIN_EMAIL'
          value: adminEmail
        }
        {
          name: 'ADMIN_PASSWORD'
          value: adminPassword
        }
        {
          name: 'ADMIN_FULL_NAME'
          value: adminFullName
        }
        {
          name: 'APP_TIMEZONE'
          value: 'Europe/Bucharest'
        }
        {
          name: 'WRITE_RATE_WINDOW_SECONDS'
          value: '10'
        }
        {
          name: 'WRITE_RATE_MAX_ATTEMPTS'
          value: '5'
        }
        {
          name: 'SCHEDULE_PAGE_CACHE_SECONDS'
          value: '5'
        }
        {
          name: 'SMTP_HOST'
          value: smtpHost
        }
        {
          name: 'SMTP_PORT'
          value: smtpPort
        }
        {
          name: 'SMTP_USERNAME'
          value: smtpUsername
        }
        {
          name: 'SMTP_PASSWORD'
          value: smtpPassword
        }
        {
          name: 'SMTP_FROM'
          value: smtpFrom
        }
        {
          name: 'SMTP_USE_TLS'
          value: smtpUseTls
        }
        {
          name: 'APPLICATIONINSIGHTS_CONNECTION_STRING'
          value: applicationInsightsConnectionString
        }
        {
          name: 'ApplicationInsightsAgent_EXTENSION_VERSION'
          value: '~3'
        }
      ]
    }
  }
}

resource scmAuth 'Microsoft.Web/sites/basicPublishingCredentialsPolicies@2026-08-01' = {
  parent: appService
  name: 'scm'
  properties: {
    allow: false
  }
}

resource ftpAuth 'Microsoft.Web/sites/basicPublishingCredentialsPolicies@2026-08-01' = {
  parent: appService
  name: 'ftp'
  properties: {
    allow: false
  }
}

resource apexHostNameBinding 'Microsoft.Web/sites/hostNameBindings@2023-12-01' = {
  parent: appService
  name: customDomainName
  properties: {
    siteName: appService.name
    hostNameType: 'Verified'
  }
}

resource wwwHostNameBinding 'Microsoft.Web/sites/hostNameBindings@2023-12-01' = {
  parent: appService
  name: 'www.${customDomainName}'
  properties: {
    siteName: appService.name
    hostNameType: 'Verified'
  }
  dependsOn: [
    apexHostNameBinding
  ]
}

output appServiceId string = appService.id
output appServicePlanId string = appServicePlan.id
output appServiceName string = appService.name
output defaultHostName string = appService.properties.defaultHostName
output customDomainVerificationId string = appService.properties.customDomainVerificationId
output principalId string = appService.identity.principalId
