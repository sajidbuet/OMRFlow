<#
.SYNOPSIS
    Compile the OMRFlow Windows installer with Inno Setup.

.DESCRIPTION
    Wraps the bundle built by Build-App.ps1 into
    `dist/installer/OMRFlow-<version>-Setup-x64.exe`.

    Requires Inno Setup 6 (https://jrsoftware.org/isdl.php). It is a
    developer tool and is not installed automatically; if it is missing this
    script says exactly how to install it and exits non-zero rather than
    silently producing nothing.

        winget install --id JRSoftware.InnoSetup

    The version is read from the package and passed to the compiler, so the
    installer, the executable it installs and the About dialog cannot
    disagree.

    Signing: when OMRFLOW_SIGN_KEYSTORE is set (see Invoke-CodeSigning.ps1),
    Inno Setup is given a SignTool that calls Invoke-CodeSigning.ps1, so the
    setup program and its embedded uninstaller are both Authenticode-signed
    with Jsign, and the result is checked. Otherwise the installer is
    UNSIGNED, SmartScreen will warn, and this script says so. See
    docs/wiki/Installation.md.

.PARAMETER Iscc
    Path to ISCC.exe. Found automatically in the usual locations.

.EXAMPLE
    .\scripts\release\Build-Installer.ps1
#>
[CmdletBinding()]
param(
    [string] $Iscc
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$repositoryRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path

function Find-Iscc {
    # `Get-Command` returns nothing when the command is absent, and under
    # Set-StrictMode reading a property off that is an error rather than
    # $null - so it is resolved separately instead of inline.
    $onPath = Get-Command 'iscc' -ErrorAction SilentlyContinue
    $candidates = @(
        $(if ($onPath) { $onPath.Source }),
        "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
        "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
        "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
    )
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path $candidate)) { return $candidate }
    }
    return $null
}

try {
    $version = & (Join-Path $PSScriptRoot 'Get-OMRFlowVersion.ps1')
    Write-Host "Building the installer for OMRFlow $($version.Version)" -ForegroundColor Cyan

    $bundle = Join-Path $repositoryRoot 'dist\OMRFlow'
    if (-not (Test-Path (Join-Path $bundle 'OMRFlow.exe'))) {
        throw "No application bundle at $bundle. Run Build-App.ps1 first."
    }

    $builtVersion = (Get-Item (Join-Path $bundle 'OMRFlow.exe')).VersionInfo.ProductVersion
    if ($builtVersion -ne $version.Version) {
        throw "The bundle in dist\OMRFlow is version '$builtVersion' but the package says '$($version.Version)'. Rebuild it."
    }

    if (-not $Iscc) { $Iscc = Find-Iscc }
    if (-not $Iscc) {
        Write-Host ''
        Write-Error @'
Inno Setup 6 was not found, so the installer cannot be compiled here.

Install it with:

    winget install --id JRSoftware.InnoSetup

or download it from https://jrsoftware.org/isdl.php, then run this script
again. The application bundle in dist\OMRFlow is already built and is
unaffected.
'@
        exit 1
    }
    Write-Host "  compiler : $Iscc"

    $outputDir = Join-Path $repositoryRoot 'dist\installer'
    New-Item -ItemType Directory -Force $outputDir | Out-Null

    $isccArguments = @(
        "/DAppVersion=$($version.Version)",
        "/DAppNumericVersion=$($version.NumericVersion)",
        "/DSourceDir=$bundle",
        "/DOutputDir=$outputDir"
    )
    $signing = [bool] $env:OMRFLOW_SIGN_KEYSTORE
    if ($signing) {
        # Inno Setup substitutes $f with the quoted file to sign and $q with a
        # quote. The secrets stay in the environment Invoke-CodeSigning.ps1
        # inherits; nothing sensitive is on this command line.
        $signer = Join-Path $PSScriptRoot 'Invoke-CodeSigning.ps1'
        $pwsh = (Get-Process -Id $PID).Path
        $isccArguments += '/DSign'
        $isccArguments += "/Somrflowsign=`$q$pwsh`$q -NoProfile -NonInteractive -File `$q$signer`$q -Require -Path `$f"
        Write-Host '  signing  : enabled (Jsign via Invoke-CodeSigning.ps1)'
    }
    $isccArguments += (Join-Path $repositoryRoot 'packaging\omrflow.iss')

    & $Iscc @isccArguments
    if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed ($LASTEXITCODE)." }

    $installer = Join-Path $outputDir "OMRFlow-$($version.Version)-Setup-x64.exe"
    if (-not (Test-Path $installer)) {
        throw "Inno Setup reported success but $installer does not exist."
    }

    $size = [math]::Round((Get-Item $installer).Length / 1MB, 1)
    Write-Host ''
    Write-Host "Built $installer  -  $size MB" -ForegroundColor Green
    $signature = Get-AuthenticodeSignature -LiteralPath $installer
    if ($signing) {
        if ($signature.Status -eq 'NotSigned') { throw "Signing was configured but $installer is not signed." }
        Write-Host "  signed  : $($signature.Status) - $($signature.SignerCertificate.Subject)"
    }
    else {
        Write-Host '  UNSIGNED: Windows SmartScreen will warn. See docs/wiki/Installation.md.'
    }
    Write-Host "  next    : .\scripts\release\New-Checksums.ps1"
    exit 0
}
catch {
    Write-Error $_
    exit 1
}
