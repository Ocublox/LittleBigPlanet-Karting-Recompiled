# Where things live, for the port's PowerShell scripts (dot-source it). Nothing
# machine-specific is hard-coded in the repo; set these environment variables:
#   LBPK_BUILD_DIR  the work folder (EBOOT.elf, recompiled/, spu/, vfs/, build/,
#                   export/). Default: a folder named LBPKBuild next to this repo.
#   RPCS3_DIR       an RPCS3 install with the game and firmware.
#                   Default: C:\Program Files\RPCS3.
$LbpkPort  = $PSScriptRoot
$LbpkRepo  = Split-Path $LbpkPort -Parent
$LbpkBuild = if ($env:LBPK_BUILD_DIR) { $env:LBPK_BUILD_DIR } else { Join-Path (Split-Path $LbpkRepo -Parent) 'LBPKBuild' }
$Rpcs3Dir  = if ($env:RPCS3_DIR) { $env:RPCS3_DIR } else { 'C:\Program Files\RPCS3' }
