<#
.SYNOPSIS
    Reinstall PyInstaller from its source distribution with a locally compiled
    bootloader, and prove the bootloader is not the prebuilt one.

.DESCRIPTION
    OMRFlow.exe is PyInstaller's bootloader (runw.exe) with the application
    attached. The prebuilt bootloader shipped in PyInstaller's wheels is
    byte-identical in every PyInstaller application on Earth - including
    malware packed with PyInstaller - so antivirus engines that signature it
    flag every program built from it. Compiling the bootloader ourselves gives
    OMRFlow an executable stub that no other program shares.

    Follows PyInstaller's documented procedure (doc/bootloader-building.rst):
    PYINSTALLER_COMPILE_BOOTLOADER set, --no-binary=PyInstaller, no cache.
    The version already installed (resolved from the `packaging` extra) is
    kept, so this changes how PyInstaller was built, not which PyInstaller.

    Then refuses to continue unless the installed runw.exe differs from the
    one in the official wheel of the same version - pip silently falling back
    to a wheel would otherwise pass unnoticed.

    Requires a C compiler: on Windows, Visual Studio / Build Tools with the
    "Desktop development with C++" workload (present on GitHub's
    windows-latest runners).

.PARAMETER Python
    Interpreter whose environment to change. Defaults to .venv, then python.
#>
[CmdletBinding()]
param(
    [string] $Python
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$repositoryRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
if (-not $Python) {
    $Python = Join-Path $repositoryRoot '.venv\Scripts\python.exe'
    if (-not (Test-Path $Python)) { $Python = 'python' }
}

$bootloaderRelative = 'bootloader/Windows-64bit-intel/runw.exe'
$work = Join-Path ([IO.Path]::GetTempPath()) "omrflow-bootloader-$([guid]::NewGuid().ToString('N'))"
New-Item -ItemType Directory -Force $work | Out-Null

try {
    $version = (& $Python -c "import importlib.metadata as m; print(m.version('pyinstaller'))").Trim()
    if ($LASTEXITCODE -ne 0 -or -not $version) {
        throw 'PyInstaller is not installed in this environment. Install the packaging extra first.'
    }
    Write-Host "Rebuilding PyInstaller $version with a locally compiled bootloader" -ForegroundColor Cyan

    # The official wheel, only to compare against.
    & $Python -m pip download "pyinstaller==$version" --only-binary=:all: --no-deps --no-cache-dir -d $work -q
    if ($LASTEXITCODE -ne 0) { throw "Could not download the PyInstaller $version wheel for comparison." }
    $wheel = Get-ChildItem $work -Filter 'pyinstaller-*.whl' | Select-Object -First 1
    if (-not $wheel) { throw 'pip downloaded no PyInstaller wheel.' }
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $zip = [IO.Compression.ZipFile]::OpenRead($wheel.FullName)
    try {
        $entry = $zip.Entries | Where-Object FullName -eq "PyInstaller/$bootloaderRelative"
        if (-not $entry) { throw "The wheel has no PyInstaller/$bootloaderRelative." }
        $prebuilt = Join-Path $work 'prebuilt-runw.exe'
        [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $prebuilt, $true)
    }
    finally { $zip.Dispose() }
    $prebuiltHash = (Get-FileHash -LiteralPath $prebuilt -Algorithm SHA256).Hash

    $env:PYINSTALLER_COMPILE_BOOTLOADER = '1'
    try {
        & $Python -m pip install --verbose --force-reinstall --no-deps --no-cache-dir `
            --no-binary=PyInstaller "pyinstaller==$version"
        if ($LASTEXITCODE -ne 0) { throw "Building PyInstaller $version from source failed ($LASTEXITCODE)." }
    }
    finally { Remove-Item Env:\PYINSTALLER_COMPILE_BOOTLOADER -ErrorAction SilentlyContinue }

    $package = (& $Python -c "import os, PyInstaller; print(os.path.dirname(PyInstaller.__file__))").Trim()
    $built = Join-Path $package $bootloaderRelative
    if (-not (Test-Path -LiteralPath $built)) { throw "No bootloader at $built after the source build." }
    $builtHash = (Get-FileHash -LiteralPath $built -Algorithm SHA256).Hash

    Write-Host "  prebuilt runw.exe (wheel) : $prebuiltHash"
    Write-Host "  installed runw.exe        : $builtHash"
    if ($builtHash -eq $prebuiltHash) {
        throw 'The installed bootloader is the prebuilt one: the source build did not compile it.'
    }
    Write-Host 'Bootloader compiled from source and differs from the prebuilt wheel.' -ForegroundColor Green
    exit 0
}
catch {
    Write-Error $_
    exit 1
}
finally {
    Remove-Item -Recurse -Force $work -ErrorAction SilentlyContinue
}
