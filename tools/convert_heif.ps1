# Decode a HEIF/HEIC image with the Windows built-in WIC decoder and export JPEG.
# Requires the "HEIF Image Extensions" package (usually preinstalled on Win10/11).
param(
    [Parameter(Mandatory = $true)][string]$InPath,
    [Parameter(Mandatory = $true)][string]$OutPath,
    [int]$MaxWidth = 1920,
    [int]$Quality = 82
)

Add-Type -AssemblyName PresentationCore | Out-Null

$inFull = (Resolve-Path $InPath).Path
$uri = New-Object System.Uri($inFull)

try {
    $decoder = [System.Windows.Media.Imaging.BitmapDecoder]::Create($uri, 'None', 'OnLoad')
} catch {
    Write-Output "DECODE_FAILED: $($_.Exception.Message)"
    exit 2
}

$frame = $decoder.Frames[0]
Write-Output ("SOURCE_SIZE: {0}x{1}" -f $frame.PixelWidth, $frame.PixelHeight)

$scale = 1.0
if ($frame.PixelWidth -gt $MaxWidth) {
    $scale = [double]$MaxWidth / $frame.PixelWidth
}
$w = [int][math]::Round($frame.PixelWidth * $scale)
$h = [int][math]::Round($frame.PixelHeight * $scale)

$target = New-Object System.Windows.Media.Imaging.TransformedBitmap
$target.BeginInit()
$target.Source = $frame
$target.Transform = New-Object System.Windows.Media.ScaleTransform($scale, $scale)
$target.EndInit()

$encoder = New-Object System.Windows.Media.Imaging.JpegBitmapEncoder
$encoder.QualityLevel = $Quality
$encoder.Frames.Add([System.Windows.Media.Imaging.BitmapFrame]::Create($target))

$fs = [System.IO.File]::Open($OutPath, [System.IO.FileMode]::Create)
try {
    $encoder.Save($fs)
} finally {
    $fs.Close()
}

$outInfo = Get-Item $OutPath
Write-Output ("OUTPUT: {0}  {1}x{2}  {3:N0} KB" -f $outInfo.FullName, $w, $h, ($outInfo.Length / 1KB))
