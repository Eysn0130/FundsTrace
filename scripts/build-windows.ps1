#Requires -Version 7.0
param([switch]$Installer, [switch]$VerifyInstallerLifecycle, [switch]$VerifyInAppUpdate,
    [string]$PriorVersion = '',
    # The Visual C++ runtime collected by scripts/harvest-vc-runtime.ps1 (on a Visual Studio 2026 machine).
    [string]$VcRuntime = '',
    # The knowledge engine built by .github/workflows/knowledge-engine.yml (its artifact folder) and that build's
    # SHA-256 of fundstrace-kb.exe. The folder is checked file by file against its receipt before it is staged.
    [string]$KnowledgeEngine = '', [string]$KnowledgeEngineSha256 = '')
if ($VerifyInstallerLifecycle -and -not $Installer) { throw "Installer lifecycle verification requires -Installer." }
if ($VerifyInAppUpdate -and -not $VerifyInstallerLifecycle) { throw 'In-app update verification requires installer lifecycle verification.' }
$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest
if (-not [System.Runtime.InteropServices.RuntimeInformation]::IsOSPlatform([System.Runtime.InteropServices.OSPlatform]::Windows)) { throw "Run this pipeline natively on Windows x64." }
if ([System.Runtime.InteropServices.RuntimeInformation]::OSArchitecture.ToString() -ne "X64") { throw "This candidate targets Windows x64." }
$ProjectRoot = Split-Path -Parent $PSScriptRoot
. (Join-Path $PSScriptRoot 'windows-update-certificate.ps1')
$SharedUpdateCertificate = $null
function Invoke-Checked([scriptblock]$Command) { & $Command; if ($LASTEXITCODE -ne 0) { throw "Build command failed (exit $LASTEXITCODE)." } }
function Get-Sha256([string]$File) { (Get-FileHash -LiteralPath $File -Algorithm SHA256).Hash.ToLowerInvariant() }
Push-Location $ProjectRoot
try {
    $NodeInfo = (& node -p "JSON.stringify({version:process.versions.node,arch:process.arch})") | ConvertFrom-Json
    if ($LASTEXITCODE -ne 0 -or $NodeInfo.version -ne "22.22.1" -or $NodeInfo.arch -ne "x64") { throw "Use Node 22.22.1 running as an x64 process." }
    $UvVersion = (& uv --version).Trim()
    if ($LASTEXITCODE -ne 0) { throw "A working uv installation is required." }
    Invoke-Checked { uv venv --python 3.11 build/desktop/venv }
    $PythonExe = Join-Path $ProjectRoot "build/desktop/venv/Scripts/python.exe"
    $PythonInfo = (& $PythonExe -c "import json, platform, struct, sys; print(json.dumps({'version': platform.python_version(), 'major': sys.version_info.major, 'minor': sys.version_info.minor, 'bits': struct.calcsize('P') * 8, 'machine': platform.machine().lower()}))") | ConvertFrom-Json
    if ($LASTEXITCODE -ne 0 -or $PythonInfo.major -ne 3 -or $PythonInfo.minor -ne 11 -or $PythonInfo.bits -ne 64 -or $PythonInfo.machine -notin @("amd64", "x86_64")) { throw "Use Python 3.11 running as an x64 process." }
    Invoke-Checked { uv pip sync --python $PythonExe --require-hashes requirements-desktop.lock }
    $Baseline = (& $PythonExe scripts/upgrade_baseline.py --baseline desktop/upgrade-baseline.json --package desktop/package.json) | ConvertFrom-Json
    if ($LASTEXITCODE -ne 0) { throw 'The upgrade baseline differs from the current package.' }
    if ($PriorVersion -and $PriorVersion -cne $Baseline.prior.version) { throw 'Requested prior version differs from the current upgrade baseline.' }
    $PriorVersion = $Baseline.prior.version
    Push-Location frontend
    try { Invoke-Checked { npm.cmd ci }; Invoke-Checked { npm.cmd run build } } finally { Pop-Location }
    # The knowledge page (desk, offline reader, link helper) is built into static/knowledge, beside the vendored
    # marked.umd.js; the backend build packs that folder by its resource list.
    Invoke-Checked { npm.cmd --prefix frontend/knowledge ci }
    Invoke-Checked { node frontend/knowledge/build.mjs static/knowledge }
    if (-not $KnowledgeEngine -or $KnowledgeEngineSha256 -notmatch '^[0-9a-f]{64}$') { throw 'Give the knowledge engine folder and its SHA-256 (-KnowledgeEngine, -KnowledgeEngineSha256).' }
    Invoke-Checked { node desktop/knowledge-engine.cjs stage $KnowledgeEngine $KnowledgeEngineSha256 (Join-Path $ProjectRoot 'build/desktop/knowledge-engine') }
    Invoke-Checked { & $PythonExe scripts/build_desktop_backend.py }
    # The program that keeps the Agent out of the app's data. Built inside its folder, whose toolchain and flags apply.
    Push-Location desktop/agent-guard
    try { Invoke-Checked { cargo build --release --locked --target-dir (Join-Path $ProjectRoot 'build/agent-guard') } }
    finally { Pop-Location }
    Copy-Item -LiteralPath (Join-Path $ProjectRoot 'build/agent-guard/release/agent-guard.exe') -Destination (Join-Path $ProjectRoot 'build/desktop/agent-guard.exe') -Force
    # The Agent panel's Harness: official Node 24.22.3 (checked against the release's SHA-256) and the reviewed
    # npm stage built from desktop/harness/runtime's lock for win32-x64. electron-builder packs both beside app.asar.
    $HarnessRoot = Join-Path $ProjectRoot "build/desktop/harness"
    if (Test-Path -LiteralPath $HarnessRoot) { Remove-Item -LiteralPath $HarnessRoot -Recurse -Force }
    New-Item -ItemType Directory -Path $HarnessRoot | Out-Null
    $NodeZip = Join-Path $HarnessRoot "node-v24.22.3-win-x64.zip"
    Invoke-WebRequest -Uri "https://nodejs.org/dist/v24.22.3/node-v24.22.3-win-x64.zip" -OutFile $NodeZip -UseBasicParsing
    if ((Get-Sha256 $NodeZip) -ne "e612af99f626ab415ea225af6bce5c971feb448cb5cae250bb1c3fa50c5f7d9f") { throw "Unexpected Node 24.22.3 archive." }
    Expand-Archive -LiteralPath $NodeZip -DestinationPath (Join-Path $HarnessRoot "node-src")
    $NodeSrc = Join-Path $HarnessRoot "node-src/node-v24.22.3-win-x64"
    New-Item -ItemType Directory -Path (Join-Path $HarnessRoot "node/bin") | Out-Null
    Copy-Item -LiteralPath (Join-Path $NodeSrc "node.exe") -Destination (Join-Path $HarnessRoot "node/bin/node.exe")
    Copy-Item -LiteralPath (Join-Path $NodeSrc "LICENSE") -Destination (Join-Path $HarnessRoot "node/LICENSE")
    # stage.py runs npm ci with the npm bundled beside node.exe in the official distribution, so it is given the
    # extracted distribution; only node.exe and its LICENSE are packed.
    $HarnessNode = (Resolve-Path (Join-Path $NodeSrc "node.exe")).Path
    $StageOut = (& $PythonExe desktop/harness/runtime/stage.py --node $HarnessNode --target win32-x64)
    if ($LASTEXITCODE -ne 0) { throw "The Harness stage did not build." }
    # The stage is built in a temporary folder (often another volume): copy it, then remove it.
    $StageDir = ($StageOut | Select-Object -Last 1).Trim()
    Copy-Item -LiteralPath $StageDir -Destination (Join-Path $HarnessRoot "stage") -Recurse
    Remove-Item -LiteralPath $StageDir -Recurse -Force
    Remove-Item -LiteralPath (Join-Path $HarnessRoot "node-src"), $NodeZip -Recurse -Force
    # The background review reads only its subset of the same stage, with its profile and support files, and runs
    # the same Node under a file name of its own (excluded from Windows Error Reporting). electron-builder's
    # It ships as an archive (below).
    $ReviewRoot = Join-Path $ProjectRoot "build/desktop/review-runtime"
    if (Test-Path -LiteralPath $ReviewRoot) { Remove-Item -LiteralPath $ReviewRoot -Recurse -Force }
    New-Item -ItemType Directory -Path $ReviewRoot | Out-Null
    Invoke-Checked { & $PythonExe -m app.services.official_review_runtime (Join-Path $HarnessRoot "stage") (Join-Path $ReviewRoot "files") win32-x64 }
    Copy-Item -LiteralPath (Join-Path $ProjectRoot "desktop/review-runtime/profile") -Destination (Join-Path $ReviewRoot "profile") -Recurse
    foreach ($Support in @("relay.mjs", "realpath.mjs")) { Copy-Item -LiteralPath (Join-Path $ProjectRoot "desktop/review-runtime/$Support") -Destination $ReviewRoot }
    Copy-Item -LiteralPath (Join-Path $HarnessRoot "node/bin/node.exe") -Destination (Join-Path $ReviewRoot "fundstrace-review-node.exe")
    # Both trees ship as archives (NSIS writes ~42k files in about 4 minutes; the app unpacks an archive in under
    # one): the Agent panel's in Main (desktop/runtime-unpack.cjs), the review's in the backend. Packed here with
    # their receipt and unpacked once with the system tar.exe the app uses, compared file by file with the trees.
    $ArchiveRoot = Join-Path $ProjectRoot "build/desktop/runtime-archives"
    if (Test-Path -LiteralPath $ArchiveRoot) { Remove-Item -LiteralPath $ArchiveRoot -Recurse -Force }
    Invoke-Checked { & $PythonExe scripts/runtime_archive.py $ArchiveRoot --harness (Join-Path $HarnessRoot "stage") --review $ReviewRoot --target win32-x64 --tar (Join-Path $env:SystemRoot "System32/tar.exe") }
    # The local review models' llama.cpp server: the pinned upstream files (desktop/llama-runtime.json) and the
    # Visual C++ runtime they import, app-local beside them. electron-builder packs build/desktop/llama; afterPack and
    # the installed-app check verify it against the pin and build/desktop/llama-receipt.json.
    if (-not $VcRuntime) { $VcRuntime = Join-Path $ProjectRoot 'build/desktop/vc-runtime' }
    if (-not (Test-Path -LiteralPath (Join-Path $VcRuntime 'crt-receipt.json') -PathType Leaf)) { throw 'Collect the Visual C++ runtime first (scripts/harvest-vc-runtime.ps1).' }
    Invoke-Checked { & $PythonExe scripts/llama_runtime.py stage build/desktop/llama --crt $VcRuntime --receipt build/desktop/llama-receipt.json }
    # afterPack compiles the Agent menu from the verified Harness tree, including for the private update fixture.
    Invoke-Checked { npm.cmd --prefix scripts/agent_preview/native-ui ci --ignore-scripts }
    Push-Location desktop
    try {
        Invoke-Checked { npm.cmd ci }
        Invoke-Checked { npm.cmd test }
        if ($Installer) { Invoke-Checked { npm.cmd run pack:win } }
        else { Invoke-Checked { npm.cmd run pack -- --win --x64 } }
    } finally { Pop-Location }

    # Evidence contains only versions, relative candidate filenames and content hashes.
    $EvidenceRoot = Join-Path $ProjectRoot "build/desktop"
    $NativeManifest = Join-Path $EvidenceRoot "backend/funds-trace-backend/build-manifest.json"
    $SmokeReport = Join-Path $EvidenceRoot "native-backend-smoke.json"
    $CandidateDir = Join-Path $EvidenceRoot "electron/win-unpacked"
    if (-not (Test-Path -LiteralPath (Join-Path $CandidateDir "FundsTrace.exe") -PathType Leaf)) { throw "The Windows directory candidate is missing." }
    $HostResourceReport = Join-Path $EvidenceRoot 'packaged-host-resources.json'
    Invoke-Checked { node desktop/tests/package-resources.cjs $CandidateDir $HostResourceReport }
    $LocaleNames = @(Get-ChildItem -LiteralPath (Join-Path $CandidateDir 'locales') -Filter '*.pak' -File | Sort-Object Name | ForEach-Object { $_.Name })
    if (($LocaleNames -join ',') -cne 'en-US.pak,zh-CN.pak,zh-TW.pak') { throw 'The packaged language fallback set differs from the candidate policy.' }
    $Version = (Get-Content -Raw -LiteralPath (Join-Path $ProjectRoot "desktop/package.json") | ConvertFrom-Json).version
    $ExpectedVersion = [version](($Version -split '[-+]', 2)[0])
    $ExecutableInfo = [System.Diagnostics.FileVersionInfo]::GetVersionInfo((Join-Path $CandidateDir "FundsTrace.exe"))
    if ($ExecutableInfo.FileMajorPart -ne $ExpectedVersion.Major -or $ExecutableInfo.FileMinorPart -ne $ExpectedVersion.Minor -or
        $ExecutableInfo.FileBuildPart -ne $ExpectedVersion.Build -or $ExecutableInfo.ProductMajorPart -ne $ExpectedVersion.Major -or
        $ExecutableInfo.ProductMinorPart -ne $ExpectedVersion.Minor -or $ExecutableInfo.ProductBuildPart -ne $ExpectedVersion.Build) {
        throw "Packaged executable version metadata differs from the candidate version."
    }
    $ExecutableVersion = [ordered]@{ fileVersion = $ExecutableInfo.FileVersion; productVersion = $ExecutableInfo.ProductVersion }
    $ExpectedIcon = Join-Path $ProjectRoot 'desktop/assets/icon.ico'
    $IconHelper = Join-Path $ProjectRoot 'desktop/tests/windows-icon-resources.cjs'
    $ApplicationIcon = (& node $IconHelper (Join-Path $CandidateDir 'FundsTrace.exe') $ExpectedIcon) | ConvertFrom-Json
    if ($LASTEXITCODE -ne 0 -or $ApplicationIcon.status -cne 'passed') { throw 'Application PE icon differs from the approved icon.' }
    $IconReportPath = Join-Path $EvidenceRoot 'native-icon-resources.json'
    $IconReport = [ordered]@{ schemaVersion = 1; status = 'passed'; application = $ApplicationIcon;
        limits = @{ taskbarAppearance = $false; windows10And11Interactive = $false } }
    $PackagedBackend = Join-Path $CandidateDir "resources/backend"
    if ((Get-Sha256 (Join-Path $PackagedBackend "build-manifest.json")) -ne (Get-Sha256 $NativeManifest)) { throw "The packaged backend manifest differs from the native build." }
    # Interrupted imports are redone as frozen only under the same program identity (F45).
    Invoke-Checked { node desktop/tests/backend-identity.cjs $PackagedBackend }
    $Resources = (Get-Content -Raw -LiteralPath $NativeManifest | ConvertFrom-Json).resources
    foreach ($Resource in $Resources.PSObject.Properties) {
        if ((Get-Sha256 (Join-Path $PackagedBackend "_internal/$($Resource.Name)")) -ne $Resource.Value -or (Get-Sha256 (Join-Path $ProjectRoot $Resource.Name)) -ne $Resource.Value) { throw "Packaged frontend resource drift." }
    }
    # Test what is actually inside the directory candidate, not the pre-packaging copy.
    Invoke-Checked { node desktop/tests/backend-smoke.cjs $PackagedBackend --report $SmokeReport }
    $CandidateFiles = @(Get-ChildItem -LiteralPath $CandidateDir -File -Recurse)
    if ($Installer) {
        $InstallerPath = Join-Path $EvidenceRoot "electron/FundsTrace-$Version-windows-x64-unsigned.exe"
        if (-not (Test-Path -LiteralPath $InstallerPath -PathType Leaf)) { throw "The unsigned installer candidate is missing." }
        $CandidateFiles += Get-Item -LiteralPath $InstallerPath
        $InstallerIcon = (& node $IconHelper $InstallerPath $ExpectedIcon) | ConvertFrom-Json
        if ($LASTEXITCODE -ne 0 -or $InstallerIcon.status -cne 'passed') { throw 'Installer PE icon differs from the approved icon.' }
        $IconReport.installer = $InstallerIcon
    }
    $IconReport | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $IconReportPath -Encoding utf8
    $InstallerReport = Join-Path $EvidenceRoot "native-installer-smoke.json"
    $InstalledAppReport = Join-Path $EvidenceRoot "native-installed-app-smoke.json"
    $ImportRecoveryReport = Join-Path $EvidenceRoot 'native-import-recovery-smoke.json'
    $CompatibilityDirectory = Join-Path $EvidenceRoot 'standard-user'
    $FreshCompatibilityDirectory = Join-Path $EvidenceRoot 'fresh-standard-user'
    $UpdateCompatibilityDirectory = Join-Path $EvidenceRoot 'update-user'
    $UpdateArguments = @{}
    if ($VerifyInAppUpdate) {
        $NextParts = $Version.Split('.')
        $NextVersion = "$($NextParts[0]).$($NextParts[1]).$([int]$NextParts[2] + 1)"
        $NextRoot = Join-Path $EvidenceRoot 'private-update-fixture'
        Push-Location desktop
        try {
            Invoke-Checked { & node_modules/.bin/electron-builder.cmd --win nsis --x64 --config electron-builder.cjs --publish never `
                "--config.extraMetadata.version=$NextVersion" "--config.directories.output=$NextRoot" }
        } finally { Pop-Location }
        $SharedUpdateCertificate = New-FundsTraceUpdateCertificate (Join-Path $NextRoot 'crypto')
        $CertificateFixture = Join-Path $SharedUpdateCertificate.Directory 'fixture.json'
        @{ pfx=$SharedUpdateCertificate.Pfx; passphrase=$SharedUpdateCertificate.Passphrase } |
            ConvertTo-Json | Set-Content -LiteralPath $CertificateFixture -Encoding utf8
        $UpdateArguments = @{
            NextInstaller = (Join-Path $NextRoot "FundsTrace-$NextVersion-windows-x64-unsigned.exe")
            NextUnpacked = (Join-Path $NextRoot 'win-unpacked')
            TrustedCertificateFixture = $CertificateFixture
        }
    }
    if ($VerifyInstallerLifecycle) {
        Invoke-Checked { & "$PSScriptRoot/test-windows-installer.ps1" -InstallerPath $InstallerPath -ReportPath $InstallerReport -PriorVersion $PriorVersion }
        Invoke-Checked { & "$PSScriptRoot/test-windows-standard-user.ps1" -InstallerPath $InstallerPath -ReportDirectory $CompatibilityDirectory -PriorVersion $PriorVersion }
        Invoke-Checked { & "$PSScriptRoot/test-windows-standard-user.ps1" -InstallerPath $InstallerPath -ReportDirectory $FreshCompatibilityDirectory -FreshInstallOnly }
        # An account of its own, so that the two ordinary accounts keep their overwrite upgrade and maximized restart.
        if ($VerifyInAppUpdate) {
            Invoke-Checked { & "$PSScriptRoot/test-windows-standard-user.ps1" -InstallerPath $InstallerPath -ReportDirectory $UpdateCompatibilityDirectory -PriorVersion $PriorVersion -PrivateInAppUpdate @UpdateArguments }
        }
    }
    $Files = @($CandidateFiles | Sort-Object FullName | ForEach-Object {
        [ordered]@{ path = [System.IO.Path]::GetRelativePath($ProjectRoot, $_.FullName).Replace('\', '/'); bytes = $_.Length; sha256 = Get-Sha256 $_.FullName }
    })
    $InstalledFiles = @($Files | Where-Object { $_.path.StartsWith('build/desktop/electron/win-unpacked/') })
    $Sizes = [ordered]@{
        installedBytes = ($InstalledFiles | ForEach-Object { [long]$_.bytes } | Measure-Object -Sum).Sum
        backendBytes = ($InstalledFiles | Where-Object { $_.path.Contains('/resources/backend/') } | ForEach-Object { [long]$_.bytes } | Measure-Object -Sum).Sum
        localeBytes = ($InstalledFiles | Where-Object { $_.path.Contains('/locales/') } | ForEach-Object { [long]$_.bytes } | Measure-Object -Sum).Sum
        localeFiles = $LocaleNames
        installerBytes = $(if ($Installer) { (Get-Item -LiteralPath $InstallerPath).Length } else { $null })
        largestFiles = @($InstalledFiles | Sort-Object { $_.bytes } -Descending | Select-Object -First 10)
    }
    $Locks = [ordered]@{}
    foreach ($File in @("requirements-desktop.lock", "frontend/package-lock.json", "desktop/package-lock.json")) { $Locks[$File] = Get-Sha256 (Join-Path $ProjectRoot $File) }
    $Manifest = [ordered]@{
        schemaVersion = 1
        candidate = $(if ($Installer) { "unsigned-installer" } else { "unsigned-directory" })
        installerUpgradeFrom = $(if ($VerifyInstallerLifecycle) { $PriorVersion } else { $null })
        upgradeBaseline = $(if ($VerifyInstallerLifecycle) { $Baseline } else { $null })
        # The two ordinary accounts run no update; checks.inAppUpdate says whether the account of its own did.
        inAppUpdateFixture = $false
        platform = "win32"; arch = "x64"
        executableVersion = $ExecutableVersion
        toolchain = [ordered]@{ node = $NodeInfo.version; python = $PythonInfo.version; uv = $UvVersion; powershell = $PSVersionTable.PSVersion.ToString() }
        lockSha256 = $Locks
        nativeManifestSha256 = Get-Sha256 $NativeManifest
        hostResourcesReportSha256 = Get-Sha256 $HostResourceReport
        llamaRuntimeReceiptSha256 = Get-Sha256 (Join-Path $EvidenceRoot 'llama-receipt.json')
        iconResourcesReportSha256 = Get-Sha256 $IconReportPath
        smokeReportSha256 = Get-Sha256 $SmokeReport
        checks = [ordered]@{ desktopNodeTests = "passed"; nativeBackendSmoke = "passed"; nativeIconResources = 'passed'; installerLifecycle = $(if ($VerifyInstallerLifecycle) { "passed" } else { "not-run" }) }
        sizes = $Sizes
        limits = [ordered]@{ guiAcceptance = $false; installedAcceptance = $false; signed = $false; published = $false }
        installerReportSha256 = $(if ($VerifyInstallerLifecycle) { Get-Sha256 $InstallerReport } else { $null })
        installedAppReportSha256 = $(if ($VerifyInstallerLifecycle) { Get-Sha256 $InstalledAppReport } else { $null })
        importRecoveryReportSha256 = $(if ($VerifyInstallerLifecycle) { Get-Sha256 $ImportRecoveryReport } else { $null })
        standardUserCompatibilitySha256 = $(if ($VerifyInstallerLifecycle) { Get-Sha256 (Join-Path $CompatibilityDirectory 'compatibility.json') } else { $null })
        files = $Files
    }
    if ($VerifyInstallerLifecycle) {
        $Manifest.checks.freshInstallerLifecycle = 'passed'
        $Manifest.freshUserCompatibilitySha256 = Get-Sha256 (Join-Path $FreshCompatibilityDirectory 'compatibility.json')
        # 'not-run' keeps this build from being transferred to a release (candidate_recheck.verify_artifact).
        $Manifest.checks.inAppUpdate = $(if ($VerifyInAppUpdate) { 'passed' } else { 'not-run' })
        $Manifest.updateUserCompatibilitySha256 = $(if ($VerifyInAppUpdate) { Get-Sha256 (Join-Path $UpdateCompatibilityDirectory 'compatibility.json') } else { $null })
    }
    $ManifestPath = Join-Path $EvidenceRoot "windows-candidate.json"
    $Manifest | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $ManifestPath -Encoding utf8
    $Sums = @($Files | ForEach-Object { "$($_.sha256)  $($_.path)" })
    foreach ($File in @($NativeManifest, $HostResourceReport, $IconReportPath, $SmokeReport, (Join-Path $EvidenceRoot 'llama-receipt.json'), $ManifestPath)) {
        $Relative = [System.IO.Path]::GetRelativePath($ProjectRoot, $File).Replace('\', '/')
        $Sums += "$(Get-Sha256 $File)  $Relative"
    }
    if ($VerifyInstallerLifecycle) {
        $Sums += "$(Get-Sha256 $InstallerReport)  build/desktop/native-installer-smoke.json"
        $Sums += "$(Get-Sha256 $InstalledAppReport)  build/desktop/native-installed-app-smoke.json"
        $Sums += "$(Get-Sha256 (Join-Path $EvidenceRoot 'native-installed-app.png'))  build/desktop/native-installed-app.png"
        $Sums += "$(Get-Sha256 (Join-Path $EvidenceRoot 'native-installed-app.graph.png'))  build/desktop/native-installed-app.graph.png"
        $TaskbarScreenshot = Join-Path $EvidenceRoot 'native-installed-app.taskbar.png'
        if (Test-Path -LiteralPath $TaskbarScreenshot -PathType Leaf) {
            $Sums += "$(Get-Sha256 $TaskbarScreenshot)  build/desktop/native-installed-app.taskbar.png"
        }
        foreach ($File in @(Get-ChildItem -LiteralPath $EvidenceRoot -Filter 'native-installed-app.update-*.png' -File)) {
            $Sums += "$(Get-Sha256 $File.FullName)  build/desktop/$($File.Name)"
        }
        foreach ($File in @(Get-ChildItem -LiteralPath $EvidenceRoot -Filter 'native-installed-app.startup-*.png' -File)) {
            $Sums += "$(Get-Sha256 $File.FullName)  build/desktop/$($File.Name)"
        }
        $Sums += "$(Get-Sha256 $ImportRecoveryReport)  build/desktop/native-import-recovery-smoke.json"
        foreach ($File in @(Get-ChildItem -LiteralPath $CompatibilityDirectory -File)) {
            $Relative = [IO.Path]::GetRelativePath($ProjectRoot, $File.FullName).Replace('\', '/')
            $Sums += "$(Get-Sha256 $File.FullName)  $Relative"
        }
        foreach ($File in @(Get-ChildItem -LiteralPath $FreshCompatibilityDirectory -File)) {
            $Relative = [IO.Path]::GetRelativePath($ProjectRoot, $File.FullName).Replace('\', '/')
            $Sums += "$(Get-Sha256 $File.FullName)  $Relative"
        }
        if ($VerifyInAppUpdate) {
            foreach ($File in @(Get-ChildItem -LiteralPath $UpdateCompatibilityDirectory -File)) {
                $Relative = [IO.Path]::GetRelativePath($ProjectRoot, $File.FullName).Replace('\', '/')
                $Sums += "$(Get-Sha256 $File.FullName)  $Relative"
            }
        }
    }
    $Sums | Set-Content -LiteralPath (Join-Path $EvidenceRoot "windows-candidate.sha256") -Encoding utf8
    Write-Host "Unsigned local candidate and safe manifest/SHA-256 evidence created under build/desktop. Windows GUI acceptance and release publication remain separate."
} finally {
    try { if ($null -ne $SharedUpdateCertificate) { Remove-FundsTraceUpdateCertificate $SharedUpdateCertificate } }
    finally { Pop-Location }
}
