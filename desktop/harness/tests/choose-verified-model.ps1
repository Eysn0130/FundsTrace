# Only the disposable test app's own modal; never touch any other window.
param([int]$OwnerProcess, [string]$VerifiedFile)
$ErrorActionPreference = 'Stop'
if ($env:RUNNER_ENVIRONMENT -ne 'github-hosted' -or -not (Test-Path -LiteralPath $VerifiedFile -PathType Leaf)) { throw 'Test runner and local file required' }
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
$root = [Windows.Automation.AutomationElement]::RootElement
$process = [Windows.Automation.PropertyCondition]::new([Windows.Automation.AutomationElement]::ProcessIdProperty, $OwnerProcess)
$edit = [Windows.Automation.PropertyCondition]::new([Windows.Automation.AutomationElement]::ControlTypeProperty, [Windows.Automation.ControlType]::Edit)
$ok = [Windows.Automation.PropertyCondition]::new([Windows.Automation.AutomationElement]::AutomationIdProperty, '1')
$end = [datetime]::UtcNow.AddSeconds(50)
while ([datetime]::UtcNow -lt $end) {
  foreach ($window in $root.FindAll([Windows.Automation.TreeScope]::Children, $process)) {
    if ($window.Current.ClassName -ne '#32770' -or $window.Current.Name -ne '离线导入模型') { continue }
    if (-not $reported) { Write-Output 'FTQA owned native dialog located'; $reported = $true }
    $button = $window.FindFirst([Windows.Automation.TreeScope]::Descendants, $ok)
    if (-not $button) { continue }
    foreach ($box in $window.FindAll([Windows.Automation.TreeScope]::Descendants, $edit)) {
      if ($box.Current.AutomationId -ne '1148' -and $box.Current.Name -notmatch 'File name|文件名') { continue }
      Write-Output 'FTQA verified file field located'
      $box.GetCurrentPattern([Windows.Automation.ValuePattern]::Pattern).SetValue($VerifiedFile)
      $button.GetCurrentPattern([Windows.Automation.InvokePattern]::Pattern).Invoke()
      exit 0
    }
  }
  Start-Sleep -Milliseconds 300
}
throw 'Owned file dialog was unavailable'
