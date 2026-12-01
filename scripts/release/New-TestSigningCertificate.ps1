<#
.SYNOPSIS
    Create a throwaway self-signed code-signing certificate, to exercise the
    signing pipeline without a real certificate.

.DESCRIPTION
    Writes a .pfx and sets OMRFLOW_SIGN_KEYSTORE / OMRFLOW_SIGN_PASSWORD for
    the current process (and for later GitHub Actions steps when GITHUB_ENV
    exists), so Invoke-CodeSigning.ps1 and Build-Installer.ps1 sign with it.

    TEST ONLY. A self-signed signature is not trusted by Windows, SmartScreen
    or antivirus reputation systems and must never be published as if it were
    a real signature. The release workflow uses this only on manual
    (workflow_dispatch) dry runs, which never publish.

    The certificate is created in the current user's store only long enough
    to export it, then removed.

.PARAMETER OutputDirectory
    Where to write the .pfx. Defaults to a fresh temporary directory.
#>
[CmdletBinding()]
param(
    [string] $OutputDirectory = (Join-Path ([IO.Path]::GetTempPath()) "omrflow-testsign-$([guid]::NewGuid().ToString('N'))")
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

New-Item -ItemType Directory -Force $OutputDirectory | Out-Null
$pfx = Join-Path $OutputDirectory 'omrflow-test-signing.pfx'
$password = [guid]::NewGuid().ToString('N')

$certificate = New-SelfSignedCertificate -Type CodeSigningCert `
    -Subject 'CN=OMRFlow TEST SIGNING - NOT TRUSTED' `
    -CertStoreLocation Cert:\CurrentUser\My -KeyExportPolicy Exportable `
    -KeyAlgorithm RSA -KeyLength 3072 -HashAlgorithm SHA256 -NotAfter (Get-Date).AddDays(7)
try {
    $secure = ConvertTo-SecureString $password -AsPlainText -Force
    Export-PfxCertificate -Cert $certificate -FilePath $pfx -Password $secure | Out-Null
}
finally {
    Remove-Item -LiteralPath "Cert:\CurrentUser\My\$($certificate.Thumbprint)" -Force
}

$env:OMRFLOW_SIGN_KEYSTORE = $pfx
$env:OMRFLOW_SIGN_PASSWORD = $password
$env:OMRFLOW_SIGN_STORETYPE = 'PKCS12'
if ($env:GITHUB_ENV) {
    Write-Output "::add-mask::$password"
    Add-Content -LiteralPath $env:GITHUB_ENV -Value "OMRFLOW_SIGN_KEYSTORE=$pfx"
    Add-Content -LiteralPath $env:GITHUB_ENV -Value "OMRFLOW_SIGN_PASSWORD=$password"
    Add-Content -LiteralPath $env:GITHUB_ENV -Value 'OMRFLOW_SIGN_STORETYPE=PKCS12'
}
Write-Warning "TEST signing certificate (self-signed, untrusted) at $pfx - never publish a build signed with it."
