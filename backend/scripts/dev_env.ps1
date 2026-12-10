# Dot-source from each local test terminal: . .\scripts\dev_env.ps1
# Synthetic local environment only. Production uses .env.example and secret injection.
$workspaceRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$fixturePath = Join-Path $workspaceRoot 'work\manual'
$storePath = Join-Path $workspaceRoot 'work\label_store'
$dbPath = (Join-Path $workspaceRoot 'work\labels.db').Replace('\','/')
New-Item -ItemType Directory -Force (Join-Path $workspaceRoot 'work') | Out-Null
$env:LABEL_DATABASE_URL = 'sqlite:///' + $dbPath
$env:LABEL_STORE_URI = ([System.Uri]$storePath).AbsoluteUri
$env:LABEL_INPUT_ROOTS = ConvertTo-Json -Compress -InputObject @(([System.Uri]$fixturePath).AbsoluteUri)
$env:LABEL_RELEASE = 'phase5-5.0.0-manual'
$env:LABEL_TEST_MODE = '1'
$env:JWKS_URL = 'http://127.0.0.1:8765/jwks.json'
$env:JWT_ISSUER = 'http://127.0.0.1:8765'
$env:JWT_AUDIENCE = 'maatitrace-ml'
$env:JWT_ROLES_CLAIM = 'roles'
$env:NO_PROXY = '127.0.0.1,localhost'
Write-Output 'Synthetic Phase 5 environment set for this terminal.'



