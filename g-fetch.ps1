# Candidate-only fetch for the acceptance PC: a short-lived Actions artifact link, synthetic build output only.
$ErrorActionPreference = 'Stop'
$Root = 'C:\ft-cand'; New-Item -ItemType Directory -Force $Root | Out-Null
$Url = 'https://productionresultssa12.blob.core.windows.net/actions-results/be85ae19-6577-4fd8-a3a4-f6a3557050cc/workflow-job-run-9b249d4d-88af-5ac4-9bbc-972dfae3c68d/artifacts/76db70d030fa98662d8442a219a5c9d2c8d46dd723af68f9b48b1cc97004d4d1.zip?rscd=attachment%3B+filename%3D%22fundstrace-windows-x64-installer-only-50015664743.zip%22&rsct=application%2Fzip&se=2026-12-17T10%3A12%3A46Z&sig=5w6kx6zsf5cMWEYuA0zW3M92S2gaqiZtbr%2F8SwyoTkM%3D&ske=2026-12-17T13%3A54%3A00Z&skoid=ca7593d4-ee42-46cd-af88-8b886a2f84eb&sks=b&skt=2026-12-17T09%3A54%3A00Z&sktid=398a6654-997b-47e9-b12b-9515b896b4de&skv=2025-11-05&sp=r&spr=https&sr=b&st=2026-12-17T10%3A02%3A41Z&sv=2025-11-05'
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
Expand-Archive -LiteralPath $Zip -DestinationPath (Join-Path $Root 'main-a98dc43c') -Force
Remove-Item $Zip
Get-ChildItem (Join-Path $Root 'main-a98dc43c') -Recurse -File | ForEach-Object { '{0} {1} {2}' -f $_.Name, $_.Length, (Get-FileHash $_.FullName -Algorithm SHA256).Hash }
