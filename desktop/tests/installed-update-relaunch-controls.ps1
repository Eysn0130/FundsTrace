#Requires -Version 7.0
# Offline controls. Use UIAutomation's real conditions against in-memory elements.
# Never execute the updater, attach to a window, query processes or open a profile.
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes

function Read-ScriptAst([string]$Relative) {
    $Tokens = $Errors = $null
    $Ast = [System.Management.Automation.Language.Parser]::ParseFile(
        (Join-Path $PSScriptRoot $Relative), [ref]$Tokens, [ref]$Errors)
    if ($Errors.Count) { throw 'RELAUNCH_PARSE_FAILED' }
    return $Ast
}

$Helper = Read-ScriptAst 'installed-update-relaunch.ps1'
foreach ($Statement in $Helper.EndBlock.Statements) {
    if ($Statement -isnot [System.Management.Automation.Language.FunctionDefinitionAst]) { throw 'UNEXPECTED_HELPER_BODY' }
}
# Replace only the external inputs and clock in this process's copy of the helper.
$Source = $Helper.Extent.Text
$Inputs = @{
    '[Windows.Automation.AutomationElement]::FromHandle($Window)' = 'Get-FixtureRoot'
    '[Diagnostics.Process]::GetCurrentProcess().SessionId' = '9'
    '[Diagnostics.Process]::GetProcessById($Owned[0].ProcessId)' = '$script:Fixture.Backend'
    "Get-Content -Raw -LiteralPath (Join-Path `$UserRoot 'preferences.json')" = 'Read-FixtureCase'
    '[DateTime]::UtcNow' = '$script:Fixture.Now'
    'Start-Sleep -Milliseconds 250' = 'Move-Fixture'
}
foreach ($Key in $Inputs.Keys) {
    if (-not $Source.Contains($Key)) { throw 'RELAUNCH_INPUT_CHANGED' }
    $Source = $Source.Replace($Key, $Inputs[$Key])
}
. ([scriptblock]::Create($Source))
function Get-UpdatedBackend {
    if ($script:Fixture.Fault -eq 'backend-count') { return }
    $script:Fixture.Backend
}
function Read-FixtureCase {
    $script:Fixture.Reads++
    if ($script:Fixture.Json -eq 'error') { throw 'SYN_PRIVATE_READ_ERROR' }
    $script:Fixture.Json
}
function Move-Fixture {
    $f = $script:Fixture
    $f.Index++
    if ($f.Index -ge $f.Polls.Count) {
        if ($f.LoseWindow) { $f.Main.MainWindowHandle = [IntPtr]2 }
        $f.Now = $f.Now.AddSeconds(600)
        return
    }
    $f.Fault = $f.Polls[$f.Index]
    $f.Main.Responding = $f.Fault -ne 'window-response'
}

# Execute the actual outer failure handler with an already bound synthetic report.
$Wrapper = Read-ScriptAst '../../scripts/test-windows-updater.ps1'
$Outer = @($Wrapper.EndBlock.Statements | Where-Object { $_ -is [System.Management.Automation.Language.TryStatementAst] })
if ($Outer.Count -ne 1 -or $Outer[0].CatchClauses.Count -ne 1) { throw 'WRAPPER_CATCH_CHANGED' }
$Exercise = [scriptblock]::Create('try {
    $Result = Wait-UpdatedWorkspace $Main $InstallRoot "synthetic" "42" "SYN expected" -Probe $WorkspaceProbe
} catch ' + $Outer[0].CatchClauses[0].Body.Extent.Text)

function New-FixtureControl {
    [pscustomobject]@{Current=[pscustomobject]@{IsOffscreen=$false; IsEnabled=$true; IsKeyboardFocusable=$true; HasKeyboardFocus=$false}}
}
function Get-FixtureRoot {
    $f = $script:Fixture
    if ($f.Fault -eq 'element-unavailable') { throw [Windows.Automation.ElementNotAvailableException]::new() }
    if ($f.Fault -eq 'opaque') { throw 'SYN_PRIVATE_ERROR' }
    $Root = [pscustomobject]@{Current=@{ProcessId=41}; Curtains=0}
    if ($f.Fault -eq 'window-owner') { $Root.Current.ProcessId = 42 }
    $Root | Add-Member ScriptMethod FindFirst {
        param($Scope, $Condition)
        $f = $script:Fixture
        if ($Scope -ne [Windows.Automation.TreeScope]::Descendants) { throw 'SCOPE_CHANGED' }
        if ($Condition -is [Windows.Automation.AndCondition]) {
            $Pair = $Condition.GetConditions()
            if ($Pair.Count -ne 2 -or $Pair[0].Property -ne [Windows.Automation.AutomationElement]::NameProperty -or
                $Pair[1].Property -ne [Windows.Automation.AutomationElement]::ControlTypeProperty) { throw 'PAIR_CHANGED' }
            if ($Pair[0].Value -ceq '当前案件') {
                if ($Pair[1].Value -ne [Windows.Automation.PropertyCondition]::new($Pair[1].Property,
                    [Windows.Automation.ControlType]::ComboBox).Value) { throw 'SELECTOR_TYPE_CHANGED' }
                if ($f.Fault -ne 'selector-present') { return $f.Selector }
            } elseif ($Pair[0].Value -ceq '展开 Agent') {
                if ($Pair[1].Value -ne [Windows.Automation.PropertyCondition]::new($Pair[1].Property,
                    [Windows.Automation.ControlType]::Button).Value) { throw 'TAB_TYPE_CHANGED' }
                if ($f.Fault -ne 'frame-or-tab') { return $f.Tab }
            } else { throw 'CONTROL_CHANGED' }
        } elseif ($Condition.Value -ceq '循迹 FundsTrace 正在启动') {
            $this.Curtains++
            if ($f.Fault -eq 'startup-curtain' -or ($f.Fault -eq 'curtain-clear' -and $this.Curtains -gt 1)) { return $true }
        } elseif ($Condition.Value -ceq '循迹会话') {
            if ($f.Fault -eq 'frame-present') { throw 'SYN_PRIVATE_FRAME' }
            if ($f.Fault -notin @('frame-or-tab','tab-onscreen','tab-enabled','tab-invoke','frame-after-open')) { return $f.Frame }
        } else { throw 'UNEXPECTED_ROOT_SEARCH' }
        return $null
    }
    $Root
}

function Invoke-Control([string[]]$Polls, [string]$Json = '{"fund_case":"42"}', [switch]$Selection,
                        [switch]$Production, [switch]$LoseWindow) {
    $InstallRoot = 'synthetic-install'
    $Main = [pscustomobject]@{Id=41; Handle=1; MainWindowHandle=[IntPtr]1; MainWindowTitle='循迹 FundsTrace'
        SessionId=9; HasExited=$false; Responding=$Polls[0] -ne 'window-response'; StartTime=10; Path=(Join-Path $InstallRoot 'FundsTrace.exe')}
    $Main | Add-Member ScriptMethod Refresh {}
    $Backend = [pscustomobject]@{Handle=2; ProcessId=43; SessionId=9; HasExited=$false; StartTime=11
        Path=(Join-Path $InstallRoot 'resources/backend/funds-trace-backend.exe')}
    $f = $script:Fixture = @{Polls=$Polls; Index=0; Fault=$Polls[0]; Now=[DateTime]::UnixEpoch; Json=$Json; Reads=0
        Main=$Main; Backend=$Backend; Selector=(New-FixtureControl); Tab=(New-FixtureControl); Frame=(New-FixtureControl)
        Edit=(New-FixtureControl); Selection=$Selection.IsPresent; Invokes=0; Focus=0
        Production=$Production.IsPresent; LoseWindow=$LoseWindow.IsPresent}
    if ($f.Fault -eq 'uia-start') { $Main.PSObject.Properties.Remove('Handle') }
    if ($f.Fault -eq 'backend-identity') { $Backend.SessionId = 8 }
    if ($f.Fault -eq 'window-identity') { $Main.MainWindowTitle = 'SYN_PRIVATE_WINDOW' }
    foreach ($Control in @('selector','tab','editor')) {
        $Item = if ($Control -eq 'editor') { $f.Edit } else { $f[$Control] }
        $Item.Current.IsOffscreen = $f.Fault -eq "$Control-onscreen"
        $Item.Current.IsEnabled = $f.Fault -ne "$Control-enabled"
        $Item.Current.IsKeyboardFocusable = $f.Fault -ne "$Control-focusable"
    }
    $f.Selector | Add-Member ScriptMethod TryGetCurrentPattern {
        param($Pattern, [ref]$Out)
        $f = $script:Fixture
        if ($f.Fault -eq 'case-pattern') { return $false }
        if ($Pattern -eq [Windows.Automation.ValuePattern]::Pattern) {
            if ($f.Selection) { return $false }
            $Label = if ($f.Production) { '默认案件' } elseif ($f.Fault -eq 'case-value') { 'SYN EXPECTED' } else { 'SYN expected' }
            $Out.Value = @{Current=@{Value=$Label}}
        } elseif ($Pattern -eq [Windows.Automation.SelectionPattern]::Pattern) {
            $Record = [pscustomobject]@{}
            $Record | Add-Member ScriptMethod GetSelection {
                $Label = if ($script:Fixture.Fault -eq 'case-selection') { 'SYN_PRIVATE_CASE' } else { 'SYN expected' }
                $Items = @(@{Current=@{Name=$Label}})
                if ($script:Fixture.Fault -eq 'case-count') { $Items += $Items[0] }
                return ,$Items
            }
            $Out.Value = @{Current=$Record}
        } else { throw 'PATTERN_CHANGED' }
        return $true
    }
    $f.Selector | Add-Member ScriptMethod SetFocus {
        $script:Fixture.Focus++
        $this.Current.HasKeyboardFocus = $script:Fixture.Fault -ne 'selector-focus'
    }
    $f.Tab | Add-Member ScriptMethod TryGetCurrentPattern {
        param($Pattern, [ref]$Out)
        if ($Pattern -ne [Windows.Automation.InvokePattern]::Pattern) { throw 'INVOKE_CHANGED' }
        if ($script:Fixture.Fault -eq 'tab-invoke') { return $false }
        $Press = [pscustomobject]@{}
        $Press | Add-Member ScriptMethod Invoke { $script:Fixture.Invokes++ }
        $Out.Value = $Press
        return $true
    }
    $f.Frame | Add-Member ScriptMethod FindFirst {
        param($Scope, $Condition)
        if ($Scope -ne [Windows.Automation.TreeScope]::Descendants -or
            $Condition.Property -ne [Windows.Automation.AutomationElement]::ControlTypeProperty) { throw 'EDITOR_SCOPE_CHANGED' }
        if ($Condition.Value -ne [Windows.Automation.PropertyCondition]::new($Condition.Property,
            [Windows.Automation.ControlType]::Edit).Value) { throw 'EDITOR_TYPE_CHANGED' }
        if ($script:Fixture.Fault -ne 'editor-present') { return $script:Fixture.Edit }
        return $null
    }
    $Stage = 'updatedWorkspace'
    $Report = @{status='passed'; failedCheck=$null; lifecycle=@{accountRole='update-user'}; checks=@{installedUpdateConfirmedRestart=$true}}
    $WorkspaceProbe = @{}
    $Result = $null
    $Failed = $false
    if ($Production) {
        $Result = Wait-UpdatedWorkspace $Main $InstallRoot 'synthetic' '1' '默认案件'
    } else {
        . $Exercise
    }
    if ($Report.lifecycle.accountRole -cne 'update-user' -or $Report.checks.Count -ne 1 -or
        -not $Report.checks.installedUpdateConfirmedRestart) { throw 'LOST_JOURNEY_EVIDENCE' }
    if ($Polls[-1] -eq 'ready') {
        if ($Failed -or $Report.Count -ne 4 -or $Report.status -cne 'passed' -or $null -ne $Report.failedCheck -or
            -not [object]::ReferenceEquals($Backend, $Result) -or $f.Focus -ne 1 -or $f.Reads -ne 1) { throw 'SUCCESS_CHANGED' }
        return
    }
    if (-not $Failed -or $null -ne $Result -or $Report.status -cne 'failed' -or $Report.failedCheck -cne $Stage -or
        $Report.wrapperFailedCheck -cne $Stage -or $Report.failureId -cne $Report.failureDetail.kind -or
        $Report.failureLine -le 0 -or ($Report | ConvertTo-Json -Depth 12) -match 'SYN|synthetic-install') { throw 'FAILURE_CHANGED' }
    return $Report.failureDetail
}

$Writer = [Console]::Error
$Messages = [IO.StringWriter]::new()
try {
    [Console]::SetError($Messages)
    Invoke-Control ready '{"fund_case":"1"}' -Production
    Invoke-Control ready
    Invoke-Control ready -Selection
    Invoke-Control @('window-response','startup-curtain','element-unavailable','frame-after-open','ready')
    if ($script:Fixture.Invokes -ne 1) { throw 'DID_NOT_OPEN_TAB' }
    foreach ($Step in @('window-response','startup-curtain','selector-present','selector-onscreen','selector-enabled',
        'selector-focusable','case-pattern','case-value','case-count','case-selection','frame-or-tab','tab-onscreen',
        'tab-enabled','tab-invoke','frame-after-open','editor-present','editor-onscreen','editor-enabled',
        'editor-focusable','selector-focus','curtain-clear','element-unavailable')) {
        $Detail = Invoke-Control $Step -Selection:($Step -in @('case-count','case-selection'))
        if ($Detail.kind -cne 'WORKSPACE_TIMEOUT' -or $Detail.step -cne $Step -or $Detail.counts.Count -ne 1 -or
            $Detail.counts[$Step] -ne 1 -or $Detail.savedCaseReads -ne 1 -or $Detail.savedCaseMatches -ne 1 -or
            $script:Fixture.Invokes -ne [int]($Step -eq 'frame-after-open')) { throw "POLL_FAILED $Step" }
        if ($Step -eq 'element-unavailable' -and $Detail.unavailableAt -cne 'window-owner') { throw 'LOST_UNAVAILABLE_STEP' }
    }
    $Detail = Invoke-Control @('startup-curtain','frame-or-tab','frame-or-tab') '{"fund_case":"SYN_PRIVATE_ID"}'
    if ($Detail.step -cne 'frame-or-tab' -or $Detail.counts['startup-curtain'] -ne 1 -or $Detail.counts['frame-or-tab'] -ne 2 -or
        $Detail.savedCaseReads -ne 1 -or $Detail.savedCaseMatches -ne 0) { throw 'MIXED_TIMEOUT_FAILED' }
    $Detail = Invoke-Control 'frame-or-tab' 'error'
    if ($Detail.kind -cne 'WORKSPACE_TIMEOUT' -or $Detail.savedCaseReads -ne 0 -or $Detail.savedCaseMatches -ne 0) { throw 'READ_MASKED_TIMEOUT' }
    $Detail = Invoke-Control 'frame-or-tab' -LoseWindow
    if ($Detail.kind -cne 'WORKSPACE_TIMEOUT' -or $Detail.savedCaseReads -ne 0 -or $script:Fixture.Reads) { throw 'READ_AFTER_WINDOW_CHANGE' }
    $Detail = Invoke-Control 'saved-case-read' 'error'
    if ($Detail.kind -cne 'WORKSPACE_ERROR' -or $Detail.step -cne 'saved-case-read') { throw 'MISSED_READ_ERROR' }
    $Detail = Invoke-Control 'saved-case-id' '{"fund_case":"43"}'
    if ($Detail.kind -cne 'WORKSPACE_ERROR' -or $Detail.step -cne 'saved-case-id') { throw 'MISSED_WRONG_ID' }
    foreach ($Step in @('uia-start','window-identity','window-owner','frame-present','saved-case-id','backend-count','backend-identity')) {
        $Detail = Invoke-Control $Step $(if ($Step -eq 'saved-case-id') { '{"fund_case":42}' } else { '{"fund_case":"42"}' })
        if ($Detail.step -cne $Step -or $Detail.kind -cne 'WORKSPACE_ERROR' -or $Detail.counts.Count -ne 0) { throw "TERMINAL_FAILED $Step" }
    }
    $Detail = Invoke-Control opaque
    if ($Detail.kind -cne 'WORKSPACE_ERROR' -or $Detail.step -cne 'window-owner') { throw 'OPAQUE_ERROR_FAILED' }
    $Dirty = @{step='arbitrary'; unavailableAt='private'; timedOut='true'; counts=@{'case-value'='1'; bad=3; 'tab-invoke'=-1; 'editor-present'=$true}}
    $Safe = Get-UpdatedWorkspaceFailure $Dirty
    if ($Safe.step -cne 'unclassified' -or $Safe.kind -cne 'WORKSPACE_ERROR' -or $Safe.counts.Count -ne 0 -or $Safe.Count -ne 3) { throw 'PROJECTION_FAILED' }
    if ($Messages.ToString().Contains('SYN')) { throw 'UNSAFE_CONSOLE' }
} finally {
    [Console]::SetError($Writer)
    $Messages.Dispose()
}
'RELAUNCH_CONTROLS_PASSED'
