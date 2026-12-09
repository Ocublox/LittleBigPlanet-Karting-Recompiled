# Boot the game, then press keys in its window and screenshot after each.
#   powershell -File test_input.ps1 [-Boot 20] [-Keys "Z,X"] [-OutDir <build>\shots_input]
param([int]$Boot = 20, [string]$Keys = "Z,X", [string]$OutDir = "")
. "$PSScriptRoot\lbpk_paths.ps1"   # $LbpkBuild, $Rpcs3Dir (LBPK_BUILD_DIR / RPCS3_DIR)
if (-not $OutDir) { $OutDir = Join-Path $LbpkBuild 'shots_input' }
$ErrorActionPreference = "Stop"
New-Item -ItemType Directory -Force $OutDir | Out-Null
Add-Type -AssemblyName System.Drawing
Add-Type @"
using System; using System.Runtime.InteropServices;
public static class W {
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L, T, R, B; }
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
  [DllImport("user32.dll")] public static extern void keybd_event(byte vk, byte scan, uint flags, UIntPtr extra);
}
"@
[W]::SetProcessDPIAware() | Out-Null
function Shot([IntPtr]$h, [string]$name) {
  $r = New-Object W+RECT; [W]::GetWindowRect($h, [ref]$r) | Out-Null
  $bmp = New-Object System.Drawing.Bitmap ($r.R - $r.L), ($r.B - $r.T)
  $g = [System.Drawing.Graphics]::FromImage($bmp); $g.CopyFromScreen($r.L, $r.T, 0, 0, $bmp.Size); $g.Dispose()
  $bmp.Save((Join-Path $OutDir $name)); $bmp.Dispose()
}
function Press([IntPtr]$h, [string]$k) {
  [W]::SetForegroundWindow($h) | Out-Null; Start-Sleep -Milliseconds 300
  $named = @{ ENTER = 0x0D; UP = 0x26; DOWN = 0x28; LEFT = 0x25; RIGHT = 0x27; ESC = 0x1B; SPACE = 0x20 }
  if ($named.ContainsKey($k.ToUpper())) { $vk = [byte]$named[$k.ToUpper()] } else { $vk = [byte][char]$k.ToUpper() }
  [W]::keybd_event($vk, 0, 0, [UIntPtr]::Zero); Start-Sleep -Milliseconds 250
  [W]::keybd_event($vk, 0, 2, [UIntPtr]::Zero)
}
$env:PS3_VFS_ROOT = "$LbpkBuild\vfs"; $env:PS3_HDD1_ROOT = "$LbpkBuild\vfs\cache"; $env:PS3_DEV_FLASH = "$Rpcs3Dir\dev_flash"
$p = Start-Process $LbpkBuild\build\LBPKRecomp.exe -ArgumentList $LbpkBuild\EBOOT.elf -WorkingDirectory $LbpkBuild -PassThru -RedirectStandardOutput $LbpkBuild\run.out.log -RedirectStandardError $LbpkBuild\run.err.log
Start-Sleep -Seconds $Boot
$p.Refresh(); $h = $p.MainWindowHandle
Shot $h "00_before.png"
$i = 1
foreach ($k in $Keys.Split(",")) {
  Press $h $k.Trim(); Start-Sleep -Seconds 4
  Shot $h ("{0:D2}_after_{1}.png" -f $i, $k.Trim()); "pressed $k"; $i++
}
if (-not $p.HasExited) { Stop-Process -Id $p.Id -Force; "stopped" } else { "exited: $($p.ExitCode)" }
