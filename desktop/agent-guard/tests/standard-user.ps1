# Runs attack.mjs as a new standard user on a disposable GitHub runner.
$ErrorActionPreference = 'Stop'
if ($env:GITHUB_ACTIONS -cne 'true') { throw 'GitHub Actions only: this makes a local account.' }
$Stage = 'C:\guard-test'
[void](New-Item -ItemType Directory -Force $Stage)
Copy-Item desktop/agent-guard/tests/*.mjs, desktop/harness/workbench/data-guard.mjs $Stage
Copy-Item desktop/agent-guard/target/release/agent-guard.exe $Stage
Copy-Item -Recurse desktop/harness/runtime/node_modules $Stage/node_modules
$Node = (Get-Command node).Source
$Text = 'Aa1!' + [Convert]::ToBase64String([Security.Cryptography.RandomNumberGenerator]::GetBytes(24))
$Password = ConvertTo-SecureString $Text -AsPlainText -Force
$User = New-LocalUser -Name 'guardtest' -Password $Password -AccountNeverExpires
Add-LocalGroupMember -SID S-1-5-32-545 -Member $User
icacls $Stage /grant "guardtest:(OI)(CI)M" /q | Out-Null
@"
`$env:USERPROFILE=[Environment]::GetFolderPath('UserProfile'); `$env:APPDATA=[Environment]::GetFolderPath('ApplicationData')
`$env:LOCALAPPDATA=Join-Path `$env:USERPROFILE 'AppData\Local'; `$env:TEMP=Join-Path `$env:LOCALAPPDATA 'Temp'; `$env:TMP=`$env:TEMP
[void](New-Item -ItemType Directory -Force `$env:TEMP)
whoami /groups
& '$Node' $Stage\attack.mjs $Stage\agent-guard.exe $Stage\data-guard.mjs 2 $Stage\node_modules\@deepseek-ai\dsh-sandbox-windows-acl\lib\runner.js
"exit `$LASTEXITCODE"
"@ | Set-Content -Encoding utf8BOM $Stage\run.ps1
$Credential = [Management.Automation.PSCredential]::new("$env:COMPUTERNAME\guardtest", $Password)
$Process = Start-Process powershell.exe -Credential $Credential -LoadUserProfile -WorkingDirectory $Stage -PassThru -Wait `
  -ArgumentList '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "$Stage\run.ps1" -RedirectStandardOutput $Stage\out.txt -RedirectStandardError $Stage\err.txt
Get-Content $Stage\out.txt, $Stage\err.txt
Remove-LocalUser guardtest
if ((Get-Content $Stage\out.txt | Select-Object -Last 1) -ne 'exit 0') { exit 1 }
