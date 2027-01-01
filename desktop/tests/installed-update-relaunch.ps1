# Both NSIS relaunches start an uninstrumented client. Inspect only its
# synthetic, process-bound accessibility tree. Never start a substitute GUI.
function Test-UpdatedWorkbench([IntPtr]$Window, [int]$OwnerId, [string]$CaseName, [hashtable]$Probe = @{}) {
    # Keep observations off the success stream. This function must emit exactly one Boolean.
    $Probe.step = 'window-owner'
    $Root = [Windows.Automation.AutomationElement]::FromHandle($Window)
    if ($null -eq $Root -or $Root.Current.ProcessId -ne $OwnerId) { throw 'Relaunch window ownership lost.' }
    $Scope = [Windows.Automation.TreeScope]::Descendants
    $Name = [Windows.Automation.AutomationElement]::NameProperty
    $Type = [Windows.Automation.AutomationElement]::ControlTypeProperty
    $Curtain = [Windows.Automation.PropertyCondition]::new($Name, '循迹 FundsTrace 正在启动')
    $Probe.step = 'startup-curtain'
    if ($null -ne $Root.FindFirst($Scope, $Curtain)) { return $false }
    $Probe.step = 'selector-present'
    $Selector = $Root.FindFirst($Scope, [Windows.Automation.AndCondition]::new(
        [Windows.Automation.PropertyCondition]::new($Name, '当前案件'),
        [Windows.Automation.PropertyCondition]::new($Type, [Windows.Automation.ControlType]::ComboBox)))
    if ($null -eq $Selector) { return $false }
    $Probe.step = 'selector-onscreen'
    if ($Selector.Current.IsOffscreen) { return $false }
    $Probe.step = 'selector-enabled'
    if (-not $Selector.Current.IsEnabled) { return $false }
    $Probe.step = 'selector-focusable'
    if (-not $Selector.Current.IsKeyboardFocusable) { return $false }
    $Probe.step = 'case-pattern'
    $Pattern = $null
    if ($Selector.TryGetCurrentPattern([Windows.Automation.ValuePattern]::Pattern, [ref]$Pattern)) {
        $Probe.step = 'case-value'
        $Selected = $Pattern.Current.Value
    } elseif ($Selector.TryGetCurrentPattern([Windows.Automation.SelectionPattern]::Pattern, [ref]$Pattern)) {
        $Probe.step = 'case-count'
        $Items = $Pattern.Current.GetSelection()
        if ($Items.Count -ne 1) { return $false }
        $Probe.step = 'case-selection'
        $Selected = $Items[0].Current.Name
    } else { return $false }
    if ($Selected -cne $CaseName) { return $false }
    # A failed Host can dismiss the curtain too. Require the live conversation
    # editor, not the panel's draft placeholder or a search box elsewhere.
    $Probe.step = 'frame-present'
    $Frame = $Root.FindFirst($Scope, [Windows.Automation.PropertyCondition]::new($Name, '循迹会话'))
    $Probe.step = 'editor-present'
    if ($null -eq $Frame) {
        # A window too narrow to dock the Agent starts with it folded behind its edge tab (dock.js), and a folded
        # panel is not in this tree. Open it as the user would, then require the same live editor.
        $Probe.step = 'frame-or-tab'
        $Tab = $Root.FindFirst($Scope, [Windows.Automation.AndCondition]::new(
            [Windows.Automation.PropertyCondition]::new($Name, '展开 Agent'),
            [Windows.Automation.PropertyCondition]::new($Type, [Windows.Automation.ControlType]::Button)))
        $Press = $null
        if ($null -eq $Tab) { return $false }
        $Probe.step = 'tab-onscreen'
        if ($Tab.Current.IsOffscreen) { return $false }
        $Probe.step = 'tab-enabled'
        if (-not $Tab.Current.IsEnabled) { return $false }
        $Probe.step = 'tab-invoke'
        if ($Tab.TryGetCurrentPattern([Windows.Automation.InvokePattern]::Pattern, [ref]$Press)) {
            [void]$Press.Invoke()
            $Probe.step = 'frame-after-open'
        }
        return $false
    }
    $Edit = $Frame.FindFirst($Scope, [Windows.Automation.PropertyCondition]::new($Type, [Windows.Automation.ControlType]::Edit))
    if ($null -eq $Edit) { return $false }
    $Probe.step = 'editor-onscreen'
    if ($Edit.Current.IsOffscreen) { return $false }
    $Probe.step = 'editor-enabled'
    if (-not $Edit.Current.IsEnabled) { return $false }
    $Probe.step = 'editor-focusable'
    if (-not $Edit.Current.IsKeyboardFocusable) { return $false }
    $Probe.step = 'selector-focus'
    [void]$Selector.SetFocus()
    if (-not $Selector.Current.HasKeyboardFocus) { return $false }
    $Probe.step = 'curtain-clear'
    return $null -eq $Root.FindFirst($Scope, $Curtain)
}

function Get-UpdatedBackend([int]$OwnerId, [string]$InstallRoot) {
    $Path = (Join-Path $InstallRoot 'resources/backend/funds-trace-backend.exe').Replace('\','\\').Replace("'","\'")
    Get-CimInstance Win32_Process -Filter "ParentProcessId=$OwnerId AND ExecutablePath='$Path'" -Property ProcessId -ErrorAction Stop
}

function Assert-UpdatedWindow($Main, [string]$InstallRoot, [IntPtr]$Window) {
    $Main.Refresh()
    if ($Main.HasExited -or $Main.SessionId -ne [Diagnostics.Process]::GetCurrentProcess().SessionId -or
        $Main.Path -ine (Join-Path $InstallRoot 'FundsTrace.exe') -or $Window -eq [IntPtr]::Zero -or
        $Main.MainWindowHandle -ne $Window -or $Main.MainWindowTitle -cne '循迹 FundsTrace') {
        throw 'Updated workspace process or window changed.'
    }
}

function Test-UpdatedSavedCase([string]$UserRoot, [string]$CaseId, [hashtable]$Probe = @{}) {
    $Probe.step = 'saved-case-read'
    $Saved = Get-Content -Raw -LiteralPath (Join-Path $UserRoot 'preferences.json') | ConvertFrom-Json
    $Probe.step = 'saved-case-id'
    return $Saved.fund_case -is [string] -and $Saved.fund_case -ceq $CaseId
}

function Wait-UpdatedWorkspace($Main, [string]$InstallRoot, [string]$UserRoot, [string]$CaseId, [string]$CaseName,
                               [hashtable]$Probe) {
    $Observe = $null -ne $Probe
    if (-not $Observe) { $Probe = @{} }
    $Probe.step = 'uia-start'
    $Probe.counts = @{}
    $Probe.timedOut = $false
    $Probe.unavailableAt = $null
    Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
    [void]$Main.Handle
    $Window = $Main.MainWindowHandle
    $Deadline = [DateTime]::UtcNow.AddSeconds(600)
    do {
        $Probe.step = 'window-identity'
        Assert-UpdatedWindow $Main $InstallRoot $Window
        $Probe.step = 'window-response'
        try {
            $Ready = $false
            if ($Main.Responding) { $Ready = Test-UpdatedWorkbench $Window $Main.Id $CaseName $Probe }
        } catch [Windows.Automation.ElementNotAvailableException] {
            $Probe.unavailableAt = $Probe.step
            $Probe.step = 'element-unavailable'
            $Ready = $false
        }
        if ($Ready -isnot [bool]) { throw 'Invalid workspace readiness result.' }
        if ($Ready) {
            if (-not (Test-UpdatedSavedCase $UserRoot $CaseId $Probe)) { throw 'Unexpected saved case.' }
            $Probe.step = 'backend-count'
            $Owned = @(Get-UpdatedBackend $Main.Id $InstallRoot)
            if ($Owned.Count -ne 1) { throw 'Updated backend not uniquely bound.' }
            $Probe.step = 'backend-identity'
            $Backend = [Diagnostics.Process]::GetProcessById($Owned[0].ProcessId)
            [void]$Backend.Handle
            $Main.Refresh()
            if ($Backend.HasExited -or $Backend.StartTime -lt $Main.StartTime -or $Backend.SessionId -ne $Main.SessionId -or
                $Backend.Path -ine (Join-Path $InstallRoot 'resources/backend/funds-trace-backend.exe') -or
                $Main.HasExited -or $Main.MainWindowHandle -ne $Window) { throw 'Updated launch changed.' }
            return $Backend
        }
        $Probe.counts[$Probe.step] = 1 + [int]$Probe.counts[$Probe.step]
        Start-Sleep -Milliseconds 250
    } while ([DateTime]::UtcNow -lt $Deadline)
    $Probe.timedOut = $true
    if ($Observe) {
        # Only the synthetic private fixture asks for this comparison. A late
        # match cannot rescue the timeout and a read error must not replace it.
        $Probe.savedCaseReads = 0
        $Probe.savedCaseMatches = 0
        try {
            Assert-UpdatedWindow $Main $InstallRoot $Window
            $Probe.savedCaseMatches = [int](Test-UpdatedSavedCase $UserRoot $CaseId)
            $Probe.savedCaseReads = 1
        } catch {}
    }
    throw 'Updated workspace did not become usable.'
}

function Get-UpdatedWorkspaceFailure([hashtable]$Probe) {
    # The parent installer already carries failureDetail.step and .kind.
    # Project from literals, never from a UIA value, exception or arbitrary key.
    $AllowedSteps = @(
        'uia-start', 'window-identity', 'window-response', 'window-owner', 'startup-curtain',
        'selector-present', 'selector-onscreen', 'selector-enabled', 'selector-focusable',
        'case-pattern', 'case-value', 'case-count', 'case-selection', 'frame-present', 'frame-or-tab',
        'tab-onscreen', 'tab-enabled', 'tab-invoke', 'frame-after-open', 'editor-present',
        'editor-onscreen', 'editor-enabled', 'editor-focusable', 'selector-focus', 'curtain-clear',
        'element-unavailable', 'saved-case-read', 'saved-case-id', 'backend-count', 'backend-identity'
    )
    $Detail = [ordered]@{ kind='WORKSPACE_ERROR'; step='unclassified'; counts=[ordered]@{} }
    foreach ($Step in $AllowedSteps) {
        if ($Step.Equals($Probe['step'])) { $Detail.step = $Step }
        if ($Step.Equals($Probe['unavailableAt'])) { $Detail.unavailableAt = $Step }
        if ($Probe['counts'] -is [hashtable]) {
            $Count = $Probe.counts[$Step]
            if ($Count -is [int] -and $Count -gt 0) { $Detail.counts[$Step] = $Count }
        }
    }
    if ($Probe['timedOut'] -is [bool] -and $Probe.timedOut) {
        $Detail.kind = 'WORKSPACE_TIMEOUT'
        $Detail.savedCaseReads = [int]($Probe['savedCaseReads'] -is [int] -and $Probe.savedCaseReads -eq 1)
        $Detail.savedCaseMatches = [int]($Detail.savedCaseReads -and $Probe['savedCaseMatches'] -is [int] -and $Probe.savedCaseMatches -eq 1)
    }
    return $Detail
}

function Assert-UpdatedExit($Main, $Backend, [string]$InstallRoot) {
    if (-not $Main.HasExited -or $Main.ExitCode -ne 0) { throw 'Updated client exit failed.' }
    if (-not $Backend.WaitForExit(15000) -or $Backend.ExitCode -ne 0 -or
        @(Get-UpdatedBackend $Main.Id $InstallRoot).Count -ne 0) { throw 'Updated backend release failed.' }
}
