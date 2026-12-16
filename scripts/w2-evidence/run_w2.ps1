# W2 formal evidence, the administrator side. Windows PowerShell 5.1 or later.
#
# Two modes (advisor ruling R5, 2026-12-16); acceptance is the default and runner refuses off a GitHub runner:
#   -Mode runner      a disposable GitHub-hosted Windows machine. Everything that changes system
#                     settings happens here only: firewall on / off / managed policy, audit and
#                     pktmon capture, WER switched on for the fail-fast cells, Defender real-time
#                     on for one pass, the loopback exemption of item 6.
#   -Mode acceptance  the acceptance PC as it is. No system or security setting is touched: the
#                     firewall round runs in whatever state is in force and is recorded as such;
#                     no capture, no WER, Defender or exemption change.
#
# Run in the terminal user's interactive session. The tested processes run under a
# Safer normal-user token (Administrators deny-only, Medium integrity); this script
# itself only switches audit, pktmon and the firewall, grants the loopback exemption
# for item 6, and exports the logs. Synthetic inputs only.
#
#   powershell -ExecutionPolicy Bypass -File run_w2.ps1 -Repo C:\ft-w2\repo -Resources "<install>\resources" `
#       -Python C:\ft-w2\py\python.exe -Out C:\ft-w2\out [-Installer C:\ft-w2\FundsTrace-Setup.exe]
param(
    [Parameter(Mandatory = $true)][string]$Repo,
    [Parameter(Mandatory = $true)][string]$Resources,
    [Parameter(Mandatory = $true)][string]$Python,
    [Parameter(Mandatory = $true)][string]$Out,
    [string]$Installer = '',
    [ValidateSet('runner', 'acceptance')][string]$Mode = 'acceptance',
    [string]$Phases = 'facts,matrix,failure,images',
    [switch]$NoCapture,
    [switch]$KeepFirewallOn,
    [switch]$StageAsNormalUser,
    # Item 9 with fail-fast crashes: WER is switched on by policy for those crashes only and put back.
    [switch]$FailFast,
    # Real-time protection on for one prepare-and-review pass (the image switches it off by local policy).
    [switch]$DefenderPass
)
# Runner mode switches firewall, audit, WER, LocalDumps and Defender settings: only on a disposable
# GitHub-hosted machine, never on an acceptance PC (the maintainer's rule: its security settings stay as they are).
if ($Mode -eq 'runner' -and -not ($env:GITHUB_ACTIONS -eq 'true' -and $env:RUNNER_ENVIRONMENT -eq 'github-hosted')) {
    throw 'Runner mode changes system settings and runs only on a GitHub-hosted runner; use -Mode acceptance.'
}
$ErrorActionPreference = 'Continue'
Set-StrictMode -Version 2
$Kit = Split-Path -Parent $MyInvocation.MyCommand.Path
$RunId = (Get-Date).ToUniversalTime().ToString('yyyyMMdd-HHmmss') + '-' + [guid]::NewGuid().ToString('N').Substring(0, 6)
$Out = Join-Path ([IO.Path]::GetFullPath($Out)) $RunId
[void](New-Item -ItemType Directory -Path $Out -Force)
$TestAddress = '203.0.113.7'
$Summary = [ordered]@{ run = $RunId; mode = $Mode; started_utc = (Get-Date).ToUniversalTime().ToString('o') }
if ($Mode -eq 'acceptance') {
    # Nothing below may change this PC's settings.
    $NoCapture = $true; $FailFast = $false; $DefenderPass = $false
}

function Get-RegValue([string]$Path, [string]$Name) {
    # Strict mode refuses a missing property; a missing key or value reads as $null here.
    $Item = Get-ItemProperty -LiteralPath $Path -Name $Name -ErrorAction SilentlyContinue
    if ($null -eq $Item) { return $null }
    return $Item.$Name
}

function Get-FirewallState {
    @(Get-NetFirewallProfile -PolicyStore ActiveStore | ForEach-Object { [ordered]@{ name = $_.Name; enabled = [string]$_.Enabled
        outbound = [string]$_.DefaultOutboundAction; local_rules = [string]$_.AllowLocalFirewallRules } })
}

$PolicyRule = 'FundsTrace W2 managed outbound allow'
function Set-ManagedPolicyFirewall {
    # A managed machine: the firewall is on by local group policy, outbound blocked by default and local
    # rules not merged. Everything but the test address stays reachable, so the runner keeps its link.
    Set-NetFirewallProfile -PolicyStore localhost -All -Enabled True -DefaultOutboundAction Block -AllowLocalFirewallRules False
    New-NetFirewallRule -PolicyStore localhost -DisplayName $PolicyRule -Direction Outbound -Action Allow `
        -RemoteAddress @('0.0.0.0-203.0.113.6', '203.0.113.8-255.255.255.255', '::/0') | Out-Null
    & gpupdate.exe /target:computer /force | Out-Null
}
function Clear-ManagedPolicyFirewall {
    Get-NetFirewallRule -PolicyStore localhost -DisplayName $PolicyRule -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    Set-NetFirewallProfile -PolicyStore localhost -All -Enabled NotConfigured -DefaultOutboundAction NotConfigured -AllowLocalFirewallRules NotConfigured
    & gpupdate.exe /target:computer /force | Out-Null
}

function Save-Json([string]$Name, $Value) {
    [IO.File]::WriteAllText((Join-Path $Out $Name), ($Value | ConvertTo-Json -Depth 8), [Text.UTF8Encoding]::new($false))
}

Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class SaferLaunch {
    [DllImport("advapi32.dll", SetLastError = true)]
    static extern bool SaferCreateLevel(uint scope, uint level, uint openFlags, out IntPtr handle, IntPtr reserved);
    [DllImport("advapi32.dll", SetLastError = true)]
    static extern bool SaferComputeTokenFromLevel(IntPtr level, IntPtr inToken, out IntPtr outToken, uint flags, IntPtr reserved);
    [DllImport("advapi32.dll", SetLastError = true)]
    static extern bool SaferCloseLevel(IntPtr handle);
    [DllImport("advapi32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    static extern bool ConvertStringSidToSid(string sid, out IntPtr psid);
    [DllImport("advapi32.dll", SetLastError = true)]
    static extern bool SetTokenInformation(IntPtr token, int infoClass, ref TOKEN_MANDATORY_LABEL info, int length);
    [DllImport("advapi32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    static extern bool CreateProcessAsUserW(IntPtr token, string app, string cmd, IntPtr pa, IntPtr ta, bool inherit,
        uint flags, IntPtr env, string dir, ref STARTUPINFO si, out PROCESS_INFORMATION pi);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern uint WaitForSingleObject(IntPtr handle, uint ms);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool GetExitCodeProcess(IntPtr handle, out uint code);
    [DllImport("kernel32.dll")]
    static extern bool CloseHandle(IntPtr handle);
    [DllImport("userenv.dll", SetLastError = true)]
    static extern bool CreateEnvironmentBlock(out IntPtr env, IntPtr token, bool inherit);
    [StructLayout(LayoutKind.Sequential)]
    struct SID_AND_ATTRIBUTES { public IntPtr Sid; public uint Attributes; }
    [StructLayout(LayoutKind.Sequential)]
    struct TOKEN_MANDATORY_LABEL { public SID_AND_ATTRIBUTES Label; }
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    struct STARTUPINFO { public int cb; public string r; public string d; public string t; public int x, y, w, h, cx, cy, fill, flags;
        public short show, r2; public IntPtr r3, i, o, e; }
    [StructLayout(LayoutKind.Sequential)]
    struct PROCESS_INFORMATION { public IntPtr process, thread; public int pid, tid; }

    // Runs `cmd` under the Safer normal-user token at Medium integrity and returns its exit code.
    public static int Run(string cmd, string dir, uint timeoutMs) {
        IntPtr level, token;
        if (!SaferCreateLevel(2, 0x20000, 1, out level, IntPtr.Zero)) throw new System.ComponentModel.Win32Exception();
        try {
            if (!SaferComputeTokenFromLevel(level, IntPtr.Zero, out token, 0, IntPtr.Zero)) throw new System.ComponentModel.Win32Exception();
        } finally { SaferCloseLevel(level); }
        IntPtr medium;
        if (!ConvertStringSidToSid("S-1-16-8192", out medium)) throw new System.ComponentModel.Win32Exception();
        TOKEN_MANDATORY_LABEL label = new TOKEN_MANDATORY_LABEL();
        label.Label.Sid = medium; label.Label.Attributes = 0x20;
        if (!SetTokenInformation(token, 25, ref label, Marshal.SizeOf(label) + 12)) throw new System.ComponentModel.Win32Exception();
        IntPtr env;
        if (!CreateEnvironmentBlock(out env, token, false)) throw new System.ComponentModel.Win32Exception();
        STARTUPINFO si = new STARTUPINFO(); si.cb = Marshal.SizeOf(si);
        PROCESS_INFORMATION pi;
        // CREATE_UNICODE_ENVIRONMENT | CREATE_NEW_CONSOLE
        if (!CreateProcessAsUserW(token, null, cmd, IntPtr.Zero, IntPtr.Zero, false, 0x400 | 0x10, env, dir, ref si, out pi))
            throw new System.ComponentModel.Win32Exception();
        CloseHandle(pi.thread);
        try {
            if (WaitForSingleObject(pi.process, timeoutMs) != 0) return -2;
            uint code; GetExitCodeProcess(pi.process, out code); return (int)code;
        } finally { CloseHandle(pi.process); CloseHandle(token); }
    }
}
'@

function Invoke-AsNormalUser([string]$Label, [string[]]$Arguments, [hashtable]$Environment = @{}, [int]$TimeoutMinutes = 30) {
    # Every path goes through a UTF-8 JSON file: the command line carries only ASCII-safe quoting of that file.
    $Spec = [ordered]@{ argv = @($Python) + $Arguments; cwd = $Repo; env = $Environment
        log = (Join-Path $Out ($Label + '.log')); whoami = (Join-Path $Out ($Label + '.whoami.csv')) }
    $SpecPath = Join-Path $Out ($Label + '.spec.json')
    [IO.File]::WriteAllText($SpecPath, ($Spec | ConvertTo-Json -Depth 4), [Text.UTF8Encoding]::new($false))
    $Line = '"' + $Python + '" "' + (Join-Path $Kit 'w2_exec.py') + '" "' + $SpecPath + '"'
    return [SaferLaunch]::Run($Line, $Repo, [uint32]($TimeoutMinutes * 60000))
}

# ---- item 1: baseline
$Os = Get-CimInstance Win32_OperatingSystem
$Display = (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion')
$Baseline = [ordered]@{
    caption = $Os.Caption; version = $Os.Version; build = $Os.BuildNumber; ubr = $Display.UBR; display = $Display.DisplayVersion
    enable_lua = Get-RegValue 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System' 'EnableLUA'
    defender_realtime = $(try { [string](Get-MpComputerStatus -ErrorAction Stop).RealTimeProtectionEnabled } catch { 'unreadable' })
    wer_policy_disabled = Get-RegValue 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\Windows Error Reporting' 'Disabled'
    wer_service = [string](Get-Service WerSvc -ErrorAction SilentlyContinue).Status
    repo_marker = $(if (Test-Path -LiteralPath (Join-Path $Repo 'app')) { 'source subset from the bundle (see bundle receipt)' } else { 'missing' })
    firewall = Get-FirewallState
    third_party_security = 'not covered'
}
if ($Installer) { $Baseline.installer_sha256 = (Get-FileHash -LiteralPath $Installer -Algorithm SHA256).Hash }
$ReviewArchive = Join-Path $Resources 'review-runtime.tar'
if (Test-Path -LiteralPath $ReviewArchive -PathType Leaf) { $Baseline.review_archive_sha256 = (Get-FileHash -LiteralPath $ReviewArchive -Algorithm SHA256).Hash }
$ReviewRoot = Join-Path $Resources 'review-runtime'
$Manifest = Join-Path $Out 'review-runtime.sha256.tsv'
$Files = @(Get-ChildItem -LiteralPath $ReviewRoot -Recurse -File | Sort-Object FullName)
$Writer = [IO.StreamWriter]::new($Manifest, $false, [Text.UTF8Encoding]::new($false))
foreach ($File in $Files) { $Writer.WriteLine((Get-FileHash -LiteralPath $File.FullName -Algorithm SHA256).Hash + "`t" + $File.FullName.Substring($ReviewRoot.Length + 1)) }
$Writer.Close()
$Baseline.review_runtime_files = $Files.Count
$Baseline.review_runtime_manifest_sha256 = (Get-FileHash -LiteralPath $Manifest -Algorithm SHA256).Hash
Save-Json 'baseline.json' $Baseline
# LocalDumps dumps every program, so the product refuses to review where the key exists. A GitHub runner
# image has the key; on the runner only it is set aside for the run and put back at the end.
$Dumps = 'HKLM:\SOFTWARE\Microsoft\Windows\Windows Error Reporting\LocalDumps'
$DumpsBackup = $null
$Summary.local_dumps_key_before = Test-Path -LiteralPath $Dumps
if ($Mode -eq 'runner' -and $Summary.local_dumps_key_before) {
    $DumpsBackup = Join-Path $Out 'localdumps-backup.reg'
    & reg.exe export 'HKLM\SOFTWARE\Microsoft\Windows\Windows Error Reporting\LocalDumps' $DumpsBackup /y | Out-Null
    Remove-Item -LiteralPath $Dumps -Recurse -Force
}
$OriginalFirewall = @{}
foreach ($Profile in Get-NetFirewallProfile) { $OriginalFirewall[$Profile.Name] = $Profile.Enabled }

if ($StageAsNormalUser) {
    # See stage_copy in w2_run.py: the files must be owned by the user the review runs as. On the acceptance PC
    # (administrator, UAC off) the installer's files belong to Administrators, which the normal-user token holds
    # deny-only; a standard user's own per-user installation owns them, which this copy reproduces.
    $Staged = Join-Path $env:LOCALAPPDATA 'Programs\FundsTrace 复审\resources'
    $Summary.staged_exit = Invoke-AsNormalUser 'stage' @((Join-Path $Kit 'w2_run.py'), '--repo', $Repo, '--resources', $Resources,
        '--out', $Out, '--label', 'stage', '--stage-to', $Staged)
    if ($Summary.staged_exit -ne 0) { throw 'Staging the review runtime as the normal user failed.' }
    $Resources = $Staged
    $ReviewRoot = Join-Path $Resources 'review-runtime'
    $Summary.staged = $true
}
$ArchiveForm = Test-Path -LiteralPath (Join-Path $Resources 'review-runtime.tar') -PathType Leaf
$Summary.archive_form = $ArchiveForm
if ($ArchiveForm) {
    # The installed form: the product's host, as this user, unpacks the archive into this user's folder and checks it.
    $Summary.tree_exit = Invoke-AsNormalUser 'tree' @((Join-Path $Kit 'w2_run.py'), '--repo', $Repo, '--resources', $Resources,
        '--out', $Out, '--label', 'tree', '--phases', 'tree')
    if ($Summary.tree_exit -ne 0) { throw 'Preparing the review tree as the normal user failed.' }
    $Tree = Get-Content -Raw -LiteralPath (Join-Path $Out 'tree\tree.json') -Encoding UTF8 | ConvertFrom-Json
    $Summary.review_prepare = $Tree.prepare
}

# ---- item 7: capture
$AuditGuids = @('{0CCE922B-69AE-11D9-BED3-505054503030}', '{0CCE9226-69AE-11D9-BED3-505054503030}')
$CaptureStart = (Get-Date).ToUniversalTime()
$DnsLog = 'Microsoft-Windows-DNS-Client/Operational'
$DnsWasEnabled = $null
$DnsSizeBefore = 0
$CaptureOpen = $false
try {
if (-not $NoCapture) {
    $CaptureOpen = $true
    $DnsWasEnabled = ((& wevtutil.exe gl $DnsLog) -match '^enabled:\s*true').Count -gt 0
    # The runner's own traffic fills the default 1 MB log within minutes; keep the whole run.
    $SizeLine = @(& wevtutil.exe gl $DnsLog) | Where-Object { $_ -match '^\s*maxSize:\s*\d+' } | Select-Object -First 1
    if ($SizeLine) { $DnsSizeBefore = [int64]($SizeLine -replace '^\s*maxSize:\s*', '').Trim() }
    & wevtutil.exe sl $DnsLog /e:true /ms:268435456 | Out-Null
    # The DNS client service's process: a query it sends was made for someone, unlike an in-process attempt.
    $Summary.dnscache_pid = (Get-CimInstance Win32_Service -Filter "Name='Dnscache'").ProcessId
    & auditpol.exe /backup ("/file:" + (Join-Path $Out 'auditpol-backup.csv')) | Out-Null
    foreach ($Guid in $AuditGuids) { & auditpol.exe /set ("/subcategory:" + $Guid) /success:enable /failure:enable | Out-Null }
    & pktmon.exe filter remove | Out-Null
    & pktmon.exe filter add w2-test -i $TestAddress | Out-Null
    & pktmon.exe start --capture --pkt-size 128 -f (Join-Path $Out 'pktmon.etl') | Out-Null
}

try {
    # ---- items 2 to 5, 8, 9 under the normal-user token, firewall on then off
    if ($Mode -eq 'acceptance') { $States = @('asis') }
    else {
        $States = @('on')
        if (-not $KeepFirewallOn) { $States += 'off', 'policy' }
    }
    foreach ($State in $States) {
        if ($State -eq 'on') { Set-NetFirewallProfile -All -Enabled True }
        elseif ($State -eq 'off') { Set-NetFirewallProfile -All -Enabled False }
        elseif ($State -eq 'policy') { Set-NetFirewallProfile -All -Enabled False; Set-ManagedPolicyFirewall }
        # What is in force, not only what was asked: a local policy could hold the firewall in another state.
        $Active = Get-FirewallState
        $Marks = @{ start = (Get-Date).ToUniversalTime() }
        $Code = Invoke-AsNormalUser ('w2-fw-' + $State) @((Join-Path $Kit 'w2_run.py'), '--repo', $Repo, '--resources', $Resources,
            '--out', $Out, '--label', ('fw-' + $State), '--phases', $(if ($State -in 'on', 'asis') { $Phases } else { 'matrix' }))
        if ($State -eq 'policy') { Clear-ManagedPolicyFirewall }
        # Where the product's self-check stopped on the DNS answer, one diagnosis round with that check relaxed
        # (W2_RELAX_DNS, kit only) shows whether the code is a denial on this Windows. Not product evidence.
        $Matrix = Join-Path $Out ('fw-' + $State + '\matrix.json')
        if ($Mode -eq 'runner' -and $State -eq 'on' -and (Test-Path -LiteralPath $Matrix)) {
            $Inside = (Get-Content -Raw -LiteralPath $Matrix -Encoding UTF8 | ConvertFrom-Json).inside
            if ($Inside.PSObject.Properties.Name -contains 'stopped' -and $Inside.stopped -eq 'container_check' -and $Inside.facts.dns -eq 'error') {
                $Summary.fw_on_relaxed_exit = Invoke-AsNormalUser 'w2-fw-on-relaxed' @((Join-Path $Kit 'w2_run.py'), '--repo', $Repo, '--resources', $Resources,
                    '--out', $Out, '--label', 'fw-on-relaxed', '--phases', 'matrix,images') @{ W2_RELAX_DNS = '1' }
            }
        }
        $Summary[('fw_' + $State)] = [ordered]@{ exit = $Code; active = $Active; start_utc = $Marks.start.ToString('o'); end_utc = (Get-Date).ToUniversalTime().ToString('o') }
    }
} finally {
    if ($Mode -eq 'runner') {
        if ($States -contains 'policy') { Clear-ManagedPolicyFirewall }
        foreach ($Name in $OriginalFirewall.Keys) { Set-NetFirewallProfile -Name $Name -Enabled $OriginalFirewall[$Name] }
    }
}
$Summary.firewall_after_rounds = Get-FirewallState

# ---- contract tests of the product against the installed runtime, normal-user token
if ($ArchiveForm) {
    $ReviewEnvironment = @{ FUNDS_TRACE_REVIEW_FILES = $Tree.files; FUNDS_TRACE_REVIEW_NODE = $Tree.node }
} else {
    $ReviewEnvironment = @{ FUNDS_TRACE_REVIEW_FILES = (Join-Path $ReviewRoot 'files'); FUNDS_TRACE_REVIEW_NODE = (Join-Path $ReviewRoot 'fundstrace-review-node.exe') }
}
$Summary.contract_exit = Invoke-AsNormalUser 'contract' @('-m', 'pytest', 'tests/test_official_review_runtime.py', '-q', '-p', 'no:cacheprovider', '-rA',
    ('--junitxml=' + (Join-Path $Out 'contract.xml'))) $ReviewEnvironment

# ---- item 9: fail-fast crashes with WER switched on by policy for these crashes only
if ($FailFast) {
    $WerPolicy = 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\Windows Error Reporting'
    $WerBefore = Get-RegValue $WerPolicy 'Disabled' 
    $Summary.wer_policy_disabled_before = $WerBefore
    try {
        if (-not (Test-Path -LiteralPath $WerPolicy)) { New-Item -Path $WerPolicy -Force | Out-Null }
        Set-ItemProperty -LiteralPath $WerPolicy -Name Disabled -Value 0 -Type DWord
        $Summary.failfast_window = [ordered]@{ start_utc = (Get-Date).ToUniversalTime().ToString('o') }
        # Two passes: with the LocalDumps key (the product must refuse to start), and without it, so the
        # exclusion of the review's Node name itself is observed. The key is this runner's own; put back after.
        if ($DumpsBackup) {
            & reg.exe import $DumpsBackup | Out-Null
            # Dumps sent to a share would leave the computer: the product must refuse (the test address, unrouted).
            Set-ItemProperty -LiteralPath $Dumps -Name DumpFolder -Value '\\203.0.113.7\w2dumps' -Type ExpandString
            $Summary.failfast_dumps_exit = Invoke-AsNormalUser 'w2-failfast-dumps' @((Join-Path $Kit 'w2_run.py'), '--repo', $Repo, '--resources', $Resources,
                '--out', $Out, '--label', 'failfast-dumps', '--phases', 'failfast')
            Remove-Item -LiteralPath $Dumps -Recurse -Force
        }
        # A server image queues no report by default; ForceQueue keeps every report on disk so the neutral
        # cell can show that WER observes, and the review's Node name can show it is excluded. Runner only.
        $WerKey = 'HKLM:\SOFTWARE\Microsoft\Windows\Windows Error Reporting'
        $QueueBefore = Get-RegValue $WerKey 'ForceQueue'
        try {
            # A server image may also hold WER off and ask no consent: switch it on for these cells (runner only).
            Set-ItemProperty -LiteralPath $WerKey -Name ForceQueue -Value 1 -Type DWord
            Set-ItemProperty -LiteralPath $WerKey -Name Disabled -Value 0 -Type DWord
            if (-not (Test-Path -LiteralPath (Join-Path $WerKey 'Consent'))) { New-Item -Path (Join-Path $WerKey 'Consent') -Force | Out-Null }
            Set-ItemProperty -LiteralPath (Join-Path $WerKey 'Consent') -Name DefaultConsent -Value 1 -Type DWord
            Start-Service WerSvc -ErrorAction SilentlyContinue
            $Summary.wer_service_for_failfast = [string](Get-Service WerSvc).Status
            $Summary.failfast_exit = Invoke-AsNormalUser 'w2-failfast' @((Join-Path $Kit 'w2_run.py'), '--repo', $Repo, '--resources', $Resources,
                '--out', $Out, '--label', 'failfast', '--phases', 'failfast')
        } finally {
            if ($null -eq $QueueBefore) { Remove-ItemProperty -LiteralPath $WerKey -Name ForceQueue -ErrorAction SilentlyContinue }
            else { Set-ItemProperty -LiteralPath $WerKey -Name ForceQueue -Value $QueueBefore -Type DWord }
        }
        # Which WER and LocalDumps states write a dump at all (no product involved): decides the product's
        # LocalDumps rule. The acceptance image holds WER off by policy and a LocalDumps key with one
        # application subkey only. Runner only; every value is put back.
        $Policy = 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\Windows Error Reporting'
        $PolicyBefore = Get-RegValue $Policy 'Disabled'
        try {
            foreach ($Cell in @(
                    @{ label = 'ff-dumps-empty-wer-on'; subkey = $false; disabled = 0 },
                    @{ label = 'ff-dumps-empty-wer-policy-off'; subkey = $false; disabled = 1 },
                    @{ label = 'ff-dumps-explorer-only-wer-on'; subkey = $true; disabled = 0 },
                    @{ label = 'ff-dumps-explorer-only-wer-policy-off'; subkey = $true; disabled = 1 })) {
                if (Test-Path -LiteralPath $Dumps) { Remove-Item -LiteralPath $Dumps -Recurse -Force }
                New-Item -Path $Dumps -Force | Out-Null
                if ($Cell.subkey) { New-Item -Path (Join-Path $Dumps 'explorer.exe') -Force | Out-Null }
                if (-not (Test-Path -LiteralPath $Policy)) { New-Item -Path $Policy -Force | Out-Null }
                Set-ItemProperty -LiteralPath $Policy -Name Disabled -Value $Cell.disabled -Type DWord
                & gpupdate.exe /target:computer /force | Out-Null
                $Summary[$Cell.label] = Invoke-AsNormalUser $Cell.label @((Join-Path $Kit 'w2_run.py'), '--repo', $Repo, '--resources', $Resources,
                    '--out', $Out, '--label', $Cell.label, '--phases', 'ffoutside')
            }
            # Ways for the review itself to leave no dump, with dumps on for every program (empty key, WER on).
            Set-ItemProperty -LiteralPath $Policy -Name Disabled -Value 0 -Type DWord
            & gpupdate.exe /target:computer /force | Out-Null
            if (Test-Path -LiteralPath $Dumps) { Remove-Item -LiteralPath $Dumps -Recurse -Force }
            New-Item -Path $Dumps -Force | Out-Null
            $UserDumps = 'HKCU:\SOFTWARE\Microsoft\Windows\Windows Error Reporting\LocalDumps\fundstrace-review-node.exe'
            # a) a per-user LocalDumps entry for the review's Node with DumpCount 0 (no administrator needed)
            New-Item -Path $UserDumps -Force | Out-Null
            Set-ItemProperty -LiteralPath $UserDumps -Name DumpCount -Value 0 -Type DWord
            $Summary['ff-hkcu-dumpcount0'] = Invoke-AsNormalUser 'ff-hkcu-dumpcount0' @((Join-Path $Kit 'w2_run.py'), '--repo', $Repo, '--resources', $Resources,
                '--out', $Out, '--label', 'ff-hkcu-dumpcount0', '--phases', 'ffoutside') @{ W2_FF_REVIEW_ONLY = '1' }
            Remove-Item -LiteralPath (Split-Path -Parent $UserDumps) -Recurse -Force
            # b) the same entry machine-wide (an installer with administrator rights could write it)
            New-Item -Path (Join-Path $Dumps 'fundstrace-review-node.exe') -Force | Out-Null
            Set-ItemProperty -LiteralPath (Join-Path $Dumps 'fundstrace-review-node.exe') -Name DumpCount -Value 0 -Type DWord
            $Summary['ff-hklm-app-dumpcount0'] = Invoke-AsNormalUser 'ff-hklm-app-dumpcount0' @((Join-Path $Kit 'w2_run.py'), '--repo', $Repo, '--resources', $Resources,
                '--out', $Out, '--label', 'ff-hklm-app-dumpcount0', '--phases', 'ffoutside') @{ W2_FF_REVIEW_ONLY = '1' }
            Remove-Item -LiteralPath (Join-Path $Dumps 'fundstrace-review-node.exe') -Recurse -Force
            # d) the review's own dumps left by the cells above go when the next review is prepared
            $DumpDir = Join-Path $env:LOCALAPPDATA 'CrashDumps'
            $Summary.review_dumps_before_prepare = @(Get-ChildItem -LiteralPath $DumpDir -Filter 'fundstrace-review-node.exe.*.dmp' -File -ErrorAction SilentlyContinue).Count
            $Summary['dumps-cleared'] = Invoke-AsNormalUser 'dumps-cleared' @((Join-Path $Kit 'w2_run.py'), '--repo', $Repo, '--resources', $Resources,
                '--out', $Out, '--label', 'dumps-cleared', '--phases', 'facts')
            $Summary.review_dumps_after_prepare = @(Get-ChildItem -LiteralPath $DumpDir -Filter 'fundstrace-review-node.exe.*.dmp' -File -ErrorAction SilentlyContinue).Count
            $Summary.other_dumps_after_prepare = @(Get-ChildItem -LiteralPath $DumpDir -Filter '*.dmp' -File -ErrorAction SilentlyContinue).Count
            # c) an ordinary crash (access violation) inside the container: the Job ends it without WER?
            $Summary['av-cells'] = Invoke-AsNormalUser 'av-cells' @((Join-Path $Kit 'w2_run.py'), '--repo', $Repo, '--resources', $Resources,
                '--out', $Out, '--label', 'av-cells', '--phases', 'avcells') @{ W2_SKIP_DUMPS_CHECK = '1' }
        } finally {
            Remove-Item -LiteralPath 'HKCU:\SOFTWARE\Microsoft\Windows\Windows Error Reporting\LocalDumps' -Recurse -Force -ErrorAction SilentlyContinue
            if (Test-Path -LiteralPath $Dumps) { Remove-Item -LiteralPath $Dumps -Recurse -Force }
            if ($null -eq $PolicyBefore) { Remove-ItemProperty -LiteralPath $Policy -Name Disabled -ErrorAction SilentlyContinue }
            else { Set-ItemProperty -LiteralPath $Policy -Name Disabled -Value $PolicyBefore -Type DWord }
        }
        $Summary.failfast_window.end_utc = (Get-Date).ToUniversalTime().ToString('o')
    } finally {
        if ($null -eq $WerBefore) { Remove-ItemProperty -LiteralPath $WerPolicy -Name Disabled -ErrorAction SilentlyContinue }
        else { Set-ItemProperty -LiteralPath $WerPolicy -Name Disabled -Value $WerBefore -Type DWord }
        $Summary.wer_policy_disabled_after = Get-RegValue $WerPolicy 'Disabled' 
    }
}

# ---- item 6: loopback exemption, administrator only; a system setting, so on the runner only
if ($Mode -eq 'runner') {
foreach ($Pair in $ReviewEnvironment.GetEnumerator()) { Set-Item -Path ('env:' + $Pair.Key) -Value $Pair.Value }
Push-Location -LiteralPath $Repo
& $Python -m pytest tests/test_official_review_runtime.py -q -p no:cacheprovider -rA -k loopback ('--junitxml=' + (Join-Path $Out 'loopback.xml')) *> (Join-Path $Out 'loopback.log')
$Summary.loopback_exit = $LASTEXITCODE
& CheckNetIsolation.exe LoopbackExempt -s *> (Join-Path $Out 'loopback-exemptions-after.txt')
Pop-Location
}

# ---- item 7: stop capture and export
if (-not $NoCapture) {
    $DnsQuery = "*[System[TimeCreated[@SystemTime>='{0}']]]" -f $CaptureStart.ToString('yyyy-MM-ddTHH:mm:ss.000Z')
    & wevtutil.exe epl $DnsLog (Join-Path $Out 'dns-client.evtx') ("/q:" + $DnsQuery) /ow:true
    & pktmon.exe stop | Out-Null
    & pktmon.exe etl2txt (Join-Path $Out 'pktmon.etl') -o (Join-Path $Out 'pktmon.txt') | Out-Null
    # Packets with their capture times, for reading by time window.
    & pktmon.exe etl2pcap (Join-Path $Out 'pktmon.etl') -o (Join-Path $Out 'pktmon.pcapng') | Out-Null
    & pktmon.exe filter remove | Out-Null
    $Query = "*[System[(EventID=4688 or EventID=5156 or EventID=5157) and TimeCreated[@SystemTime>='{0}']]]" -f $CaptureStart.ToString('yyyy-MM-ddTHH:mm:ss.000Z')
    & wevtutil.exe epl Security (Join-Path $Out 'security.evtx') ("/q:" + $Query) /ow:true
    & auditpol.exe /restore ("/file:" + (Join-Path $Out 'auditpol-backup.csv')) | Out-Null
    $Summary.pktmon_lines_test_address = @(Select-String -LiteralPath (Join-Path $Out 'pktmon.txt') -SimpleMatch -Pattern $TestAddress -ErrorAction SilentlyContinue).Count
    # Connection events of the review Node, by verdict and destination class.
    $Rows = @{}
    foreach ($Event in @(Get-WinEvent -FilterHashtable @{ LogName = 'Security'; Id = 5156, 5157; StartTime = $CaptureStart.ToLocalTime() } -ErrorAction SilentlyContinue)) {
        $Xml = [xml]$Event.ToXml(); $Data = @{}
        foreach ($Node in $Xml.Event.EventData.Data) { $Data[$Node.Name] = [string]$Node.'#text' }
        if ($Data['Application'] -notmatch 'fundstrace-review-node|\\control(-node)?\\node\.exe') { continue }
        $Image = Split-Path -Leaf $Data['Application']
        $Class = if ($Data['DestAddress'] -match '^(127\.|::1$|::ffff:127\.)') { 'loopback' } elseif ($Data['DestAddress'] -eq $TestAddress) { 'test' } else { 'other' }
        $Key = '{0}|{1}|{2}|{3}|{4}' -f $(if ($Event.Id -eq 5157) { 'blocked' } else { 'allowed' }), $Image, $Data['Direction'], $Class, $Data['DestPort']
        $Rows[$Key] = 1 + [int]$Rows[$Key]
    }
    $Summary.review_node_connections = $Rows
}
} finally {
    # Whatever stopped the run, the PC's own settings go back as they were.
    if ($CaptureOpen) {
        & pktmon.exe stop 2>$null | Out-Null
        & pktmon.exe filter remove 2>$null | Out-Null
        & auditpol.exe /restore ("/file:" + (Join-Path $Out 'auditpol-backup.csv')) | Out-Null
        if ($DnsWasEnabled -eq $false) { & wevtutil.exe sl $DnsLog /e:false | Out-Null }
        if ($DnsSizeBefore -gt 0) { & wevtutil.exe sl $DnsLog /ms:$DnsSizeBefore | Out-Null }
    }
    if ($Mode -eq 'runner') { foreach ($Name in $OriginalFirewall.Keys) { Set-NetFirewallProfile -Name $Name -Enabled $OriginalFirewall[$Name] } }
    $Summary.restored_firewall = Get-FirewallState
}

# ---- Defender on for one pass: fresh unpack, check, container, one review in the container
if ($DefenderPass) {
    # Runner only: real-time protection is switched on through Defender's own preference for this pass.
    $DefenderWas = $(try { (Get-MpPreference -ErrorAction Stop).DisableRealtimeMonitoring } catch { $null })
    $Summary.defender_before = $(try { [string](Get-MpComputerStatus -ErrorAction Stop).RealTimeProtectionEnabled } catch { 'unreadable' })
    try {
        Set-MpPreference -DisableRealtimeMonitoring $false -ErrorAction SilentlyContinue
        Start-Sleep -Seconds 10
        $Summary.defender_on = $(try { [string](Get-MpComputerStatus -ErrorAction Stop).RealTimeProtectionEnabled } catch { 'unreadable' })
        $Fresh = Join-Path $env:LOCALAPPDATA 'FundsTrace\r-defender'
        $Watch = [Diagnostics.Stopwatch]::StartNew()
        $Summary.defender_tree_exit = Invoke-AsNormalUser 'w2-defender-tree' @((Join-Path $Kit 'w2_run.py'), '--repo', $Repo, '--resources', $Resources,
            '--out', $Out, '--label', 'defender-tree', '--phases', 'tree', '--unpack-root', $Fresh)
        $DefTree = Get-Content -Raw -LiteralPath (Join-Path $Out 'defender-tree\tree.json') -Encoding UTF8 | ConvertFrom-Json
        $Summary.defender_prepare = $DefTree.prepare
        $Summary.defender_review_exit = Invoke-AsNormalUser 'w2-defender-review' @('-m', 'pytest', 'tests/test_official_review_runtime.py', '-q', '-p', 'no:cacheprovider', '-rA',
            '-k', 'runs_in_a_container_that_reaches_only_its_pipe', ('--junitxml=' + (Join-Path $Out 'defender-review.xml'))) @{ FUNDS_TRACE_REVIEW_FILES = $DefTree.files; FUNDS_TRACE_REVIEW_NODE = $DefTree.node }
        $Summary.defender_seconds = [math]::Round($Watch.Elapsed.TotalSeconds, 1)
        $Summary.defender_detections = @(Get-MpThreatDetection -ErrorAction SilentlyContinue).Count
        cmd /d /c rd /s /q ("\\?\" + $Fresh)
    } finally {
        if ($null -ne $DefenderWas) { Set-MpPreference -DisableRealtimeMonitoring $DefenderWas -ErrorAction SilentlyContinue }
        $Summary.defender_after = $(try { [string](Get-MpComputerStatus -ErrorAction Stop).RealTimeProtectionEnabled } catch { 'unreadable' })
    }
}

if ($DumpsBackup) { & reg.exe import $DumpsBackup | Out-Null }
$Summary.local_dumps_key_after = Test-Path -LiteralPath $Dumps
$Summary.ended_utc = (Get-Date).ToUniversalTime().ToString('o')
foreach ($Name in @('fw-on', 'fw-off', 'fw-policy', 'fw-asis')) {
    $File = Join-Path $Out ($Name + '\summary.json')
    if (Test-Path -LiteralPath $File) { $Summary[$Name] = Get-Content -Raw -LiteralPath $File | ConvertFrom-Json }
}
Save-Json 'summary.json' $Summary
Get-ChildItem -LiteralPath $Out -Recurse -File | Sort-Object FullName | ForEach-Object {
    (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash + "`t" + $_.FullName.Substring($Out.Length + 1)
} | Set-Content -LiteralPath (Join-Path $Out 'EVIDENCE.sha256') -Encoding UTF8
$Summary | ConvertTo-Json -Depth 6
