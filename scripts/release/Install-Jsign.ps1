<#
.SYNOPSIS
    Install Jsign, the open-source Authenticode signing tool, at a pinned
    version, and return the path of its jar.

.DESCRIPTION
    Jsign (https://github.com/ebourg/jsign, Apache License 2.0) signs Windows
    executables and installers from Java, on any platform, without the Windows
    SDK's signtool. It reads a PKCS#12 (.pfx) file and also cloud keystores
    such as Azure Trusted Signing, so the release workflow does not have to
    change when a real certificate arrives.

    The jar is downloaded from the project's GitHub release and refused unless
    its SHA-256 matches the value pinned here. To upgrade: change $Version and
    $Sha256 together, after downloading the new jar and hashing it yourself.

    Idempotent: a jar already present with the right hash is reused.

    Requires Java 8 or newer on PATH (GitHub's Windows runners have it).

.PARAMETER Destination
    Directory to install into. Defaults to %LOCALAPPDATA%\Programs\jsign.

.OUTPUTS
    The full path of the verified jar.

.EXAMPLE
    $jar = .\scripts\release\Install-Jsign.ps1
#>
[CmdletBinding()]
param(
    [string] $Destination = (Join-Path $env:LOCALAPPDATA 'Programs\jsign')
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$Version = '7.6'
# SHA-256 of jsign-7.6.jar as served by github.com/ebourg/jsign/releases/tag/7.6
# (hashed when pinned, 2026-12-01).
$Sha256 = '6CF58AA080E7FF82656F320CFF8D4A3BFF30408DF8766806DCBA3740DD839FA5'
$Url = "https://github.com/ebourg/jsign/releases/download/$Version/jsign-$Version.jar"

$jar = Join-Path $Destination "jsign-$Version.jar"

function Test-JarHash([string] $Path) {
    (Test-Path -LiteralPath $Path) -and
        ((Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash -eq $Sha256)
}

if (-not (Test-JarHash $jar)) {
    New-Item -ItemType Directory -Force $Destination | Out-Null
    $partial = "$jar.download"
    Write-Host "Downloading Jsign $Version from $Url" -ForegroundColor Cyan
    Invoke-WebRequest -Uri $Url -OutFile $partial -UseBasicParsing
    $actual = (Get-FileHash -LiteralPath $partial -Algorithm SHA256).Hash
    if ($actual -ne $Sha256) {
        Remove-Item -LiteralPath $partial -Force
        throw "Jsign $Version download has SHA-256 $actual, expected $Sha256. Refusing to use it."
    }
    Move-Item -LiteralPath $partial -Destination $jar -Force
}

if (-not (Get-Command java -ErrorAction SilentlyContinue)) {
    throw "Jsign is installed at $jar but Java is not on PATH. Install a Java 8+ runtime."
}

Write-Host "Jsign $Version : $jar (SHA-256 verified)"
$jar
