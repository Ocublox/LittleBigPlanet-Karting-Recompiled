# Test: rebinding through the Key Bindings window, and scene export early in boot.
param([string]$OutDir = "D:\LBPKBuild\shots_menu")
$ErrorActionPreference = "Stop"
New-Item -ItemType Directory -Force $OutDir | Out-Null
Add-Type @"
using System; using System.Runtime.InteropServices;
public static class W {
  [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr h, uint m, IntPtr w, IntPtr l);
  [DllImport("user32.dll", CharSet=CharSet.Ansi)] public static extern IntPtr FindWindow(string c, IntPtr t);
}
"@
$ini = "D:\LBPKBuild\build\lbpk_settings.ini"
Remove-Item $ini -ErrorAction SilentlyContinue
Remove-Item D:\LBPKBuild\build\exports -Recurse -ErrorAction SilentlyContinue
$env:PS3_VFS_ROOT  = "D:\LBPKBuild\vfs"
$env:PS3_HDD1_ROOT = "D:\LBPKBuild\vfs\cache"
$env:PS3_DEV_FLASH = "C:\Program Files\RPCS3\dev_flash"
$p = Start-Process -FilePath "D:\LBPKBuild\build\LBPKRecomp.exe" -ArgumentList "D:\LBPKBuild\EBOOT.elf" `
     -WorkingDirectory "D:\LBPKBuild" -PassThru `
     -RedirectStandardOutput "D:\LBPKBuild\run.out.log" -RedirectStandardError "D:\LBPKBuild\run.err.log"
$WM_COMMAND = 0x0111; $WM_KEYDOWN = 0x0100
for ($t = 2; $t -le 24; $t += 2) {
  Start-Sleep -Seconds 2
  $p.Refresh(); $h = $p.MainWindowHandle
  if ($h -ne [IntPtr]::Zero) { [W]::PostMessage($h, $WM_COMMAND, [IntPtr]41004, [IntPtr]0) | Out-Null; "t=${t}s export requested" }
}
# Rebind Cross to J through the window.
[W]::PostMessage($h, $WM_COMMAND, [IntPtr]41001, [IntPtr]0) | Out-Null
Start-Sleep -Seconds 2
$k = [W]::FindWindow("lbpk_keys", [IntPtr]::Zero)
[W]::PostMessage($k, $WM_COMMAND, [IntPtr]1004, [IntPtr]0) | Out-Null    # Cross button
Start-Sleep -Milliseconds 300
[W]::PostMessage($k, $WM_KEYDOWN, [IntPtr]0x4A, [IntPtr]0) | Out-Null   # 'J'
Start-Sleep -Seconds 1
"ini cross line: " + ((Get-Content $ini -ErrorAction SilentlyContinue) | Where-Object { $_ -like 'cross=*' })
Stop-Process -Id $p.Id -Force
