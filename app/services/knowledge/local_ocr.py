"""Windows OCR on a bounded local bitmap. Read stdin, never pass document data in argv."""
from pathlib import Path
import os
import subprocess

# Windows PowerShell exposes the WinRT async operation through AsTask.
# Both the script and the language preference are fixed. The image is not a script.
_RECOGNIZE = r"""
$ErrorActionPreference='Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null=[Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
$null=[Windows.Globalization.Language, Windows.Foundation, ContentType=WindowsRuntime]
$null=[Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null=[Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null=[Windows.Media.Ocr.OcrResult, Windows.Foundation, ContentType=WindowsRuntime]
$task = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq ('IAsyncOperation' + [char]96 + '1')
} | Select-Object -First 1
function Read-Operation($op,[Type]$kind) {
    $pending=$task.MakeGenericMethod($kind).Invoke($null,@($op))
    $pending.GetAwaiter().GetResult()
}
$engine=[Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage([Windows.Globalization.Language]::new('zh-Hans-CN'))
if (-not $engine) { $engine=[Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages() }
if (-not $engine) { exit 3 }
$stream=New-Object System.IO.MemoryStream
[Console]::OpenStandardInput().CopyTo($stream)
$stream.Position=0
$inputStream=[System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($stream)
$decoder=Read-Operation ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($inputStream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bitmap=Read-Operation ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$outcome=Read-Operation ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
foreach ($line in $outcome.Lines) { [Console]::WriteLine($line.Text) }
$bitmap.Dispose()
$inputStream.Dispose()
$stream.Dispose()
"""


def recognize(png):
    if os.name != "nt":
        raise ValueError("Windows OCR unavailable")
    system = Path(os.environ["SystemRoot"])
    process = subprocess.run(
        [str(system / "System32/WindowsPowerShell/v1.0/powershell.exe"),
         "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", _RECOGNIZE],
        input=png, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=60,
        env={k: os.environ[k] for k in ("SystemRoot", "WINDIR", "TEMP", "TMP", "SystemDrive", "ProgramFiles")
             if k in os.environ}, creationflags=subprocess.CREATE_NO_WINDOW)
    result = process.stdout.decode("utf-8-sig").replace("\r\n", "\n").strip()
    if process.returncode or not result:
        raise ValueError("OCR unavailable or empty")
    return result
