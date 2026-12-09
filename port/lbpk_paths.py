"""Where things live, for the port's Python tools. Nothing machine-specific is
hard-coded in the repo: set these environment variables to match your setup.

  LBPK_BUILD_DIR  the work folder: EBOOT.elf, the lifted code (recompiled/,
                  spu/), the VFS (vfs/), the build output (build/) and the
                  exports (export/). Default: a folder named LBPKBuild next to
                  this repository.
  RPCS3_DIR       an RPCS3 install that has the game (dev_hdd0) and the
                  firmware (dev_flash). Default: C:\\Program Files\\RPCS3.
"""
import os

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = os.path.join(REPO, "port")
BUILD = os.environ.get("LBPK_BUILD_DIR") or os.path.join(os.path.dirname(REPO), "LBPKBuild")
RPCS3 = os.environ.get("RPCS3_DIR") or r"C:\Program Files\RPCS3"
GAME_DATA = os.path.join(RPCS3, "dev_hdd0", "game", "NPUA80848", "USRDIR", "DATA")


def build(*parts):
    """A path inside the work folder."""
    return os.path.join(BUILD, *parts)
