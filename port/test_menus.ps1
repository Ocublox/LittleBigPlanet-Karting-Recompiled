# Drive the Settings/Tools menu by message, for testing:
# opens Key Bindings + Graphics, exports .glb and .gltf, screenshots everything.
param([int]$WaitBoot = 20, [string]$OutDir = "")
. "$PSScriptRoot\lbpk_paths.ps1"   # $LbpkBuild, $Rpcs3Dir (LBPK_BUILD_DIR / RPCS3_DIR)
if (-not $OutDir) { $OutDir = Join-Path $LbpkBuild 'shots_menu' }
$ErrorActionPreference = "Stop"
New-Item -ItemType Directory -Force $OutDir | Out-Null
Add-Type -AssemblyName System.Drawing
Add-Type @"
using System; using System.Runtime.InteropServices; using System.Text;
public static class W {
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L, T, R, B; }
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern bool PrintWindow(IntPtr h, IntPtr dc, uint f);
  [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
  [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr h, uint m, IntPtr w, IntPtr l);
  [DllImport("user32.dll", CharSet=CharSet.Ansi)] public static extern IntPtr FindWindow(string c, IntPtr t);
  [DllImport("user32.dll", CharSet=CharSet.Ansi)] public static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
}
"@
[W]::SetProcessDPIAware() | Out-Null
function Shot([IntPtr]$h, [string]$name) {
  $r = New-Object W+RECT; [W]::GetWindowRect($h, [ref]$r) | Out-Null
  $bmp = New-Object System.Drawing.Bitmap ($r.R - $r.L), ($r.B - $r.T)
  $g = [System.Drawing.Graphics]::FromImage($bmp); $dc = $g.GetHdc()
  [W]::PrintWindow($h, $dc, 2) | Out-Null; $g.ReleaseHdc($dc); $g.Dispose()
  $bmp.Save((Join-Path $OutDir $name)); $bmp.Dispose()
}
function Title([IntPtr]$h) { $sb = New-Object System.Text.StringBuilder 512; [W]::GetWindowText($h, $sb, 512) | Out-Null; $sb.ToString() }

$env:PS3_VFS_ROOT  = "$LbpkBuild\vfs"
$env:PS3_HDD1_ROOT = "$LbpkBuild\vfs\cache"
$env:PS3_DEV_FLASH = "$Rpcs3Dir\dev_flash"
$p = Start-Process -FilePath "$LbpkBuild\build\LBPKRecomp.exe" -ArgumentList "$LbpkBuild\EBOOT.elf" `
     -WorkingDirectory "$LbpkBuild" -PassThru `
     -RedirectStandardOutput "$LbpkBuild\run.out.log" -RedirectStandardError "$LbpkBuild\run.err.log"
Start-Sleep -Seconds $WaitBoot
$p.Refresh(); $h = $p.MainWindowHandle
"game title: $(Title $h)"
Shot $h "01_game_with_menu.png"
$WM_COMMAND = 0x0111
[W]::PostMessage($h, $WM_COMMAND, [IntPtr]41004, [IntPtr]0) | Out-Null   # Export .glb
Start-Sleep -Seconds 4
[W]::PostMessage($h, $WM_COMMAND, [IntPtr]41003, [IntPtr]0) | Out-Null   # Export .gltf
Start-Sleep -Seconds 4
[W]::PostMessage($h, $WM_COMMAND, [IntPtr]41001, [IntPtr]0) | Out-Null   # Key Bindings
[W]::PostMessage($h, $WM_COMMAND, [IntPtr]41002, [IntPtr]0) | Out-Null   # Graphics
Start-Sleep -Seconds 2
$k = [W]::FindWindow("lbpk_keys", [IntPtr]::Zero); $gw = [W]::FindWindow("lbpk_gfx", [IntPtr]::Zero)
if ($k -ne [IntPtr]::Zero) { Shot $k "02_key_bindings.png"; "key bindings window: ok" } else { "key bindings window: NOT FOUND" }
if ($gw -ne [IntPtr]::Zero) { Shot $gw "03_graphics.png"; "graphics window: ok" } else { "graphics window: NOT FOUND" }
Start-Sleep -Seconds 2
"game title after export: $(Title $h)"
if (-not $p.HasExited) { Stop-Process -Id $p.Id -Force; "stopped" } else { "exited early: $($p.ExitCode)" }
