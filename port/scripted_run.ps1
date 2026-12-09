# Focus-free test run: scripted pad input (PAD_SCRIPT) plus exact backbuffer
# captures (RSX_CAP), converted to PNG. Works while you use the PC.
#   powershell -File scripted_run.ps1 [-Seconds 60] [-Pad "18:0x4000,24:0x4000"]
#                                     [-Cap "1000:20:150"] [-OutDir <build>\scripted]
# -Pad: "<second>:<mask>,..." (CROSS 0x4000, CIRCLE 0x2000, START 0x0008,
#        UP 0x0010, DOWN 0x0040, LEFT 0x0080, RIGHT 0x0020).
# -Cap: "<first frame>:<count>:<stride>" (about 60 frames per second).
# -SpamX: pulse CROSS ~6x/s the whole run (PAD_SPAM): clears logos, prompts
#         and skips the intro movie. CROSS also accelerates in a race.
# Any other env vars set before calling (FP_OUT, TEX_NOCACHE, ...) carry over.
param([int]$Seconds = 60, [string]$Pad = "", [string]$Cap = "1000:20:150",
      [string]$OutDir = "", [int]$Every = 5, [switch]$SpamX, [switch]$NoShots,
      [string]$WorkDir = "", [string]$Spam = "", [switch]$Debug,
      [string]$Log = "")
. "$PSScriptRoot\lbpk_paths.ps1"   # $LbpkBuild, $Rpcs3Dir (LBPK_BUILD_DIR / RPCS3_DIR)
if (-not $OutDir) { $OutDir = Join-Path $LbpkBuild 'scripted' }
if (-not $WorkDir) { $WorkDir = Join-Path $LbpkBuild 'testrun' }
if (-not $Log) { $Log = Join-Path $LbpkBuild 'run' }
# -Log: prefix of the game's output files (<Log>.out.log, <Log>.err.log). Give each
# tester its own so a run started right after yours cannot overwrite them.
# -Debug: launch with -debug (Tools menu, debug-only features), as port\run.cmd -debug does.
# -Spam: a PAD_SPAM value of your own, e.g. "0x4000:100000:2" (CROSS held,
#        released for 2 polls every 100000): holds the accelerator through the
#        tutorial's "Hold your accelerator" step, which pulsed CROSS never passes.
$ErrorActionPreference = "Stop"
if (Test-Path $OutDir) { Remove-Item -Recurse -Force $OutDir }
# -WorkDir: the game's working directory. Its save data lives in <WorkDir>\gamedata, so
# test runs default to <build>\testrun (a profile of their own) and never touch the
# save port\run.cmd plays with (<build>\gamedata). Delete <WorkDir>\gamedata for a
# fresh profile (first boot -> the tutorial race).
New-Item -ItemType Directory -Force $WorkDir | Out-Null
# SPU assertion halts: always keep the local store and registers (first 4 per run).
if (-not $env:SPU_HALT_DUMP) { $env:SPU_HALT_DUMP = (Join-Path $OutDir 'spu_halts') }
New-Item -ItemType Directory -Force $env:SPU_HALT_DUMP | Out-Null
New-Item -ItemType Directory -Force $OutDir | Out-Null
Add-Type -AssemblyName System.Drawing
$env:PS3_VFS_ROOT  = "$LbpkBuild\vfs"
$env:PS3_HDD1_ROOT = "$LbpkBuild\vfs\cache"
$env:PS3_DEV_FLASH = "$Rpcs3Dir\dev_flash"
$env:RSX_CAP = $Cap; $env:RSX_CAP_DIR = $OutDir
if ($Pad) { $env:PAD_SCRIPT = $Pad }
if ($Spam) { $env:PAD_SPAM = $Spam }
elseif ($SpamX) { $env:PAD_SPAM = "0x4000" } elseif (Test-Path Env:PAD_SPAM) { Remove-Item Env:PAD_SPAM }
$gameArgs = @("$LbpkBuild\EBOOT.elf"); if ($Debug) { $gameArgs += "-debug" }
$p = Start-Process -FilePath "$LbpkBuild\build\LBPKRecomp.exe" -ArgumentList $gameArgs `
     -WorkingDirectory $WorkDir -PassThru `
     -RedirectStandardOutput "$Log.out.log" -RedirectStandardError "$Log.err.log"
Add-Type @"
using System; using System.Runtime.InteropServices;
public static class W2 {
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L, T, R, B; }
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
}
"@
[W2]::SetProcessDPIAware() | Out-Null
# Window screenshots every -Every seconds as well (needs the window on screen,
# not focused).
# -NoShots: no window screenshots (they grab whatever covers the game window);
# just wait. Use RSX_CAP for the game's own frames.
if ($NoShots) { $Every = $Seconds }
for ($t = $Every; $t -le $Seconds; $t += $Every) {
  Start-Sleep -Seconds $Every
  if ($p.HasExited) { break }
  if ($NoShots) { continue }
  $p.Refresh(); $h = $p.MainWindowHandle; if ($h -eq [IntPtr]::Zero) { continue }
  $r = New-Object W2+RECT; [W2]::GetWindowRect($h, [ref]$r) | Out-Null
  $bmp = New-Object Drawing.Bitmap ($r.R - $r.L), ($r.B - $r.T)
  $g = [Drawing.Graphics]::FromImage($bmp); $g.CopyFromScreen($r.L, $r.T, 0, 0, $bmp.Size); $g.Dispose()
  $bmp.Save((Join-Path $OutDir ("win_{0:D3}s.png" -f $t)), [Drawing.Imaging.ImageFormat]::Png); $bmp.Dispose()
}
if (-not $p.HasExited) { Stop-Process -Id $p.Id -Force; "ran $Seconds s" } else { "exited early: $($p.ExitCode)" }
Get-ChildItem $OutDir -Directory | ForEach-Object {
  $bb = Join-Path $_.FullName "backbuffer.bmp"
  if (Test-Path $bb) {
    $fc = (Get-Content (Join-Path $_.FullName "manifest.txt") -TotalCount 1) -replace '^frame_count=(\d+).*','$1'
    $img = [Drawing.Image]::FromFile($bb)
    $png = Join-Path $OutDir ("{0}_f{1}.png" -f $_.Name, $fc)
    $img.Save($png, [Drawing.Imaging.ImageFormat]::Png); $img.Dispose(); $png
  }
}
