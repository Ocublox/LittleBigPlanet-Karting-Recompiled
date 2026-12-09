# Contact sheet of one rsxcap frame: the backbuffer and every render target,
# scaled into labelled tiles, saved as <frame dir>\sheet.png.
#   powershell -File rt_sheet.ps1 <build>\race1\frame_03 [-Cols 6] [-Tile 256]
param([Parameter(Mandatory)][string]$Dir, [int]$Cols = 6, [int]$Tile = 256)
. "$PSScriptRoot\lbpk_paths.ps1"   # $LbpkBuild, $Rpcs3Dir (LBPK_BUILD_DIR / RPCS3_DIR)
Add-Type -AssemblyName System.Drawing
$files = @(Get-ChildItem $Dir -Filter *.bmp | Sort-Object Name)
$rows = [Math]::Ceiling($files.Count / $Cols)
$th = [int]($Tile * 9 / 16) + 16
$sheet = New-Object Drawing.Bitmap ($Cols * $Tile), ($rows * $th)
$g = [Drawing.Graphics]::FromImage($sheet); $g.Clear([Drawing.Color]::FromArgb(40, 40, 40))
$font = New-Object Drawing.Font "Consolas", 9
for ($i = 0; $i -lt $files.Count; $i++) {
  $img = [Drawing.Image]::FromFile($files[$i].FullName)
  $x = ($i % $Cols) * $Tile; $y = [Math]::Floor($i / $Cols) * $th
  $s = [Math]::Min(($Tile - 4) / $img.Width, ($th - 20) / $img.Height)
  $g.DrawImage($img, $x + 2, $y + 16, [int]($img.Width * $s), [int]($img.Height * $s))
  $g.DrawString(("{0} {1}x{2}" -f $files[$i].BaseName, $img.Width, $img.Height), $font, [Drawing.Brushes]::White, $x + 2, $y + 1)
  $img.Dispose()
}
$g.Dispose(); $out = Join-Path $Dir "sheet.png"; $sheet.Save($out, [Drawing.Imaging.ImageFormat]::Png); $sheet.Dispose(); $out
