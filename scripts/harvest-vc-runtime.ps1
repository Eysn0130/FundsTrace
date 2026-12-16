#Requires -Version 7.0
<#
Collect the Visual C++ runtime DLLs that the pinned llama.cpp server imports, for app-local deployment beside it.

Source: the Visual Studio 2026 (version 18) installation's VC\Redist folder, Microsoft's documented app-local
source. The file names, signer and minimum version come from desktop/llama-runtime.json (crt). Every condition fails
closed: one redist version, exactly one Microsoft.VC*.CRT folder for x64, the named files only, one shared file
version not below the pin's minimum, x64 images, valid Authenticode chained to the Microsoft root and signed by
Microsoft Corporation. Writes the files and crt-receipt.json (name, bytes, sha256, version) to -Out.
#>
param([Parameter(Mandatory = $true)][string]$Out)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$Root = Split-Path -Parent $PSScriptRoot
$Pin = (Get-Content -Raw -LiteralPath (Join-Path $Root 'desktop/llama-runtime.json') | ConvertFrom-Json).crt
$Minimum = [version]$Pin.minVersion

$VsWhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
$Installs = @(& $VsWhere -products * -version '[18.0,19.0)' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath)
if ($LASTEXITCODE -ne 0 -or $Installs.Count -lt 1) { throw 'No Visual Studio 2026 installation with the x64 C++ tools.' }
if ($Installs.Count -ne 1) { throw "More than one Visual Studio 2026 installation; harvest from a machine with exactly one: $($Installs -join '; ')" }
$Vs = $Installs[0]
$RedistVersion = (Get-Content -Raw -LiteralPath (Join-Path $Vs 'VC\Auxiliary\Build\Microsoft.VCRedistVersion.default.txt')).Trim()
if ($RedistVersion -notmatch '^\d+\.\d+\.\d+$') { throw 'Unexpected redist version file.' }
$X64 = Join-Path $Vs "VC\Redist\MSVC\$RedistVersion\x64"
$Crt = @(Get-ChildItem -LiteralPath $X64 -Directory | Where-Object Name -match '^Microsoft\.VC\d+\.CRT$')
if ($Crt.Count -ne 1) { throw "Expected exactly one Microsoft.VC*.CRT folder under $X64." }
$Source = $Crt[0].FullName
if ($Source -match '(?i)debug_nonredist|onecore') { throw 'Only the release, desktop redist folder may be used.' }

if (Test-Path -LiteralPath $Out) { Remove-Item -LiteralPath $Out -Recurse -Force }
New-Item -ItemType Directory -Path $Out | Out-Null
$Files = [ordered]@{}
$Versions = @()
foreach ($Name in $Pin.files) {
    $File = Get-Item -LiteralPath (Join-Path $Source $Name)
    $Info = $File.VersionInfo
    $Version = [version]::new($Info.FileMajorPart, $Info.FileMinorPart, $Info.FileBuildPart, $Info.FilePrivatePart)
    if ($Version -lt $Minimum) { throw "$Name $Version is older than the toolset llama.cpp was built with ($Minimum)." }
    if ($Info.OriginalFilename -ine $Name) { throw "$Name names another original file." }
    $Bytes = [System.IO.File]::ReadAllBytes($File.FullName)
    $Pe = [BitConverter]::ToInt32($Bytes, 0x3C)
    if ([BitConverter]::ToUInt16($Bytes, $Pe + 4) -ne 0x8664) { throw "$Name is not an x64 image." }
    $Signature = Get-AuthenticodeSignature -LiteralPath $File.FullName
    if ($Signature.Status -ne 'Valid') { throw "$Name has no valid signature." }
    # The Authenticode check above already covers time (countersigned) and trust; the chain is only for the root's
    # identity, so an expired signer certificate or an offline revocation server does not reject a genuine runtime.
    $Chain = [System.Security.Cryptography.X509Certificates.X509Chain]::new()
    $Chain.ChainPolicy.RevocationMode = 'NoCheck'
    $Chain.ChainPolicy.VerificationFlags = 'IgnoreNotTimeValid'
    if (-not $Chain.Build($Signature.SignerCertificate)) { throw "$Name's signing chain does not build." }
    $RootSubject = $Chain.ChainElements[$Chain.ChainElements.Count - 1].Certificate.Subject
    if ($RootSubject -notmatch '^CN=Microsoft Root Certificate Authority( \d+)?, O=Microsoft Corporation') { throw "$Name is not chained to the Microsoft root." }
    if ($Signature.SignerCertificate.Subject -notmatch '(^|, )O=Microsoft Corporation(,|$)') { throw "$Name is not signed by Microsoft Corporation." }
    Copy-Item -LiteralPath $File.FullName -Destination (Join-Path $Out $Name)
    $Versions += $Version.ToString()
    $Files[$Name] = [ordered]@{ bytes = $Bytes.Length; sha256 = (Get-FileHash -LiteralPath $File.FullName -Algorithm SHA256).Hash.ToLowerInvariant(); version = $Version.ToString() }
}
if (@($Versions | Sort-Object -Unique).Count -ne 1) { throw 'The runtime files come from different versions.' }
$Receipt = [ordered]@{
    version = 1; redist = $RedistVersion; folder = $Crt[0].Name; visualStudio = (& $VsWhere -path $Vs -property catalog_productDisplayVersion)
    minVersion = $Pin.minVersion; files = $Files
}
$Receipt | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $Out 'crt-receipt.json') -Encoding utf8NoBOM
Write-Output "Collected the Visual C++ runtime $RedistVersion ($($Crt[0].Name)) from Visual Studio $($Receipt.visualStudio)."
