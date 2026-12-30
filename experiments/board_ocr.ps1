# Windows PowerShell only. Read the one tracked synthetic fixture, never a live screen.
param([ValidateRange(1,5)][int]$Count = 1)
$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$wall = [Diagnostics.Stopwatch]::StartNew()
# The parent can be PowerShell Core or Python with a different PSModulePath.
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
$fixture = Join-Path -Path $PSScriptRoot -ChildPath '..\eventlab\samples\board.png'
$lang = [Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages |
    Where-Object { $_.LanguageTag -eq "zh-Hans-CN" } | Select-Object -First 1
if ($null -eq $lang) { throw "No installed recognizer for the measured language." }
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
if ($null -eq $engine) { throw "Local OCR unavailable." }
$setup = $wall.Elapsed.TotalMilliseconds
for ($i = 0; $i -lt $Count; $i++) {
    $start = $wall.Elapsed.TotalMilliseconds
    $file = [System.IO.File]::OpenRead($fixture)
    try {
        $hash = (Get-FileHash -InputStream $file -Algorithm SHA256).Hash
        if ($hash -ne '4ca6c0d7a3916b951ba43b8886e96c8717f01b80ea833ba67b0f8268b6e70914') {
            throw "Unknown fixture."
        }
        $file.Position = 0
        $stream = [System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($file)
        $opened = $wall.Elapsed.TotalMilliseconds
        $decoder = Receive-BoardOperation ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bitmap = Receive-BoardOperation ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        try {
            $decoded = $wall.Elapsed.TotalMilliseconds
            $result = Receive-BoardOperation ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
            $finished = $wall.Elapsed.TotalMilliseconds
            [ordered]@{
                iteration=$i; language=$lang.LanguageTag; sha256=$hash.ToLowerInvariant()
                setup_ms=$setup; opened_ms=$opened-$start; decoded_ms=$decoded-$opened
                recognizer_ms=$finished-$decoded; elapsed_ms=$finished-$start
                text=$result.Text
            } | ConvertTo-Json -Compress
        } finally {
            $bitmap.Dispose()
        }
    } finally {
        $file.Dispose()
    }
}
