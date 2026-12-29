# Windows PowerShell only. One packaged synthetic fixture, no capture or input path.
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
Import-Module -Name (Join-Path $PSHOME 'Modules\Microsoft.PowerShell.Utility\Microsoft.PowerShell.Utility.psd1')
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.SoftwareBitmap, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrResult, Windows.Foundation, ContentType=WindowsRuntime]
$awaitMethod = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
} | Select-Object -First 1
function Receive-BoardOperation($operation, [type]$type) {
    $task = $awaitMethod.MakeGenericMethod($type).Invoke($null, @($operation))
    $task.GetAwaiter().GetResult()
}

$lang = [Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages |
    Where-Object { $_.LanguageTag -eq 'zh-Hans-CN' } | Select-Object -First 1
if ($null -eq $lang) { [Console]::Error.WriteLine('Missing zh-Hans-CN OCR.'); exit 3 }
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
if ($null -eq $engine) { [Console]::Error.WriteLine('Local OCR unavailable.'); exit 3 }

$samples = Join-Path $PSScriptRoot 'samples'
$fixture = Join-Path $samples 'board.png'
foreach ($item in @($samples, $fixture)) {
    if ([System.IO.File]::GetAttributes($item) -band [System.IO.FileAttributes]::ReparsePoint) {
        [Console]::Error.WriteLine('Linked fixture refused.'); exit 4
    }
}
$file = [System.IO.File]::OpenRead($fixture)
try {
    # Decode from the same handle that was checked.
    $hash = (Get-FileHash -InputStream $file -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($hash -ne '4ca6c0d7a3916b951ba43b8886e96c8717f01b80ea833ba67b0f8268b6e70914') {
        [Console]::Error.WriteLine('Unknown board.png.'); exit 4
    }
    $file.Position = 0
    $stream = [System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($file)
    try {
        $decoder = Receive-BoardOperation ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bitmap = Receive-BoardOperation ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        try {
            $result = Receive-BoardOperation ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
            [ordered]@{language=$lang.LanguageTag; sha256=$hash; text=$result.Text} |
                ConvertTo-Json -Compress
        } finally {
            $bitmap.Dispose()
        }
    } finally {
        $stream.Dispose()
    }
} finally {
    $file.Dispose()
}
