# Run the port for a while, screenshot its window at intervals, then stop it.
#   powershell -File run_and_shoot.ps1 [-Seconds 90] [-Shots 3]
param([int]$Seconds = 90, [int]$Shots = 3, [string]$OutDir = "")
. "$PSScriptRoot\lbpk_paths.ps1"   # $LbpkBuild, $Rpcs3Dir (LBPK_BUILD_DIR / RPCS3_DIR)
if (-not $OutDir) { $OutDir = Join-Path $LbpkBuild 'shots' }
$ErrorActionPreference = "Stop"
New-Item -ItemType Directory -Force $OutDir | Out-Null
Add-Type -AssemblyName System.Drawing
Add-Type @"
using System; using System.Runtime.InteropServices;
public static class W {
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L, T, R, B; }
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern bool PrintWindow(IntPtr h, IntPtr dc, uint f);
  [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
}
"@
[W]::SetProcessDPIAware() | Out-Null

$env:PS3_VFS_ROOT  = "$LbpkBuild\vfs"
$env:PS3_HDD1_ROOT = "$LbpkBuild\vfs\cache"
$env:PS3_DEV_FLASH = "$Rpcs3Dir\dev_flash"
$p = Start-Process -FilePath "$LbpkBuild\build\LBPKRecomp.exe" -ArgumentList "$LbpkBuild\EBOOT.elf" `
     -WorkingDirectory "$LbpkBuild" -PassThru `
     -RedirectStandardOutput "$LbpkBuild\run.out.log" -RedirectStandardError "$LbpkBuild\run.err.log"

$step = [Math]::Max(1, [int]($Seconds / $Shots))
for ($i = 1; $i -le $Shots; $i++) {
  Start-Sleep -Seconds $step
  if ($p.HasExited) { "process exited early, code $($p.ExitCode) at ~$($i*$step)s"; break }
  $p.Refresh(); $h = $p.MainWindowHandle
  if ($h -eq [IntPtr]::Zero) { "t=$($i*$step)s: no window yet"; continue }
  $r = New-Object W+RECT; [W]::GetWindowRect($h, [ref]$r) | Out-Null
  $w = $r.R - $r.L; $hh = $r.B - $r.T
  $bmp = New-Object System.Drawing.Bitmap $w, $hh
  $g = [System.Drawing.Graphics]::FromImage($bmp); $dc = $g.GetHdc()
  [W]::PrintWindow($h, $dc, 2) | Out-Null; $g.ReleaseHdc($dc); $g.Dispose()
  $f = Join-Path $OutDir ("shot_{0:D2}_{1}s.png" -f $i, ($i*$step)); $bmp.Save($f); $bmp.Dispose()
  "t=$($i*$step)s: saved $f ($w x $hh)"
}
if (-not $p.HasExited) { Stop-Process -Id $p.Id -Force; "stopped after $Seconds s (still running, no crash)" }
