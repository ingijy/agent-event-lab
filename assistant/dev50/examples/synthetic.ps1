# No paths, camera or desktop. Draw one of two synthetic boards in memory.
param([Parameter(Mandatory)][ValidateSet('SOUTH','NORTH')][string]$Gate)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Drawing
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrResult,Windows.Foundation,ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder,Windows.Foundation,ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.SoftwareBitmap,Windows.Foundation,ContentType=WindowsRuntime]
$lang = [Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages |
    Where-Object { $_.LanguageTag -eq 'zh-Hans-CN' } | Select-Object -First 1
if (!$lang) { exit 3 }
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
if (!$engine) { exit 3 }
$await = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
} | Select-Object -First 1
function Read-BoardOperation($op, [type]$type) {
    $await.MakeGenericMethod($type).Invoke($null, @($op)).GetAwaiter().GetResult()
}

$png = [IO.MemoryStream]::new()
$canvas = [Drawing.Bitmap]::new(640, 302)
$draw = [Drawing.Graphics]::FromImage($canvas)
$font = [Drawing.Font]::new('Arial', 52, [Drawing.FontStyle]::Bold, [Drawing.GraphicsUnit]::Pixel)
try {
    $draw.Clear([Drawing.Color]::White)
    $lines = @('OPEN DAY', "$Gate GATE", 'REV 08')
    for ($i=0; $i -lt 3; $i++) {
        $draw.DrawString($lines[$i], $font, [Drawing.Brushes]::Black, 42, (24 + 92*$i))
    }
    $canvas.Save($png, [Drawing.Imaging.ImageFormat]::Png)
} finally { $font.Dispose(); $draw.Dispose(); $canvas.Dispose() }

$png.Position = 0
$stream = [System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($png)
try {
    $decoder = Read-BoardOperation ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $image = Read-BoardOperation ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
    try {
        $ocr = Read-BoardOperation ($engine.RecognizeAsync($image)) ([Windows.Media.Ocr.OcrResult])
        @{language=$lang.LanguageTag; text=$ocr.Text; png=[Convert]::ToBase64String($png.ToArray())} | ConvertTo-Json -Compress
    } finally { $image.Dispose() }
} finally { $stream.Dispose(); $png.Dispose() }
