# Read-only inventory of what fills the system disk: top-level folders (profile and C:\), size, newest write,
# file count and the three most common extensions. Names and numbers only, no file contents.
$Roots = @($env:USERPROFILE, $env:LOCALAPPDATA, $env:APPDATA, 'C:\')
$Seen = @{}
$Rows = foreach ($Root in $Roots) {
  foreach ($D in Get-ChildItem -LiteralPath $Root -Directory -Force -ErrorAction SilentlyContinue) {
    if ($Seen[$D.FullName] -or $D.FullName -in @('C:\Windows', 'C:\Users', 'C:\Program Files', 'C:\Program Files (x86)', 'C:\ProgramData', "$env:USERPROFILE\AppData")) { continue }
    $Seen[$D.FullName] = 1
    $F = @(Get-ChildItem -LiteralPath $D.FullName -Recurse -File -Force -ErrorAction SilentlyContinue)
    $Size = ($F | Measure-Object Length -Sum).Sum
    if ($Size -lt 300MB) { continue }
    [pscustomobject]@{ GiB = [math]::Round($Size / 1GB, 1); Newest = ($F | Sort-Object LastWriteTime | Select-Object -Last 1).LastWriteTime.ToString('yyyy-MM-dd')
      Files = $F.Count; Ext = (($F | Group-Object Extension | Sort-Object Count -Descending | Select-Object -First 3 | % { $_.Name + ':' + $_.Count }) -join ' ')
      Path = $D.FullName }
  }
}
$Rows | Sort-Object GiB -Descending | Format-Table GiB, Newest, Files, Ext, Path -AutoSize | Out-String -Width 220
"free GiB: " + [math]::Round((Get-PSDrive C).Free / 1GB, 1)
