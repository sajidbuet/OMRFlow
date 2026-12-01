<#
.SYNOPSIS
    Authenticode-sign OMRFlow's executables and installer with Jsign, when a
    signing key is configured; otherwise say plainly that the build is
    unsigned.

.DESCRIPTION
    One implementation used everywhere a file is signed: the release workflow
    calls it for dist\OMRFlow\OMRFlow.exe, and Inno Setup calls it (through
    Build-Installer.ps1's SignTool definition) for the setup program and the
    uninstaller it embeds.

    Configuration is by environment variable, so secrets never appear on a
    command line or in a log:

      OMRFLOW_SIGN_KEYSTORE   Required to sign. A .pfx path for PKCS12, or the
                              keystore argument of another Jsign storetype
                              (e.g. the endpoint for TRUSTEDSIGNING).
      OMRFLOW_SIGN_PASSWORD   Keystore password / credentials. Passed to Jsign
                              as `env:OMRFLOW_SIGN_PASSWORD`, never expanded.
      OMRFLOW_SIGN_STORETYPE  Jsign storetype. Default PKCS12.
      OMRFLOW_SIGN_ALIAS      Key alias (optional for a single-key .pfx;
                              account/profile for TRUSTEDSIGNING).
      OMRFLOW_SIGN_TSA_URL    RFC 3161 timestamp server. Default
                              http://timestamp.digicert.com. A timestamp keeps
                              the signature valid after the certificate
                              expires.

    With OMRFLOW_SIGN_KEYSTORE unset the files are left untouched and the
    script exits 0 with a warning - unless -Require is given, in which case it
    fails. An Alpha may ship unsigned (documented); a build that was meant to
    be signed must not silently ship unsigned.

    IMPORTANT: a signature only earns trust from Windows SmartScreen and
    antivirus reputation systems when the certificate chains to a public
    code-signing CA. A self-signed certificate (New-TestSigningCertificate.ps1)
    exercises this pipeline and nothing more.

.PARAMETER Path
    One or more files to sign in place.

.PARAMETER Require
    Fail when no signing key is configured.

.EXAMPLE
    .\scripts\release\Invoke-CodeSigning.ps1 -Path dist\OMRFlow\OMRFlow.exe
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)] [string[]] $Path,
    [switch] $Require
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

try {
    foreach ($file in $Path) {
        if (-not (Test-Path -LiteralPath $file)) { throw "No such file to sign: $file" }
    }

    if (-not $env:OMRFLOW_SIGN_KEYSTORE) {
        $message = 'No signing key configured (OMRFLOW_SIGN_KEYSTORE unset): ' +
            "left UNSIGNED: $($Path -join ', ')"
        if ($Require) { throw $message }
        Write-Warning $message
        exit 0
    }

    $storetype = if ($env:OMRFLOW_SIGN_STORETYPE) { $env:OMRFLOW_SIGN_STORETYPE } else { 'PKCS12' }
    $tsa = if ($env:OMRFLOW_SIGN_TSA_URL) { $env:OMRFLOW_SIGN_TSA_URL } else { 'http://timestamp.digicert.com' }
    $jar = (& (Join-Path $PSScriptRoot 'Install-Jsign.ps1') | Select-Object -Last 1)

    foreach ($file in $Path) {
        $arguments = @(
            '-jar', $jar,
            '--storetype', $storetype,
            '--keystore', $env:OMRFLOW_SIGN_KEYSTORE,
            '--alg', 'SHA-256',
            '--tsaurl', $tsa,
            '--tsmode', 'RFC3161',
            '--tsretries', '5',
            '--tsretrywait', '10',
            '--name', 'OMRFlow',
            '--url', 'https://github.com/sajidbuet/OMRFlow',
            '--replace'
        )
        if ($env:OMRFLOW_SIGN_PASSWORD) { $arguments += @('--storepass', 'env:OMRFLOW_SIGN_PASSWORD') }
        if ($env:OMRFLOW_SIGN_ALIAS) { $arguments += @('--alias', $env:OMRFLOW_SIGN_ALIAS) }
        $arguments += (Resolve-Path -LiteralPath $file).Path

        Write-Host "Signing $file ($storetype, timestamp $tsa)" -ForegroundColor Cyan
        & java @arguments
        if ($LASTEXITCODE -ne 0) { throw "Jsign failed on $file ($LASTEXITCODE)." }

        if ($IsWindows) {
            $signature = Get-AuthenticodeSignature -LiteralPath $file
            if ($signature.Status -eq 'NotSigned') { throw "Jsign reported success but $file is not signed." }
            # 'Valid' needs a chain to a trusted root; a self-signed test
            # certificate reports UnknownError here, which is expected.
            Write-Host "  signature : $($signature.Status) - $($signature.SignerCertificate.Subject)"
            if ($signature.TimeStamperCertificate) {
                Write-Host "  timestamp : $($signature.TimeStamperCertificate.Subject)"
            }
        }
    }
    exit 0
}
catch {
    Write-Error $_
    exit 1
}
