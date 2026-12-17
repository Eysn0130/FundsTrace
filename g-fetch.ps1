# Candidate-only fetch for the acceptance PC: a short-lived Actions artifact link, synthetic build output only.
$ErrorActionPreference = 'Stop'
$Root = 'C:\ft-cand'; New-Item -ItemType Directory -Force $Root | Out-Null
$Url = 'https://productionresultssa4.blob.core.windows.net/actions-results/4e7ef0b1-db0b-4ce6-8afb-82160e7e4348/workflow-job-run-511b31e7-554a-5375-b47a-382fc6d9947a/artifacts/0c07a510ef3d8b5daf58a575de98bdf7d5d1d3bb40a0590272b6080b8e2e7235.zip?rscd=attachment%3B+filename%3D%22fundstrace-windows-x64-installer-only-49932401434.zip%22&rsct=application%2Fzip&se=2026-12-17T00%3A35%3A30Z&sig=uWvTYBj0eQctnsyFOGpWSlbj78YAUDpufhx9ReCPMr4%3D&ske=2026-12-17T01%3A57%3A53Z&skoid=ca7593d4-ee42-46cd-af88-8b886a2f84eb&sks=b&skt=2026-12-16T21%3A57%3A53Z&sktid=398a6654-997b-47e9-b12b-9515b896b4de&skv=2025-11-05&sp=r&spr=https&sr=b&st=2026-12-17T00%3A25%3A25Z&sv=2025-11-05'
$Zip = Join-Path $Root 'cand.zip'
$head = & curl.exe -sS -r 0-0 -D - -o NUL $Url
$size = [int64](($head | Select-String 'Content-Range: bytes 0-0/(\d+)').Matches[0].Groups[1].Value)
$n = 16; $part = [math]::Ceiling($size / $n)
$procs = 0..($n - 1) | ForEach-Object {
    $s = $_ * $part; $e = [math]::Min($size - 1, $s + $part - 1)
    Start-Process curl.exe -ArgumentList "-sS --retry 8 --retry-all-errors -r $s-$e -o `"$Zip.p$_`" `"$Url`"" -PassThru -NoNewWindow
}
$procs | Wait-Process
$out = [IO.File]::Create($Zip)
try { 0..($n - 1) | ForEach-Object { $b = [IO.File]::ReadAllBytes("$Zip.p$_"); $out.Write($b, 0, $b.Length) } } finally { $out.Close() }
0..($n - 1) | ForEach-Object { Remove-Item -LiteralPath "$Zip.p$_" -Force }
if ((Get-Item $Zip).Length -ne $size) { throw 'incomplete' }
Expand-Archive -LiteralPath $Zip -DestinationPath (Join-Path $Root 'e543de72') -Force
Remove-Item $Zip
Get-ChildItem (Join-Path $Root 'e543de72') -Recurse -File | ForEach-Object { '{0} {1} {2}' -f $_.Name, $_.Length, (Get-FileHash $_.FullName -Algorithm SHA256).Hash }
