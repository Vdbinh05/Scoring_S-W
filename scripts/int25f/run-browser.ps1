param(
  [Parameter(Mandatory=$true)][string]$EnvFile,
  [Parameter(Mandatory=$true)][string]$EvidenceDir,
  [ValidateSet('18','Quota','Composite','Contrast','Enqueue','Recovered','Before','After','Ux','Supplemental','OcrNegative','EnqueueBrokenOcr','CheckBrokenOcr')][string]$Mode = '18'
)
$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
$envFilePath = (Resolve-Path -LiteralPath $EnvFile).Path
$null = New-Item -ItemType Directory -Path $EvidenceDir -Force
$evidencePath = (Resolve-Path -LiteralPath $EvidenceDir).Path
$values = ConvertFrom-StringData (Get-Content -LiteralPath $envFilePath -Raw)
if ($values.LUMIBAND_PROJECT -notmatch '^lumiband-int25f-[a-z0-9-]+$' -or $values.LUMIBAND_PROJECT -like '*demo*') {
  throw 'Select an isolated INT-25F Compose project.'
}
if ($values.LUMIBAND_PORT -notmatch '^\d+$' -or [int]$values.LUMIBAND_PORT -in 3163,3164,48225) {
  throw 'Use a dedicated QA port.'
}
$env:FE24_WEB_DIR = Join-Path $repo 'apps/web'
$env:FE24_ORIGIN = 'http://127.0.0.1:' + $values.LUMIBAND_PORT
$env:FE24FR_API_ORIGIN = $env:FE24_ORIGIN
$env:FE24FR_BUILD_ID = (Get-Content -LiteralPath (Join-Path $evidencePath 'build-id.txt') -Raw).Trim()
$env:FE24_ACCOUNTS_FILE = (Resolve-Path -LiteralPath (Join-Path $evidencePath '.env.accounts')).Path
$env:FE24_BROWSER_EVIDENCE = Join-Path $evidencePath "browser-$Mode"
$env:LUMIBAND_QA_ROOT = $repo
$env:LUMIBAND_QA_ENV = $envFilePath
$env:FE24_EXTENDED = '1'
$env:FE24_RECOVERY = '1'
$env:FE24_CURRENT_SOLAR = '1'
$env:FE24F_RECEIPTS = '1'
$env:FE24F_AUTH_EXPIRY = '1'
$env:FE24F_WEB_LOCKS = '1'
$env:FE24F_PYTHON = (Get-Command python).Source
$env:FE24F_PG_PASSWORD_FILE = $envFilePath
$env:FE24_VISUAL_FILE = Join-Path $env:FE24_WEB_DIR 'tests/fixtures/sw-api-v2-fixtures/synthetic-visuals/r001.png'
Remove-Item Env:FE24F_QUOTA_UI,Env:FE24_JOURNEYS,Env:FE24FR_COMPOSITE_FAILURE -ErrorAction SilentlyContinue
if ($Mode -eq 'Quota') {
  $env:FE24F_QUOTA_UI = '1'
  $env:FE24_JOURNEYS = 'frontend-quota-exhausted-state-injected-job-response'
}
if ($Mode -eq 'Composite') {
  $env:FE24FR_COMPOSITE_FAILURE = '1'
  $env:FE24_JOURNEYS = 'frontend-composite-response-loss-keeps-individual-results'
}
Push-Location -LiteralPath $evidencePath
try {
  switch ($Mode) {
    {$_ -in '18','Quota','Composite'} { node (Join-Path $PSScriptRoot 'real-browser-smoke.mjs') }
    'Contrast' { node (Join-Path $PSScriptRoot 'verify-contrast.mjs') }
    default { node (Join-Path $PSScriptRoot 'verify-runtime.mjs') $Mode.ToLowerInvariant() }
  }
  $code = $LASTEXITCODE
} finally {
  Pop-Location
}
exit $code
