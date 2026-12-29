# Both NSIS relaunches start an uninstrumented client. Inspect only its
# synthetic, process-bound accessibility tree. Never start a substitute GUI.
function Test-UpdatedWorkbench([IntPtr]$Window, [int]$OwnerId, [string]$CaseName) {
    $Root = [Windows.Automation.AutomationElement]::FromHandle($Window)
    if ($null -eq $Root -or $Root.Current.ProcessId -ne $OwnerId) { throw 'Relaunch window ownership lost.' }
    $Scope = [Windows.Automation.TreeScope]::Descendants
    $Name = [Windows.Automation.AutomationElement]::NameProperty
    $Type = [Windows.Automation.AutomationElement]::ControlTypeProperty
    $Curtain = [Windows.Automation.PropertyCondition]::new($Name, '循迹 FundsTrace 正在启动')
    if ($null -ne $Root.FindFirst($Scope, $Curtain)) { return $false }
    $Selector = $Root.FindFirst($Scope, [Windows.Automation.AndCondition]::new(
        [Windows.Automation.PropertyCondition]::new($Name, '当前案件'),
        [Windows.Automation.PropertyCondition]::new($Type, [Windows.Automation.ControlType]::ComboBox)))
    if ($null -eq $Selector -or $Selector.Current.IsOffscreen -or -not $Selector.Current.IsEnabled -or
        -not $Selector.Current.IsKeyboardFocusable) { return $false }
    $Pattern = $null
    if ($Selector.TryGetCurrentPattern([Windows.Automation.ValuePattern]::Pattern, [ref]$Pattern)) {
        $Selected = $Pattern.Current.Value
    } elseif ($Selector.TryGetCurrentPattern([Windows.Automation.SelectionPattern]::Pattern, [ref]$Pattern)) {
        $Items = $Pattern.Current.GetSelection()
        if ($Items.Count -ne 1) { return $false }
        $Selected = $Items[0].Current.Name
    } else { return $false }
    if ($Selected -cne $CaseName) { return $false }
    # A failed Host can dismiss the curtain too. Require the live conversation
    # editor, not the panel's draft placeholder or a search box elsewhere.
    $Frame = $Root.FindFirst($Scope, [Windows.Automation.PropertyCondition]::new($Name, '循迹会话'))
    if ($null -eq $Frame) {
        # A window too narrow to dock the Agent starts with it folded behind its edge tab (dock.js), and a folded
        # panel is not in this tree. Open it as the user would, then require the same live editor.
        $Tab = $Root.FindFirst($Scope, [Windows.Automation.AndCondition]::new(
            [Windows.Automation.PropertyCondition]::new($Name, '展开 Agent'),
            [Windows.Automation.PropertyCondition]::new($Type, [Windows.Automation.ControlType]::Button)))
        $Press = $null
        if ($null -ne $Tab -and -not $Tab.Current.IsOffscreen -and $Tab.Current.IsEnabled -and
            $Tab.TryGetCurrentPattern([Windows.Automation.InvokePattern]::Pattern, [ref]$Press)) { $Press.Invoke() }
        return $false
    }
    $Edit = $Frame.FindFirst($Scope, [Windows.Automation.PropertyCondition]::new($Type, [Windows.Automation.ControlType]::Edit))
    if ($null -eq $Edit -or $Edit.Current.IsOffscreen -or -not $Edit.Current.IsEnabled -or
        -not $Edit.Current.IsKeyboardFocusable) { return $false }
    $Selector.SetFocus()
    return $Selector.Current.HasKeyboardFocus -and $null -eq $Root.FindFirst($Scope, $Curtain)
}

function Get-UpdatedBackend([int]$OwnerId, [string]$InstallRoot) {
    $Path = (Join-Path $InstallRoot 'resources/backend/funds-trace-backend.exe').Replace('\','\\').Replace("'","\'")
    Get-CimInstance Win32_Process -Filter "ParentProcessId=$OwnerId AND ExecutablePath='$Path'" -Property ProcessId -ErrorAction Stop
}

function Wait-UpdatedWorkspace($Main, [string]$InstallRoot, [string]$UserRoot, [string]$CaseId, [string]$CaseName) {
    Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
    [void]$Main.Handle
    $Window = $Main.MainWindowHandle
    $Deadline = [DateTime]::UtcNow.AddSeconds(600)
    do {
        $Main.Refresh()
        if ($Main.HasExited -or $Main.SessionId -ne [Diagnostics.Process]::GetCurrentProcess().SessionId -or
            $Main.Path -ine (Join-Path $InstallRoot 'FundsTrace.exe') -or $Window -eq [IntPtr]::Zero -or
            $Main.MainWindowHandle -ne $Window -or $Main.MainWindowTitle -cne '循迹 FundsTrace') {
            throw 'Updated workspace process or window changed.'
        }
        try {
            $Ready = $Main.Responding -and (Test-UpdatedWorkbench $Window $Main.Id $CaseName)
        } catch [Windows.Automation.ElementNotAvailableException] { $Ready = $false }
        if ($Ready) {
            $Saved = Get-Content -Raw -LiteralPath (Join-Path $UserRoot 'preferences.json') | ConvertFrom-Json
            if ($Saved.fund_case -isnot [string] -or $Saved.fund_case -cne $CaseId) { throw 'Unexpected saved case.' }
            $Owned = @(Get-UpdatedBackend $Main.Id $InstallRoot)
            if ($Owned.Count -ne 1) { throw 'Updated backend not uniquely bound.' }
            $Backend = [Diagnostics.Process]::GetProcessById($Owned[0].ProcessId)
            [void]$Backend.Handle
            $Main.Refresh()
            if ($Backend.HasExited -or $Backend.StartTime -lt $Main.StartTime -or $Backend.SessionId -ne $Main.SessionId -or
                $Backend.Path -ine (Join-Path $InstallRoot 'resources/backend/funds-trace-backend.exe') -or
                $Main.HasExited -or $Main.MainWindowHandle -ne $Window) { throw 'Updated launch changed.' }
            return $Backend
        }
        Start-Sleep -Milliseconds 250
    } while ([DateTime]::UtcNow -lt $Deadline)
    throw 'Updated workspace did not become usable.'
}

function Assert-UpdatedExit($Main, $Backend, [string]$InstallRoot) {
    if (-not $Main.HasExited -or $Main.ExitCode -ne 0) { throw 'Updated client exit failed.' }
    if (-not $Backend.WaitForExit(15000) -or $Backend.ExitCode -ne 0 -or
        @(Get-UpdatedBackend $Main.Id $InstallRoot).Count -ne 0) { throw 'Updated backend release failed.' }
}
