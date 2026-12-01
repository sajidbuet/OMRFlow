<#
.SYNOPSIS
    Deploy the OMRFlow website to the omrflow-site Cloudflare Worker
    (https://sajidlab.org/OMRFlow/ and its workers.dev preview).

.DESCRIPTION
    Copies the pages into site-dist/OMRFlow/ (git-ignored) so asset paths equal
    URL paths, then runs `wrangler deploy` with site/wrangler.jsonc.

    Credentials never touch the repository: log in once with
    `npx wrangler login` (stored in your user profile), and pass the account
    with -AccountId or the CLOUDFLARE_ACCOUNT_ID environment variable.

.PARAMETER AccountId
    Cloudflare account ID. Defaults to $env:CLOUDFLARE_ACCOUNT_ID.

.PARAMETER DryRun
    Build site-dist and show what would be uploaded, without deploying.
#>
[CmdletBinding()]
param(
    [string] $AccountId = $env:CLOUDFLARE_ACCOUNT_ID,
    [switch] $DryRun
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$siteDir = $PSScriptRoot
$repo = Split-Path $siteDir -Parent
$dist = Join-Path $repo 'site-dist'
$target = Join-Path $dist 'OMRFlow'

if (Test-Path $dist) { Remove-Item -Recurse -Force $dist }
New-Item -ItemType Directory -Force $target | Out-Null
$exclude = @('README.md', 'wrangler.jsonc', 'worker.js', 'deploy.ps1', '.assetsignore')
Get-ChildItem $siteDir -Force | Where-Object { $exclude -notcontains $_.Name } |
    Copy-Item -Destination $target -Recurse -Force
Set-Content -Path (Join-Path $dist '_headers') -Encoding utf8NoBOM -Value @'
/OMRFlow/*
  X-Content-Type-Options: nosniff
  Referrer-Policy: strict-origin-when-cross-origin
  X-Frame-Options: DENY
'@
Get-ChildItem $dist -Recurse -File | ForEach-Object { $_.FullName.Substring($dist.Length) }

if (-not $AccountId) { throw 'Set CLOUDFLARE_ACCOUNT_ID or pass -AccountId.' }
$env:CLOUDFLARE_ACCOUNT_ID = $AccountId
Push-Location $siteDir
try {
    $arguments = @('--yes', 'wrangler@4', 'deploy', '--config', 'wrangler.jsonc')
    if ($DryRun) { $arguments += '--dry-run' }
    & npx @arguments
    if ($LASTEXITCODE -ne 0) { throw "wrangler deploy failed ($LASTEXITCODE)." }
}
finally { Pop-Location }
