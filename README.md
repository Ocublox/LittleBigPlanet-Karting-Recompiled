## Status 
Game runs but has some graphical issues

# LBPKRecomp
Static recompilation of **LittleBigPlanet Karting** (NPUA80848, PSN) on
[ps3recomp](https://github.com/sp00nznet/ps3recomp).

**Status (2026-11-13):** the game boots through first-boot setup (TV size,
brightness), the epilepsy warning, the United Front Games logo movie and the
live-action intro, then loads the first race. **The race world now renders**
(Sackboy, the kart, the road: about 1,450 draws a frame, close to RPCS3's
~1,350; `analysis/race_world_tutorialloop.png`). It was black because the
game's content catalogue was empty, so it raced on an empty fallback track:
see "Race world was empty" below and VFS step 6. Still wrong there: the sky
and background are black, and the frame rate drops to about 2.5 FPS under the
full draw load. Before that fix the HUD drew at about 27 FPS over a black
world. The terrain does rasterise, and the whole post chain
down to the display now works (forcing the terrain magenta shows the ground,
`analysis/race_probe_terrain_magenta.png`). The intro movies and the title
card now play cleanly with the game's colour grade applied
(`analysis/title_card.png`, `analysis/movie_intro_graded.png`). The race
terrain now draws as ground (its heightfield is baked on the GPU and read
back as vertex data; see the table below). It runs for
4+ minutes with no SPU halts. This needed Sony's own `libsre` (SPURS) lifted
and loaded in place of ps3recomp's HLE SPURS (step 5 below). Audio hasn't been
checked.

![first race: the world renders (Tutorial Loop)](analysis/race_world_tutorialloop.png)
![before the fix: HUD only](analysis/first_race_hud.png)
![RPCS3 reference: the same first race](analysis/rpcs3_reference_race.png)
![intro movie (planet)](analysis/movie_planet_intro.png)
![live-action intro movie](analysis/movie_liveaction_intro.png)
![first-boot setup screen](analysis/first_ui_tv_size.png)

## Layout

| Path | What |
|------|------|
| `port/` | The game project (from ps3recomp's `templates/project`) plus scripts |
| `port/build.cmd` | Configure + build with clang-cl and Ninja |
| `port/run.cmd` | Run the game |
| `port/run_debug.bat` | Run the game with `-debug` (Tools menu: scene export / whole-scene recording, Spam X) |
| `port/run_and_shoot.ps1` | Run for N seconds, screenshot the window, stop |
| `port/test_menus.ps1`, `port/test_export.ps1` | Drive the menu by message: open the settings windows, export, rebind a key |
| `port/mark_huge_optnone.py` | Post-lift step, see below |
| `port/ps3recomp-lbpk.patch` | Our changes to ps3recomp (also applied in `tools/ps3recomp`) |
| `tools/ps3recomp/` | ps3recomp checkout (upstream `de4f090`, 2026-11-06) + the patch |
| `<build>\` | Everything large (the work folder, `LBPK_BUILD_DIR`; default a folder named LBPKBuild next to the repo): `EBOOT.elf`, `out/`, `recompiled/` (lifted PPU), `spu/` (lifted SPU), `build/`, `vfs/` |

Game files are never committed (see `.gitignore`).

**Paths.** Nothing machine-specific is hard-coded; `<build>` in this README is
the work folder. Two environment variables set where things are:

| Variable | Meaning | Default |
|----------|---------|---------|
| `LBPK_BUILD_DIR` | The work folder above | a folder named `LBPKBuild` next to this repository |
| `RPCS3_DIR` | An RPCS3 install with the game (`dev_hdd0`) and firmware (`dev_flash`) | `C:\Program Files\RPCS3` |

The scripts read them through `port/lbpk_paths.py` / `port/lbpk_paths.ps1`,
`port/build.cmd` and `port/run.cmd`. The game itself finds its work folder as
the folder above its exe (`<build>\build\LBPKRecomp.exe`). A junction named
`LBPKBuild` next to the repo pointing at an existing work folder also works;
`build.cmd` resolves it so CMake keeps one spelling of the path.

## Rebuild from nothing

Prerequisites: Python 3.12, CMake, Ninja, VS 2022 Build Tools with clang-cl and
the Windows 11 SDK, and RPCS3 with the game installed plus your own license.

1. **Decrypt** with RPCS3: *Utilities → Decrypt PS3 Binaries* on
   `dev_hdd0\game\NPUA80848\USRDIR\EBOOT.BIN`, then copy the resulting
   `EBOOT.elf` to `<build>\EBOOT.elf`.
2. **ps3recomp**: clone it into `tools/ps3recomp`, run `git apply ../../port/ps3recomp-lbpk.patch`,
   create `.venv` and `pip install -r requirements.txt`.
3. **Load + lift PPU** (run from `tools/ps3recomp`, with `py` = `.venv\Scripts\python.exe`):
   ```
   py tools/ppu_loader.py <build>/EBOOT.elf -o <build>/out
   py tools/ppu_lifter.py <build>/EBOOT.elf --functions <build>/out/EBOOT.functions.json --hle-stubs <build>/out/EBOOT.imports.json --code-end 0x115AAE4 --output <build>/recompiled
   py ../../port/mark_huge_optnone.py <build>/recompiled
   py ../../port/patch_setjmp.py <build>/recompiled
   ```
4. **Lift SPU** (25 images embedded in the EBOOT, plus the 2 Wwise SPURS job
   binaries the game loads at run time. Get those by running once with
   `SPU_DUMP_MISS=<build>\jobmods`):
   ```
   py tools/extract_spu_images.py <build>/EBOOT.elf --output <build>/spu/images
   py ../../port/register_spurs_jobs.py wrap --jobs <build>/jobmods --images <build>/spu/images
   py tools/build_spu_workloads.py --images <build>/spu/images --lifted <build>/spu --out <build>/spu/spu_workloads.c --constructor
   py ../../port/register_spurs_jobs.py register --workloads <build>/spu/spu_workloads.c
   py ../../port/register_spu_tasks.py --eboot <build>/EBOOT.elf --images <build>/spu/images --workloads <build>/spu/spu_workloads.c
   ```
   Optional, after step 5 (libsre): wrap libsre's three SPURS policy modules
   (raw SPU code it DMAs to LS 0xA00) as images *before* the
   `build_spu_workloads.py` line above, so they lift with the rest and
   `register_spu_tasks.py` registers them (IDs 30-32). They are skipped by
   default -- lifted, 30 slows the race to ~1.4 FPS and 31/32 fall out of the
   dispatch -- so this only matters for working on them:
   ```
   py -c "import sys;sys.path.insert(0,'tools');from wrap_spu_elf import wrap;b=open('<build>/libsre/libsre_image.bin','rb').read();[open('<build>/spu/images/spu_pm_libsre_%05X.elf'%o,'wb').write(wrap(b[o:o+n],base=0xA00,entry=0xA00)) for o,n in ((0x21480,8704),(0x23680,7744),(0x2A180,16000))]"
   ```
5. **Sony's libsre (SPURS), firmware LLE.** It's derived from your own
   firmware, so it stays in `<build>` and never goes in the repo.
   Decrypt `dev_flash\sys\external\libsre.sprx` with
   `rpcs3.exe --decrypt <copy of libsre.sprx>`, which writes `libsre.prx`
   beside it. Then:
   ```
   py tools/lift_prx.py <libsre.prx> --base 0x30000000 --output <build>/libsre
   # libsre's own imports -> HLE stubs ([{library,nid,stub}] from libsre_imports.json)
   py -c "import json;i=json.load(open('<build>/libsre/libsre_imports.json'));json.dump([{'library':l,'nid':n.lower(),'stub':e.lower()} for l,m in i.items() for n,e in m.items()],open('<build>/libsre/libsre_hle_stubs.json','w'))"
   py tools/ppu_lifter.py <build>/libsre/libsre_image.bin --raw --base 0x30000000 --toc 0x30039AB0 --functions <build>/libsre/libsre_functions.json --hle-stubs <build>/libsre/libsre_hle_stubs.json --symbol-prefix libsre_ --header-name libsre_recomp.h --source-name libsre_recomp.cpp --output <build>/recomp_prx
   ren <build>\recomp_prx\libsre_recomp.cpp_000.cpp libsre_recomp_000.cpp
   py ../../port/gen_prx_exports.py <build>/libsre/libsre_exports.json --prefix libsre --out <build>/recomp_prx/libsre_exports.c
   # libsre's two SPU images (the SPURS kernel among them) join the SPU lift in step 4:
   py tools/extract_spu_images.py <libsre.prx> --output <build>/libsre/spu
   copy <build>\libsre\spu\spu_000*.elf -> <build>\spu\images\libsre_spu_000*.elf, then rerun step 4
   ```
   `port/build.cmd` passes `LBPK_PRX_DIR`. `port/stubs.cpp` loads the image at
   start-up from `$LBPK_LIBSRE_IMAGE` (default
   `<build>/libsre/libsre_image.bin`). `PS3_HLE_SPURS=1` runs the old HLE
   SPURS instead.
6. **VFS**: `<build>\vfs` holds junctions `PS3_GAME`, `USRDIR` and
   `game\NPUA80848` that point into RPCS3's `dev_hdd0\game\NPUA80848`, plus empty
   `home\` and `cache\` directories. Game writes land in the real RPCS3 game folder.
   **Also** junction `game\NPUA80848_INST\USRDIR\DATA\ROM` to
   `<RPCS3>\dev_hdd0\game\NPUA80848\USRDIR\DATA\ROM`
   (`mklink /J`). The port boots the game as a disc title (no PARAM.SFO is read;
   see `port/main.cpp`), and a disc copy keeps its `$(InstallDir)` content
   catalogue (`DATA/ROM/TRACK`, `VEHICLE`, `CHARACTER`, `POD`, ...) under
   `<id>_INST`. Without this junction every catalogue listing is empty, the game
   finds no tracks, and races load an empty Dev-theme track: no scenery.
7. `port\build.cmd -j 8`, then `port\run.cmd`.

## What was needed beyond stock ps3recomp

| Problem | Fix |
|---------|-----|
| The lifter turned `.rodata` (0x115BB00+) in the R-X segment into ~11k bogus functions that called 17 never-emitted ones, so the link failed | `--code-end 0x115AAE4`, the end of the last executable section (import stubs end at 0x115A9B8) |
| clang-cl 19.1.5 crashes (access violation in the machine scheduler / register allocator) on huge lifted functions, at `/O2` and at `-O1` | Lifted chunks are built at `-O1` (`port/CMakeLists.txt`). `mark_huge_optnone.py` marks the 6 functions over 8k lines `optnone` (`func_002BA888`, `006E5184`, `00BA7890`, `00D81C3C`, `00D907C4`, `00DBC598`) |
| Black screen: the render-init thread polls GCM label 0x40 (`0x20000400`), which nothing writes before frame 1 | `cellGcmInit` starts all 256 labels at `0x1337C0D3`. `GCM_LABEL_INIT=<hex>` overrides it, and `0` restores the upstream zero fill. The value is recalled from RPCS3, not verified |
| `qTaskManager_WorkerThread` spun forever on guest address 0x10: `_cellSpursLFQueuePopBody` (NID 0x35DAE22B) and `_cellSpursLFQueuePushBody` (0x8A85674D) were unimplemented, so pop returned an empty message, which means "run task NULL" | Implemented both in `libs/spurs/cellSpurs.c` on the queue line `_cellSpursLFQueueInitialize` writes. Non-blocking pop returns `CELL_SPURS_TASK_ERROR_AGAIN` when the queue is empty |
| The LF queue push/pop updated the counters under a private lock, so they weren't atomic against the SPU tasks' GETLLAR/PUTLLC on the same line | Push/pop now run under the runtime's lock-line lock with raw stores, and notify a reserving SPU |
| **Freeze at the install movie**: the game's GPU command stream overwrote its own heap after 4 frames | `runtime/syscalls/sys_memory.c`. The game probes `0xAD00000` from container 1, frees it, then allocates a 1 MB command buffer, a `0xA700000` heap and a `0x500000` block, expecting them back to back from the probe base, which it passes to `cellGcmInit` as `ioAddress`. ps3recomp's first-fit allocator put the 1 MB block in a hole below the PPU TLS window (`0x10F00000`). The heap then started at `0x11000000`, where the command buffer lives, and RSX commands overwrote the SPU program object at `0x110020C0`. The next round's SPURS tasks got a command word (`0x00041840`) as their ELF address, were never dispatched, and `RenderThread` waited forever for their work. User allocations now start above the TLS window, and default-pool (`cid 0`) blocks are taken top-down so they can't land between a container's blocks. `PS3_USER_MEM_LOW=1` restores the old placement |
| **Stack overflow while the Lua scripts run**: guest `longjmp` didn't resume the `setjmp` frame | The game's own `setjmp` (`0xE65940`) and `longjmp` (`0xE65A64`) are lifted code. The lifted `longjmp` restores the guest registers, then "returns" to its host caller instead of resuming the frame that called `setjmp`. Lua raises every error with `longjmp` (`luaD_throw`), so after the first error during a GC string-table sweep (`0xA00C00`), the sweep loop kept running with the catching frame's registers. It freed code words as heap blocks, and the game's "bad free" trap (`twu`, a no-op when lifted) recursed forever. `port/patch_setjmp.py` (post-lift) puts a host `setjmp` in each guest `setjmp` caller's frame, keyed by the guest buffer, and makes the guest `longjmp` jump there without unwinding (`port/lbpk_setjmp.h`, `port/stubs.cpp`). `LBPK_SJ_TRACE=1` logs the jumps |
| **SPURS**: ps3recomp's HLE SPURS kept failing this game (task completion, unlifted Wwise jobs, an LF-queue layout that isn't `CellSyncLFQueue`'s, and a task-manager job whose 6 dependencies never completed) | Sony's `libsre` lifted and loaded at `0x30000000` (firmware LLE, step 5): `port/stubs.cpp` `ps3_load_prx_modules()` + `port/gen_prx_exports.py` + `LBPK_PRX_DIR` in `port/CMakeLists.txt`. Its SPURS kernel SPU image (2100 bytes, fingerprint `0x52C547B9A76CF26C`) also has to be lifted, or the kernel threads never start. Result: about 65 flips/s and the first-boot UI with working input |
| **Movies blown out / smeared** (the old "white screen"): Bink's Y plane is a 1280×720 B8 texture, and the D3D12 backend's `SCREEN_AS_TEX` rule swaps every display-sized texture for a copy of the last frame, so the movie shader read its own output | `libs/video/rsx_d3d12_backend.c`: the rule skips B8, G8B8 and DXT formats, which can't be a colour render target |
| **All SPURS kernel threads halted** after a minute or two (`hlgti r43,0` at kernel LS `0xF00`, or `0x752C` in a module, status `0x4`, code `0x1000`), and the game froze: the kernel saw a workload with state bits set but its enable bit already cleared. That's a torn 128-byte line: `GETLLAR`'s fast path copies the line without the lock while the PPU updates it field by field | `runtime/spu/spu_channels.c`: `GETLLAR` re-reads the line until two copies agree |
| **Back-face culling removed the wrong faces**: the depth pre-pass and the post-process quad never drew, so the depth buffer stayed at 1.0 and the post target `0x091FC000` was never written | `libs/video/rsx_d3d12_backend.c` `rsx_cull_key`: the game's viewport has a negative Y scale, so its window space runs top-down like D3D's and its CW is D3D's CCW. The front-face bit flips when `viewport_scale[1] < 0` (`CULL_VPFLIP=0` turns it off) |
| **Shaders compiled from the wrong program**: the game uploads fragment programs into a ring it reuses within a frame, and the backend decompiled each draw's program at end of frame, from whatever was at its address by then (`FPRING_DBG=1` shows it) | Each draw hashes its program at submit time and a copy is kept (`fpsnap_put`); the pipeline is built from that copy |
| **Every program ran with the first draw's constants**: the decompiler adopted from upstream bakes inline constants into the HLSL, but the pipeline cache keyed on the code without them | Programs are decompiled in the decompiler's buffered form, reading `fp_constants[]` from `b1`, which `vp_record_cb` already refilled per draw (`fp_k[]`, now 256 slots; the terrain program has about 100). A program with more constants falls back to literals keyed on all its bytes. `rsx_fp_extract_consts` now uses the decompiler's own slot rule (it skipped branch instructions). Keying every program on all its bytes instead caused a compile storm (1,600 PSOs, about 1 FPS) |
| **Alpha test never applied**: `b1` carried the guest's alpha test, but no shader read it | An alpha-test `discard` is appended to every guest fragment program, driven by `b1` per draw |
| **FXAA turned flat areas black**: `normalize(0)` and `0/0` gave NaN sample coordinates | `libs/video/rsx_fp_decompiler.c`: `DIV` and `NRM` follow the hardware's `0 * inf = 0` rule (as `DIVSQ` already did): a zero numerator gives 0, a zero vector normalises to 0 |
| **Render targets evicted with their only copy of the image**: 64 offscreen slots were full and eviction took the first one not used this frame. The terrain normal map `0x0C41DD00`, drawn once while loading, was gone 18 frames later | 192 slots; eviction picks the least recently used (drawn into or sampled), preferring targets nothing has rendered into. `OFFRT_LOG=1` logs creation and eviction |
| **Colour grade in false colour** (concentric bands, the intro's "video error"): the grade pass looks colours up in a 32×32×32 cube, which the GPU renders as a 32×1024 target of stacked slices, and the backend sampled it as a flat 32×32 image | A texture's dimension and depth (`SET_TEXTURE_FORMAT` bits 4-7, `CONTROL3` bits 20-31) are recorded. A volume stays 2D, slices stacked, and its samples are rewritten to `_rsx_volN(xyz)`, which blends the two nearest slices. Keyed on unit mask, depth and slice height (`dr_vol_key`). Uploaded linear volumes go up as one tall image |
| **Every other intro frame was the hidden 3D composite**: the game draws the movie into one display buffer and its post chain into the other (covered by the next movie frame before it's flipped), and both buffers were one backbuffer | Each display buffer renders into its own target, and the present copies the buffer the flip names (`DISPLAY_RT=0` restores the aliasing). Colour clears of a display buffer are frame boundaries, not records, so they don't reach those targets yet |
| **Depth surfaces evicted**: only 6 slots, and a race uses 6-7 | `MAX_OFF_DS` 16; an eviction is logged (`[OFFDS]`) |
| **Render targets sampled without the guest's channel remap** (a depth surface read as A8R8G8B8 with remap `0xAA93`, high byte first) | `rsx_remap_to_d3d_rgba`: the same crossbar uploads use (`RT_REMAP=0` turns it off) |
| **The race scene fed back black**: presents fall mid-frame here, so the grade pass samples the scene target `0x09920000` one batch after the scene was drawn, and `SCREEN_AS_TEX` swapped it for the previous (black) display | The swap skips any offscreen target a draw has ever rendered into (`OffRT.written`) |
| **Race terrain stood up as walls on the horizon / missing beside the road**: at load the game bakes the track heightfield on the GPU into a 512×512 `F_W16Z16Y16X16` target at `0x0C51DD00` (and `0x0C91DD00`), and the terrain draws (fragment program `794C820E`) then fetch that memory as their half4 vertex attribute 0. Our targets live only on the host, so they read the placeholder grid the game had filled it with | `rt_writeback_b8` also writes FP16 targets back to guest memory after each frame they were drawn into (big-endian halves, tight pitch); it only fires during load. `RTWB_LOG=1` logs each copy, `RT_WRITEBACK=0` turns it off. `4A4154D3` (the earlier suspect) is the flat ground/water plane, not the terrain |
| **Race image in false colour, different every run**: the colour-grade cube `0x0F680000` is baked once at boot from the 32×32×32 volume `0x0DD71B00`, and the submit-time texture snapshot (`tsnap_record`) copied only `w*h` texels, i.e. slice 0. The upload read the other 31 slices from past the end of the heap buffer | The snapshot holds `h * depth` rows for a volume |
| Guest main thread had the linker's default 1 MB host stack (other guest threads get 256 MB) | `/STACK:268435456` in `port/CMakeLists.txt` |
| SPU task image 11 (39,324 B) MISSed on every launch: the game patches guest pointers into its RW data segment (LS 0xC510) first, which changes the whole-image fingerprint | `runtime/spu/spu_workload.c` falls back to the executable-segment fingerprint that `build_spu_workloads.py` already registers (`<img>.text`) |

## Settings menu and scene export

The game window has a menu bar (**F10** brings it back in borderless fullscreen).

- **Settings → Key Bindings…** lists all 16 pad buttons plus both analog
  sticks. Click a button, press a key, or press Esc to clear it. A key drives
  one action at a time. The option "Left stick follows the d-pad keys" is on
  by default. Keys are ignored while a settings window is in front. These
  bindings drive the keyboard fallback, which is only used when no controller
  is connected.
- **Controllers.** Xbox-style pads work through XInput (ps3recomp's backend,
  with rumble; an Xbox Wireless Controller over Bluetooth is detected on port
  0, logged as `[cellPad] XInput controller connected on PS3 port 0`). With a
  controller on port 0 the keyboard fallback is off. PlayStation pads are read directly over HID, no Steam Input or
  DS4Windows needed: DualShock 4 (`054C:05C4`, `09CC`, wireless adapter
  `0BA0`) and DualSense / DualSense Edge (`0CE6`, `0DF2`), over USB or
  Bluetooth. Share/Create is Select, Options is Start, the PS button is
  unused. Each pad takes the first PS3 port XInput isn't using and keeps it
  while connected; pads are picked up within 2 s of being plugged in.
- **Vibration** (the PS3's two DualShock 3 motors, `cellPadSetActDirect`)
  goes to whatever pad is on the port: XInput motors for Xbox pads, and for
  DualShock 4 / DualSense over USB or Bluetooth (Bluetooth output reports
  carry a CRC-32 over 0xA2 + bytes 0-73, layouts as in Linux hid-sony /
  hid-playstation). The game sends it in races (a run logged the large motor
  at 114 easing to 102); the first requests are logged as
  `[cellPad] vibration port N: ...`. DualSense adaptive triggers and its
  haptic actuators beyond the two rumble motors aren't used (the PS3 has no
  equivalent). If Steam Input already turns the pad into an XInput
  device it would show up twice: `PAD_NO_HID=1` turns the HID path off.
  (`libs/input/cellPad.c`; not yet tested with a real Sony pad.)
- **Settings → Graphics…** has the window size (720p, 900p, 1080p, 1440p or
  borderless fullscreen), VSync, the FPS counter in the title bar, "Depth of
  field (background blur)", and two export options: the camera FOV, and
  "export every draw". Depth of field is on by default (as on the PS3);
  unticked, the game's depth-of-field pass is not drawn and the background
  stays sharp (ini key `depth_of_field=0`). The pass is recognised by its shape,
  not its shader hash, since the focus constants live inside the shader: a
  full-screen blended draw whose unit 0 is one of our depth surfaces (the
  scene depth `0x09580000`, bound as an A8R8G8B8 texture) and whose unit 1 is a
  reduced-size render target (the blurred scene `0x0F730000`, 512x288);
  `rsx_d3d12_backend.c` `dof_skip_draw`, logged once as `[DOF]`. In the
  Gardens race it matches only that pass.
- Everything applies immediately and is saved to
  `<build>\build\lbpk_settings.ini`. `$PS3_SETTINGS` overrides that path.
- **Tools -> Export track** (the Tools menu is always shown now; the
  old frame-capture exports -- Export scene as .glb / .gltf and Record whole
  scene -- are gone). During a race it captures the next frame into
  `<build>\build\exports\tracks\capture_<TRACK>` (render targets with
  alpha, DXT textures), then runs `port\trk_to_gltf.py` on the track file the
  game loaded (the last `.TRK` opened, recorded in `sys_fs_open`) with that
  capture: placed scenery, the environment, the road, terrain and water go to
  `exports\tracks\TRACK_<TRACK>\<TRACK>.GLB`. If `[export] unity_project=` is set
  in `lbpk_settings.ini`, it also runs `glb_to_unity.py` into that project.
  Both tools' output goes to `exports\tracks\export_<TRACK>.log`; the title bar
  shows progress and the result. It needs Python (`py -3`) and the models
  exported once with `port\export_models.py`. `[export] tools_dir=` overrides
  where the scripts are (default: this repo's `port` folder, set at build time).
  `LBPK_EXPORT_TRACK_FRAME=<n>` presses the button at frame *n* (tests).
- **Tools -> Unlock all** (a tick box, saved as `[cheats] unlock_all`): the
  game's own pod-menu cheat `POD_START_MENU_CHEAT_UNLOCKALL`, hidden in retail.
  Its handler (in the pod menu's message switch, `0x00952908`) only sets three
  bytes -- `0x0154D699` = 1, the flag the unlock checks test (`0x0062B5F0`), and
  `0x013A5DA9` / `0x013A7F28` = 0 -- so the port does the same from the pad poll
  (`port_settings_frame`), again whenever the flag reads back 0. The game never
  saves it, so turning it off takes effect after a restart. Not yet tried in the
  pod menus.
- **Tools -> Edit track** (being tested): opens the track being raced in Track
  Studio the way the game's smoke test does (`GoToTrackEdit` in
  `LUA/SMOKETESTBASELOCATIONFUNCTIONS`): it runs
  `Flow_SetPendingRaceSetup(<RaceSetup_TrackEdit fields>, "DATA/ROM/TRACK/<X>.TRK")`
  and `Flow_RequestDestination(eDestination.eDEST_TRACK_EDIT)` as a Lua chunk in
  the game's own Lua state, on the game thread (from the pad poll). The state is
  `*(*(*(0x0154B06C)+0xD4)+0x18)` (flow manager -> script object -> `lua_State`);
  the chunk is loaded with `0x00A1E5E8` (what `luaB_loadstring` calls:
  `(L, G(L)+752, buf, len, name)`) and run with `lua_pcall` = `0x00A07C8C`, both
  through `ppu_guest_call_ct`. Errors go to the log and the title bar.
  `LBPK_EDIT_TRACK_FRAME=<n>` presses it *n* frames after a track file opens (tests).
- **Settings -> Network...** (saved as `[network]`, applied at the next start):
  *Offline* (default), *Local* (starts a psnr server on this PC, port 36100,
  and plays through it; others on the network pick Custom with this PC's IP) or
  *Custom* (`net_server` = host[:port]). psnr (github.com/sp00nznet/psnr, MIT,
  Go, no prebuilt release) is the stand-in for PSN matchmaking that the
  toolkit's NP client (`libs/network/np_psnr.c`) talks to; *Local* runs
  `local_server` (default `<exe dir>\psnr\psnr.exe`) in a job object so it stops
  with the game. Startup calls `np_psnr_setup(NULL, server)` before the title runs.
  To build psnr: Go 1.22+ (a portable Go is in `<build>\tools\go`), then
  `go build -o <exe dir>\psnr\psnr.exe ./server` in the psnr source.
- **Settings -> Discord Rich Presence** (`[discord] rich_presence`, `client_id`):
  shows "Racing / <track>", "In the pod", "Track Studio", etc. in Discord. It
  talks to the Discord client's IPC pipe (`\\.\pipe\discord-ipc-N`: u32 opcode,
  u32 length, JSON; handshake then `SET_ACTIVITY`), no SDK. `client_id` is a
  Discord application's ID (its name is the "Playing ..." line; an art asset
  named `lbpk` becomes the large image). The location is what
  `Flow_GetLocation` (`0x00713660`) returns:
  `*(flow + 0x148 + 32 * *(flow + 0x8C8))`, `eDestination` in declared order
  (RACE = 3, POD = 4, TRACK_EDIT = 5, LOADING = 12; logged as `[discord] game
  location N`). The track is the last `.TRK` opened, its file name tidied.
- `-debug` (`port\run.cmd -debug`) still enables the development features; the
  saved Spam X option is honoured without it.

## Debugging aids added in this port

| Knob | What it does |
|------|--------------|
| `PS3_DUMP_AT=20,40` | At those seconds, print which HLE call each guest thread is inside and every guest thread's lr/r3/sp (`port/main.cpp`) |
| `PS3_DUMP_MEM=addr[:len],*addr[:len]` | Hexdump guest memory with those dumps; `*` follows the u64 stored at addr first |
| `PS3_DUMP_STACKS=1` | With those dumps, every guest thread's full call chain |
| `PS3_DUMP_REGMEM=tid:reg:len` | Hexdump memory at a guest thread's register (for per-run addresses) |
| `PS3_DUMP_FIND=tid:reg[+off]` | Every heap word equal to that register's value: who points at an object |
| `PS3_FC_STATS=1` | Every 5 s: window pumps per second and where the frame thread spends its time |
| `HLE_BT_NID=<nid>[:<r6>\|:!<r6>]` | One guest stack dump the first time that HLE call runs (optionally only when r6 equals / differs from a value) |
| `LFQ_TRACE=1` | Every SPURS LF-queue push/pop with its 16-byte payload |
| `EXPORT_DBG=1` | Scene-export frame bookkeeping |
| `PS3_REPORT_AV=1` | Report access violations like stack overflows (`[crash]` line with host tid and exe offset) |
| `port/scripted_run.ps1 -Seconds 170 -Pad "8:0x4000,14:0x4000" -Cap "7600:2:200" -Every 20` | Focus-free test run: scripted pad presses (`PAD_SCRIPT`, seconds from the first pad poll; CROSS `0x4000`, START `0x0008`), window screenshots every N s, and exact `RSX_CAP` frame captures converted to PNG. Use this instead of `test_input.ps1`, whose `keybd_event` presses are lost whenever the window loses focus |
| `port/rt_sheet.ps1 <rsxcap frame dir>` | Contact sheet of a captured frame's backbuffer and every render target (`sheet.png`) |
| `RSX_CAP_TEX=1` (with `RSX_CAP`) | Also write each linear B8/ARGB8 texture's guest bytes as `.raw` next to the frame |
| rsxcap `manifest.txt` `zs=` line | Per draw: packed depth/stencil key, stencil ref, depth surface, depth-only flag, cull |
| `FP_OUT=<hlsl expr>` [`FP_OUT_HASH=<hash>[,...]`] | Replace fragment programs' final colour, e.g. `float4(1,0,1,1)` (does it rasterise?) or `rsx_tex[0].Sample(rsx_samp[0], input.position.xy / float2(1280,720))` (pass a pass's input through). `FP_OUT2`/`FP_OUT_HASH2` and `FP_OUT3`/`FP_OUT_HASH3` are two more independent slots. Select programs by code hash (`fph=` in the manifest); addresses move. `FP_OUT_FP=<hex>` still matches an address |
| rsxcap manifest `fph=` / `atest=` | Per draw: fragment-program code hash and alpha-test state (`enable<<16`, `func<<8`, `ref`) |
| `FP_DUMP_DIR=<dir>` | Every compiled fragment program as `fp_<hash>.hlsl` (before the alpha test and `FP_OUT` edits); shadow-compare variants as `fp_<hash>_s<key>.hlsl` |
| `VS_DUMP_DIR=<dir>` | Every compiled vertex program as `vs_<slot>_<hash>.hlsl` (`vs=` in the manifest is the slot) |
| `CB_DUMP_VS=<slot>` or `all` [`CB_DUMP_AFTER=<frame>`] | Vertex constants and viewport of draws using that vertex program, to `<RSX_CAP_DIR>/cb_vs<slot>_<n>.txt` |
| `FPRING_DBG=1` | Log draws whose fragment program changed between submit and end of frame |
| `RSX_DBG_VTX=<hex tex0>` | (existing) now prints all six vertices of a quad with full precision |
| rsxcap manifest | Now lists all 16 texture units (with `CUBE`), the raw surface offset per draw (`surf=`, which tells the two display buffers apart), and saves every target that holds an image, not only those drawn this frame |
| `OFFRT_LOG=1` | Offscreen render-target creation and eviction |
| `port/scripted_run.ps1 -SpamX` / `PAD_SPAM=<mask>[:<on>:<off>]` / Tools > "Spam X (skip intros)" (with `-debug`) | Pulse CROSS about 6 times a second (held 4 polls, released 6): skips the intro movies and loading prompts, so the first race is up in about 90 s instead of 3 minutes. The menu item is saved in the settings file (`[debug] spam_cross`). CROSS also accelerates, so the kart drives in pulses |
| `CMASK_FORCE_HASH=<hash>` | Force colour writes on for those fragment programs (with `FP_OUT`, shows where a depth-only pass lands) |
| `VP_ATTRS=1 VP_ATTRS_FP=<fp> VP_ATTRS_VTX=1` | A draw's vertex layout, its first decoded vertices (attributes 0 and 8) and `c264..c267` (now also on the indexed paths) |
| `VS_DUMP_DIR` | Now also writes each program's raw NV40 words (`// iNN d0 d1 d2 d3`) |
| `REPORT_LOG=1` | Histogram of `GET_REPORT` types |
| `port/rrc_parse.py <capture.rrc> [v] [h]` | Decode an RPCS3 RSX capture (gunzip the `.rrc.gz` first): per-draw list (target, fragment program, primitive, count, vertex format) and a method histogram, for diffing against `RSX_CAP` |
| `FS_READ_ALL=1 FS_READ_PATH=1` | (ps3recomp) every file read with its path; tally per file to see what streams |
| `FS_READ_STACK=<path substring>` | Guest call chain of the first 12 reads from matching files (who streams them) |
| `PERF=1` | (ps3recomp) every 20 frames: FPS, render_frame vs guest time, texture/PSO cost and pipeline-cache misses |
| `D3D12_DRED=1` | Device Removed Extended Data: on a device removal, the reason, the in-flight command list's breadcrumbs, the page-fault allocation, and the last 64 texture uploads |
| `PSOMISS2=1` | Each pipeline-cache miss: the key fields that differ from the cached entry with the same code (or "new" code, with hoistability and constant count) |
| `TEX_UP_SKIP=1` | No guest texture uploads (bisecting) |
| `HOST_PROF=<start s>:<seconds>:<file>` | Windows sampling profiler (`port/main.cpp`); `py port/prof_report.py <file>` names the hot functions per thread from `build/LBPKRecomp.map` |
| `SPU_GET_LOG=1` | Each distinct large SPU GET (image, LS address, source EA, first 16 bytes): where streamed code lands |
| `PS3_DUMP_AT=<s>` | Now also lists the lv2 syscall each guest thread is blocked in, with r3..r5 (e.g. `syscall 85 r3=0x6` = `sys_event_flag_wait` on flag 6) |
| `EVTFLAG_WATCH=<id>` | Every `sys_event_flag_set`/`wait` on that flag, with thread and lr (the normal logs are rate-limited) |
| `SPU_FLAGSET_LOG=1` | Every SPU-side event-flag set (SPURS task exit); failures and SPU `send_event` EBUSY/ENOTCONN are always logged |
| `HOST_PROF` stack scan | The profile file also gets a heuristic host stack per thread (`K` lines); `prof_report.py <file> --stacks` prints them |
| `SPU_TASK_REGIONS=0` | Run the embedded SPU tasks interpreted (lifted is the default since 2026-11-15; `SPU_TASK_REGION_ONLY=` / `_SKIP=` take image ids) |
| `SPU_HALT_BRANCHES=1` / `SPU_REGWATCH=<reg>` | At an SPU halt assertion in the interpreter: that thread's last 256 taken branches, and the last 32 values written to one register with their PCs |
| `PPU_WRING=1` | Ring of PPU stores of 8-mod-16 game-heap pointers; dumped for the watched register's value at an SPU halt (who linked the bad pointer) |
| `LLE_STACKARGS=none` / `=<nid>,...` | Turn off (or limit) the copy of stack arguments 9+ into the moved frame of libsre calls |
| `RSX_CAP_SECONDS=<s>` / `RSX_CAP_MINDRAWS=<n>` | Start the `RSX_CAP` frame count only after s seconds / at the first frame with n+ draws (a race frame: `RSX_CAP_SECONDS=150` with `-Cap 1:1:1`) |
| `port/scripted_run.ps1 -NoShots` | No window screenshots (they capture whatever covers the game window); use `RSX_CAP` for the game's own frames |
| `ROP_B8_MODE=0/1/2` | B8/G8B8 render-target channel remap: off / all channels / RGB with alpha kept at 1 (default) |
| `VP_ATTRS_FPH=<fph>` | `VP_ATTRS` for the draws of one fragment program by code hash (with `VP_ATTRS_VTX=1`, `VP_ATTRS_DUMP=<attr>:<n>`) |
| `DEPTH_OFF_HASH=<fph>[,...]` | Depth test off for those fragment programs only |
| `port/rrc_blend.py <capture.rrc> [surface hex ...]` | Blend/colour-mask/shader-control state per colour surface in an RPCS3 RSX capture (what the real game set) |
| `FPK_HASH=<fph>` | Every fragment constant of that program's first 3 draws, as the shader receives them |
| `SIGNED_BLEND=0` | Map the RSX signed blend equations to a plain add (the old behaviour) |
| `RT_SNAP=<rt hex>@<fph hex>[,...]` (+ `RT_SNAP_SECONDS=<s>`) | Copy that render target to `RSX_CAP_DIR/snap_<rt>_<fph>.bmp` just before the first draw of that fragment program (a mid-frame view; prints the mean RGB) |
| `RSX_CAP_VC=<first>[:<n>]` | Manifest also lists each draw's vertex constants c<first>..c<first+n-1> (default 4) as uploaded |
| `RT_DRAWLOG=<rt hex>` | Log every draw into that render target, any frame (first 400): scissor, viewport, vertex count, shader, alpha test, first textures. For targets built once at load |
| `RSX_CAP_VTX=1` | Manifest lists the first two uploaded vertices (all non-zero attributes) of each display-buffer draw (the UI) |
| `TEX_NO_RT=<hex>[,...]` | Sample those addresses from guest memory even where one of our render targets sits (bisecting) |
| `RSX_SCISSOR=0` | Ignore the guest scissor (it is now intersected with the viewport) |
| `SHADOW_TEX=0` | Old behaviour for depth-format textures: drop the bind (no shadow-map comparison) |
| `TEX_SUBMIT_SNAP=0` | Read UI-pass textures from guest memory at render time instead of the copy taken at submit |
| `TEXSUB_DBG=1` | Report draws whose unit-0 texture bytes changed between submit and render (slow: hashes every bind) |
| `RT_ZERODBG=1` | Report draws resolved to the display although surface A is not a display buffer |
| `OFFRT_MULTI=0` | One render-target resource per guest offset (old behaviour), instead of one per size |
| `SPU_REJOIN_EVERY=1` | The SPU interpreter looks for lifted code on every step, not only after jumps |
| `scripted_run.ps1 -Debug` | Launch the game with `-debug` |
| `SHADER_COMPILE_LOG=1` | Runtime vertex/fragment D3DCompile counts every 5 s |
| `PS3_FC_STATS=1` | Frame thread time per stage (process_fifo, present, idle) every 5 s |
| `SPU_LLAR_BACKOFF=0` | No back-off on unchanged GETLLAR re-reads |
| `SPU_UNLIFTED_HIGH_STOP=1` | Old behaviour: end an SPU that branches into unlifted high LS |
| `SPU_TASK_REGION_SKIP=` (empty) | Lift the libsre policy modules (interpreted by default; lifted, boots freeze more often) |
| `D3D12_SKIP_PRESENT=1` | Render every frame but never call Present (benchmarks with the monitor asleep) |
| `SPU_IDLE_WAIT=0` | Idle SPU GETLLAR pollers spin/yield again instead of sleeping until a coherent write |
| `COH_HIST=1` | Every 4M coherent PPU stores: rate and the top lines (`*` = line has a lwarx mark) |
| `WRITE_TRAP=<hex guest addr>[,<n>[,<delay s>]]` | Make that guest page (64 KB, see `WRITE_TRAP_PAGE`) read-only (after the delay) and log the first n writes to it from any host thread (RIP as an image RVA), re-arming after each |
| `GUEST_DUMP=<s>,<file>` | At that second, write all committed guest memory as `{u32 addr, u32 len, bytes}` records |
| `TRAP_READS=1` | With `WRITE_TRAP`: make the page no-access so reads fault (and are logged) too; logs the module and thread of each hit. Our own render thread is skipped (`TRAP_OWN=1` keeps it) |
| `WRITE_TRAP_PAGE=<bytes>` | Trap granularity (default 65536; 4096 isolates one texture) |
| `RT_WRITEBACK=0` | Don't read B8 render targets back into guest memory / flush before NV0039 copies and fences |
| `RTWB_LOG=1` | Log each B8 read-back (target, size, non-zero bytes, frame) |
| `GCM_NV0039=0` / `NV0039_DBG=1` | Disable / log NV0039 memory-to-memory copies (subchannel 1) |
| `SHADOW_REFQ=1\|2` | Experiment: quantize the depth-compare reference to 24 bits (round / floor) |
| `DEPTH_LIVE_FRAMES=<n>` / `DEPTH_LIVE_LOG=1` | Frames a depth surface stays usable as a texture after its last pass (default 4) / log live vs dropped binds |
| `RSX_CAP_TEX=1` | Capture also writes each linear B8 / A8R8G8B8 texture's guest bytes (now all 16 units) |
| `RT_SNAP_ALPHA=1` | `RT_SNAP` writes the alpha lane as grey |
| `SPU_LS_SNAP=<hex page>,<file>` | Write the whole local store the first time interpreted code runs in that 1 KB page |
| `D3D12_FPS_CAP=<hz>` | With `D3D12_VSYNC=0`, pace presents to that rate on the CPU (unattended runs: a sleeping monitor throttles vsync to ~6 FPS) |
| `PPU_RESV_LINE_MARK=1` | A `stwcx.` marks its line so plain stores cancel other PPU reservations on it |
| `FC_FAST_POLL_AFTER=<flips>` | Keep the old frame-clock sleep until that many flips |
| `PAD_KB_MERGE=0` | Keyboard drives port 0 only when no controller is connected (old rule) |
| `VTEX=0` | Compile vertex programs without vertex textures (every `TXL` reads 0) |
| `PTS_DBG=1` | Log draws reaching the fixed-function vertex fallback (`read_rsx_vertex`) |
| `FC_FAST_POLL=0` | Frame clock idles with the old flat `Sleep(4)` instead of chasing `put` |
| `SRV_CACHE=0` | Recreate every draw's 16 SRV descriptors each frame (no per-slot cache) |
| `VTX_PLAN=0` / `VTX_PLAN_CHECK=1` | Per-attribute vertex fetch again / run both and count differences |
| `PERF=1` `gpuwait` / `present` | Time render_frame waits on the GPU, and Present + next-frame fence |
| `[TEXSLOTS]` (stderr, always on) | The per-batch texture pool (1024) ran out; that texture was not uploaded |
| `scripted_run.ps1 -Spam "<mask>:<on>:<off>"` | A `PAD_SPAM` of your own, e.g. `"0x4000:3000:3"` holds the accelerator through the tutorial's "Hold your accelerator" step, which pulsed ✕ (`-SpamX`) never passes |
| `scripted_run.ps1 -WorkDir <build>\testpod` | A copy of the user's save (pod, menus) for tests; never point `-WorkDir` at `<build>` itself |
| `port/scripted_run.ps1 -WorkDir <dir>` | Game working directory, default `<build>\testrun`: test runs keep their own save (`<dir>\gamedata`) and never touch the one `port\run.cmd` plays with. Delete `<dir>\gamedata` for a first-boot profile (straight into the tutorial race). SPU halt dumps are on by default (`<OutDir>\spu_halts`) |
| `VS_PRECISE=1` | Compile vertex programs with `precise` temporaries (position invariance between passes) |
| `SCENE_RECORD=<start s>:<seconds>` | Whole-scene recording without the menu (Tools > Record whole scene). The start time counts from the first rendered frame, not from launch. The CPU vertex interpreter is slow, so 90 s of racing gives roughly 15 recorded frames |
| `SCENE_VP_BASE=<n>` | Whole-scene recording: read the world→clip matrix from c&lt;n&gt;..c&lt;n+3&gt; of every draw. Default: scan c256..c296 of each draw for a camera matrix (perspective z≈w rows, unit-length w row, and the camera position in c281 maps to clip ≈ 0); draws without one reuse the nearest carrier draw in the same frame. The old default c296..c299 holds unrelated parameters, which put ~250 of 1,500 meshes at 1e19+ units. Vertices behind the camera are kept, and a mesh is exported once it is seen at the same world position (within 0.35 units) in two different frames |
| `SCENE_REC_DBG=1` / `SCENE_REC_DUMP=<file>` | Whole-scene recording diagnostics (per-draw log / vertex-constant dump). Very slow |
| `DS_CONV_BOUND=0` | Skip refreshing a depth buffer's sampled colour copy while it is still the bound depth target (old behaviour; the copy then lags one pass) |
| `FRONT_COPY=0` / `RT_READ_COLOR=1` | Flicker fixes off: present the scanout buffer at frame end instead of copying it at the flip / populate fresh RGBA8 render targets from guest memory |
| `PS3_CRASH_DIR` | Where an unhandled crash writes its minidump (default `<build>\crashes`); `port/run.cmd` also logs every launch to `<build>\logs` |
| SPU diff test on Windows | RPCS3 source cloned outside the repo (it's GPL; never commit it or anything built from it). With VS BuildTools clang 19, two local edits to that clone are needed: in `rpcs3/util/types.hpp` wrap the `union __m128; union __m128i; struct __m128d;` forward declarations in `#ifndef __clang__`, and in `rpcs3/util/asm.hpp` give clang `_div128`/`_udiv128` (via `__int128`); also `git submodule update --init --depth 1 3rdparty/asmjit/asmjit`. Then follow `runtime/spu/tests/build_diff_test.sh` (clang, `-ffp-model=strict -msse4.1 -mavx2 -mfma`) |
| `SPU_HALT_DUMP=<dir>` | At an SPU `halt` (assert) in the interpreter: whole LS (`halt_<pc>_<n>.ls`) and all GPRs (`.txt`), first 4 |
| `PAD_TRACE=1` | Log every 2000th `cellPadGetData` call (port, init state) |

ps3recomp's own `PPU_WWATCH=<addr>`, `PPU_WWATCH_LEN`, `PPU_WWATCH_MAX` (guest
write watch) and `PS3_NULL_READ_STACK=1` were the tools that found the freeze.
stdout is unbuffered in this port, so a killed run keeps its last lines.

## Exporting models for Unity

Every model in the game's model packs can be exported offline (no emulation)
with ennuo's UFG tools (https://github.com/ennuo/ufg, MIT), then dropped into
a Unity project as .gltf files with shared textures:

1. Tools, outside the repo: `git clone https://github.com/ennuo/ufg <build>\ufg`,
   then build with Maven (`mvn -DskipTests package`; a portable Maven 3.9.9 is in
   `<build>\tools`). Needs Java 17+.
2. `py port\export_models.py` exports all 79 model packs (themes, roads,
   environments, karts, characters, decorations, FX) to
   `<build>\export\models\<PACK>\<MODEL>.GLB`, about 10,000 models with
   their textures embedded (95% textured; `--only <substr>` for one pack). It
   passes each pack the texture packs in its folder, subfolders
   (`TEXTURES\RESLO` for karts/characters) and parent (environment `PANOn`),
   plus the global/common/race theme packs.
3. `py port\glb_to_unity.py <unity project> <PACK> [<PACK> ...]` writes
   `Assets\LBPK\Models\<PACK>\<MODEL>.gltf` + `.bin` and moves textures into
   one shared, de-duplicated `Assets\LBPK\Textures\<sha1>.png` (the road pack
   is 228 MB of images but 59 MB of distinct ones). It also fixes two things
   ufg leaves out: POSITION accessor `min`/`max` (glTFast rejects meshes without
   them: `MeshBoundsMissing`) and the up axis (the game is Z-up; a root node
   rotated -90 degrees about X makes it Y-up). LOD copies are skipped unless
   `--lods`.
4. Unity needs glTFast: `"com.unity.cloud.gltfast": "6.14.1"` in
   `Packages/manifest.json` (the last version that supports 2021.3/2022.3;
   6.21 needs Unity 6). Models import as prefabs with glTF PBR materials.

Verified in a throwaway project (`<build>\unityverify`, Unity
2022.3.22f1, batch mode): 635 Gardens + road models import with no glTFast
report items, and a rendered preview shows them upright and textured. Scale is
the game's units (a garden gnome is about 9.5 tall).

Whole tracks: a `.TRK` (QCMP-compressed; ufg's decompressor unpacks it) holds
the track splines (`TrackDefinitionV7`), the placed objects, terrain and
painted-scenery ("spray") data; the game generates the road and terrain
meshes from them at load. `py port\trk_to_gltf.py <TRACK.TRK>` rebuilds the
placed scenery exactly: objects (chunk `0x9B4B3EA8`: position, scale, yaw)
-> transform nodes (`0x40836EF7`, local matrix) -> scene models
(`0xA0EA6E2E`) -> model IDs in any model pack, checked against the world
matrices the running game builds. It writes one glTF scene
(`<build>\export\tracks\TRACK_<NAME>\<NAME>.GLB`, models instanced, Track
Studio's invisible logic gadgets left out unless `--all`), which
`glb_to_unity.py <project> TRACK_<NAME> --src <build>\export\tracks`
imports like a pack. Tutorial Loop: 409 placed models (45 distinct), 644
gadgets skipped, 217 references to 5 model IDs found in no pack. Not yet
rebuilt from the file alone: the terrain shape. The track stores Track Studio
sculpt brushes (chunk `0x642A8D6F`: brush type, position, size, half-float stroke
points; type names in `LOC/EN/TRK_EDIT.BIN` -- Peak, Circle Sculpt, Buttes, ...,
and `Terrain Material N` fills) whose kernels are not decoded. The game bakes them
at load into the 512x512 A8R8G8B8 target `0x0C41DD00`: alpha = height (ground
~189, 2 world units per step, fitted against its own normal map), RGB = normal
map, pixel (x, y) = world (2x - 512, 2y - 512). Given that map
(`TRACK_<NAME>/terrain_src/height_argb512.bin`) and the 4096x512 DXT1 material
atlas (`atlas_dxt1_4096x512.bin`, 8 tiles), the tool builds a 257x257 height grid
textured with the fill material's tile. For Tutorial Loop both came from the
user's RPCS3 capture (`race_capture.rrc` blocks `0x0C41DD00`, `0x058DEB80`).
For any track, capture them from this port: drive into the track's race with
`RSX_CAP_ARGB=1` (render targets also saved as raw `rt_<off>.argb`, alpha
kept) and `RSX_CAP_TEX=2` (DXT textures saved too) set for `scripted_run.ps1
-Cap <race frame>:1:1`, then `py trk_to_gltf.py <TRACK.TRK> --capture
<capture>\frame_00`; it finds a terrain draw (512x512 A8R8G8B8 target + 4096x512
DXT1 atlas on one draw) and copies both into `terrain_src` for later runs. The road is generated like the game does: `TRACK_DEFINITION`
(after the 0x40 header: i16 flags, i16 theme, i32 n, then 5 cubic Hermite
splines of 256 positions + 256 tangents; 0 centreline, 1/2 road edges, 3/4
outer edges) is walked by arc length, and the road pack's `RD_<style>_MID_01`
deck (X -10..10 across, Y 0..20 along) and `RO_<style>_MID_01` shoulder (X
-17..-10, mirrored for the right side) are bent onto it. The style comes from
the road parts the track's sections reference (IDs in
`WORLD/TRACKSTUDIO2/ROADS/PARTS.BIN`; Tutorial Loop:
`Track_Edge_BlackboardSidewalk01` -> `BLACKBOARD`, the dark road with white
lines RPCS3 shows), else from the main theme; `--road-style` overrides.
Start/end pieces, bridges and splits are not placed yet (Tutorial Loop is a
closed loop and needs none).

Environment: the track places only the base piece of its backdrop
(`ENV_GARDEN_PANO1`); `ENVIRONMENT/ENV_<X>/PANO<n>/SCENECHUNKS.BIN` defines
the rest as a prefab (one 232-byte transform node per part: root model ID at
+0x4C, part model ID at +0x9C, local matrix at +0xA8), so the sky dome, trees,
fence, grass, brick border, buildings, power lines and single props are added
at the base's placement (collision meshes `*_CL` skipped). Water: a
translucent sheet at `--water-level` (default -2) over the terrain area, shown
where the terrain dips (Tutorial Loop's pond); untextured BLEND materials
become transparent Standard materials in Unity. Not exported: 38 model IDs
(217 references in Tutorial Loop) that exist in no game file -- the game
builds those meshes at run time.

All 111 track files build (2026-11-20; `<build>\export\alltracks\summary.txt`):
58 have a road, 12 road styles. Fixes found that way: the spline count at
+0x44 is a u16 (the high half is a flag 0-2) and battle arenas have none; the
part name's number picks the road variant (`Track_Edge_SkySidewalk02` ->
`RD_SKY_MID_02`); a style without that piece falls back to the first
`*_MID_0n` that exists (SPACE has no `RO_SPACE_MID_01`); a model not in its
pack folder is looked up by name in every exported pack (environment PANO
packs export under other folder names). Terrain still needs a capture per
track (Tools > Export track does that during its race). Fixes after a Blender import (2026-11-20): object rotations are full
quaternions stored (z, x, y, w) -- checked against the world matrices the game
builds for 300+ tilted objects; reading only the yaw left a third of all
objects (signs, fallen cones, rocks) turned wrong. The right shoulder was
mapped with a negated piece coordinate and landed across the road (thin
strips). The GLB now carries its own Z-up -> Y-up root (`LBPK_ZupToYup`), so it
opens upright in Blender; `glb_to_unity.py` sees it and adds none. The water
sheet sits under the lowest ground within 30 units of the road (the road
groove showed a thin band of water). Prefabs from THEMES scene files are
expanded too (cows get their heads, tails and eyes; clouds their strings);
occluder (`*_OC`), collision and LOD parts are skipped, and parts an object
already places itself are not added twice.

The pod: `py trk_to_gltf.py ...\ROM\POD\POD_0000023F.TRK` (or Tools -> Export
track in the pod menu) exports the attic environment (desk, paints, sketches,
sky dome), the hanging stars, the frontend pod prefab and, inside it, the
creation-station interior from `WORLD/CREATIONSTATION/SCENERY.BIN` (named
transforms: walls, windows, ceiling, controller, strings, floor, backdrop, and
placers for the planet and moons, filled with `POD_PLANET_LEVEL_0` /
`POD_MOON_LEVEL_0`). Models in plain `MODELS.BIN` packs are indexed too.

Custom (player-built) objects (2026-11-20): Track Studio shapes -- the start
arch, signs, creatures, cardboard tufts -- are in no model pack. The game builds
them at load from outline records (chunk `0xBFF687E0` whose word at +0x48 is a
material part, not `0x7372F1A1` ground paint) and names the result
`PolygonOp.<shape id, lowercase hex, no leading zeros>_Model` (`%x`: shape
`0557EFA4` is `PolygonOp.557efa4_Model`); the model ID the scene models
reference is `qStringHashUpper32` of that name (MSB-first CRC-32, init ~0, no
final xor, upper-cased). Record words from +0x40: w1 ID, w2 material part
(hash of e.g. `LBP_CARD_Basic01`), w5 depth, w6/w7 bevel depth/width, w8
texture size (u16, 0x200 = 2.0), w18 loop count, then per loop a u32 point
count, 12 header bytes and the x,y pairs. `trk_to_gltf.py` extrudes each outline
from z = 0 to the depth (loops nested even-odd, so holes work), bevels the
edges, and uses the part's face and trim materials -- `THEMES/PARTS.BIN` lists
per part the face sample model (key `D9E3C3D4`, e.g. `CARD_BASIC01`) and the
trim model (key `F80E660D`, e.g. `TRIM_CARDBOARDEDGE01`), whose textures are
already exported. `LBP_BASIC_SeeThrough01` (invisible blockers) is left out
unless `--seethrough`; `--no-custom` drops all shapes. Face texture scale is an
estimate (4 x texture size units per repeat): the game's shape draws carry no
UVs (they are generated in the vertex shader), and a capture of the shader
constants for them has not been made yet (`RSX_CAP_VTX=2 RSX_CAP_VC=0:468`).

Joined objects: anything bolted together (null motors, hinges, pistons: the start
arch, multi-piece decorations) stores its rotation relative to the object it is
attached to, while positions stay world space. Chunk `0x85F3F461` is one link,
child ID at +0x40, parent ID at +0x48; world rotation = own x parent's world
rotation -- except across a HINGEMOTOR / PISTONMOTOR / ROTATEMOTOR or its
MOTOR_CONNECTOR01: those are joint axes, not parent frames, so the chain stops
there (checked in the race dump: all 42 piston-driven parts not swinging on a
string match; the pond's ducks stand upright; Garden Grip's pop-up cut-outs face
the road as in a race frame). With that, every visible object
of Tutorial Loop matches the matrices in a memory dump of the running race (the
arch beam had been turned 104 degrees along the road).

Motors as animation: gadget settings are (set ID, key hash, f32) triples in chunk
`0xE8539505` (u32 count at +0x40, triples from +0x48); a gadget's set ID is its
scene model's ID. HINGEMOTOR: Angle, Time, Pause; PISTONMOTOR: Distance, Time,
Pause; ROTATEMOTOR: Speed; InputAction 1 = always running, 2 = waits for a
switch (left still unless `--animate-triggered`). A motor moves everything
linked below it (motor -> MOTOR_CONNECTOR01 -> parts). Hinges turn about the
motor's local Z and swing +-Angle around the rest pose (21 of 24 hinged parts in
the race dump keep their distance along local Z, their live angles lie within
+-Angle); the piston axis (local Z) and the rotate speed scale (36 deg/s per
unit) are assumptions. Each motor becomes a pivot node `MOTOR_<id>_<kind>` with
an animated child holding its parts (motors on motors nest), all in one glTF
animation `LBPK_Motors` whose length is the longest cycle (every other cycle is
repeated and stretched slightly so the clip loops). Tutorial Loop: 33 hinges, 13
pistons, 1 rotator; 3513 motors over 91 tracks. The Unity builder copies the
clip to a looping `<TRACK>_motors.anim`, makes `<TRACK>_motors.controller` and
puts an Animator on the track prefab. `--no-anim` turns it off. Hinge and
piston moves are eased (smoothstep: they start and stop gently, and a hinge's
-Angle -> +Angle swing is one move, so it does not slow down at the rest pose),
baked at 30 keys per second; rotators stay at constant speed. `--no-smooth`
gives the old constant-speed keys.

Road sections (2026-11-20): the section table after the splines has one section
per spline segment (Tutorial Loop: 30 control points, 29 sections; offset =
segment x 20). Each has a surface entry (flag 0x2000, 0x80 bridge) and a left /
right edge (flag bit 0x8, bit 0 = side; 0x800 / 0x1000 a per-side option not yet
understood). Part IDs are `qStringHashUpper32` of the part names in
`ROADS/PARTS.BIN` (`Track_Surface_GardenRoad`, `Track_Edge_Runoff`,
`Track_Edge_GardenBridge`, ...), and each part record names its pieces by model
ID: `*_MID_*`, `*_START_*` (Y 10..20) and `*_END_*` (Y 0..10). Pieces now go one
per segment (stretched by arc length), with the section's own parts: where a part
changes, the old one's END and the new one's START share that section. Bridges
come from `ROADS_BRIDGES` (`RUNOFF_*` rails). Every track with a road is one
closed loop.

Edge fence: the game strings 10-unit `FNC_RACE01` rails along both sides of the
road wherever the edge is a sidewalk or runoff (not Empty, not a bridge); the
track file never names it (a race memory dump holds ~200 instances against the
9 the track places). It runs along the shoulder's outer edge (outer splines 4 /
3), as in a Garden Grip race frame. `--edge-fence NAME|none`,
`--edge-fence-offset` (further out, standing on the terrain).

Terrain heights: the baked map's scale and zero differ per track; they are
fitted to the road, which lies on the ground (z = k x alpha + c over the spline
points, bridges and jumps dropped as outliers). Garden Grip fits 0.497 units per
step; where the road is too flat to tell (Tutorial Loop) the slope is 0.5 and
only the offset is fitted. The earlier fixed 2 units per step made Garden Grip's
raised infield a 34-unit plateau over the road. Checkpoint portals
(`RACE_PORTAL01*`, glowing green, not drawn in a race) are left out with the
other gadgets.

Water level: the track's world settings (chunk `0xA88103BF`: lighting, fog,
terrain bounds) hold it at +0xB0 (Tutorial Loop -2.92, Airships -15, Speedy
Boat -23.5); the export uses it (the rocks of Tutorial Loop's pond now sit at the
waterline). `--water-level` overrides; `--water-below-road` brings back the old
lowering under the ground beside the road.

Still open: the white ducks of Tutorial Loop's pond come out as plain cardboard
(`LBP_CARD_Basic01`): neither the shape record nor the object carries a colour
and no material tweaker is near them.

Ground materials (done 2026-11-20): each `Terrain Material N` record (chunk
`0x642A8D6F`, its ID at +0x74) owns world-space polygons -- chunks `0xBFF687E0`
with type `0x7372F1A1` at +0x48, the owner ID at +0x44, a point count at +0x8C
and x,y float pairs from +0x9C. They are filled in file order onto a 1-unit
grid; unpainted ground is material 0; material N is atlas tile N mod 8 (what
the game's index maps and terrain shader use). The terrain mesh gets one
primitive per material. Tutorial Loop: material 7 inside the painted outline
around the track (29%), 0 outside. `--matmap-png <file>` writes the map as a
picture (DinoFight, Airships and Egg Arena show their designed layouts).
Other `0xBFF687E0` records are object footprints (owner = a placed object,
points in its local space). Material borders are hard edges for now.

## Not checked yet

- **Race terrain (fixed, 2026-11-18; see the heightfield and colour-grade rows
  in "What was needed beyond stock ps3recomp").** The notes below are the
  earlier investigation; their premise that `4A4154D3` is the terrain was
  wrong. In the race the ground beside the road
  is black where RPCS3 shows sand, banks and scenery. Found so far:
  - The terrain is fragment program `4A4154D3` (vertex slot 39), drawn at the
    start of each batch into the scene target `0x09920000`, depth LEQUAL with
    no writes against the pre-pass depth (`10114D3E`, 782 depth-only draws).
  - Its vertex data is a flat grid (-2048..2048 in 102.4 steps, z = 0 in guest
    memory) and the vertex program uses that z as the height, so flat ground
    is what the game submits; no vertex texture fetch is involved (no `TXL` in
    any race vertex program), and nothing on the PPU or SPU reads the terrain
    render targets back (`PPU_RWATCH`, `SPU_DMA_RANGE`), and the game issues no
    `NV0039` copies, so a Write-Color-Buffers style write-back is not it.
  - With its depth test off (`DEPTH_OFF_HASH=4A4154D3`) it covers everything
    below the horizon, but flat dark grey-green, not sand: two problems, the
    depth test fails where it should pass, and its shading is wrong (the old
    note below: this program's output is black or near black).
  - `precise` vertex shaders (`VS_PRECISE=1`) did not change the depth result.
  - Fixed on the way: B8 / G8B8 render targets (the terrain paint layers at
    `0x0AFDDD00`.., the 2048x2048 B8 mask at `0x0CB1DD00`) now get RPCS3's
    channel remap: draws write `col.bbbb` (`col.bgbg`), the write mask follows
    the guest's blue (green) bit, and clears store the clear colour's blue.
    It is correct per RPCS3 but did not visibly change the race.
  - Narrowed further: the terrain isn't in the depth pre-pass (no pre-pass
    draw has its vertex counts), the scene depth is cleared to 1.0, and the
    pixels beside the road are not black but very dark green (5,8,5), the
    terrain itself (32,32,27 with its depth test off). The whole race is lit
    far too dark (road centre ~50,60,70 where RPCS3 shows bright sand and
    road), so this is lighting, not missing geometry. The frame is a deferred
    renderer: depth pre-pass -> normals/data targets (`0x08AB8000`,
    `0x08E50000`) -> light volumes accumulated into `0x08720000` (pairs of
    `230F2B1B` stencil-mark + `B2B25CCC` light draws) -> colour pass (`op1017`
    on, reads those) -> terrain last (`4A4154D3`, LEQUAL, no writes).
    `0x08720000` is cleared again late in the batch, so the end-of-frame
    capture can't show what the colour pass read from it.
  - Mid-frame snapshots (`RT_SNAP`): the light targets `0x08720000`,
    `0x08AB8000`, `0x08E50000` are a 3-way MRT written by the light volumes
    (`230F2B1B` stencil + `B2B25CCC`, which really exports three different
    registers h0/h4/h6). Before the lights they hold the 0.498 clear; at the
    colour pass they hold three similar but distinct images (means R
    0.035/0.026/0.018, G ~0.15, B ~0.49). So the light pass runs and the MRT
    path works; the buffers are not empty.
  - r/h register aliasing (RPCS3's RegisterDependencyPass; ours keeps r[] and
    h[] separate): 6 of 86 race programs read a register only written through
    the other precision, but only as extra MRT outputs that have no target
    bound, so it is not what darkens the frame. Worth implementing anyway.
  - **Fixed: the dark lighting was the RSX's signed blend equation.** The
    light volumes blend with `0xF006` (ADD_SIGNED; `port/rrc_blend.py` on the
    user's RPCS3 capture shows it), which ignores the factors and adds the
    8-bit output as a SIGNED byte: dst + s8(src)/255, 0.5 being zero light.
    We mapped it to a plain ONE/ZERO add, so every light overwrote the light
    buffer (R 0.03 / G 0.15 where 0.5 is zero: strongly negative light). Now
    `rsx_blend_key` tags 0xF006/0xF005 and the draw is issued twice: once
    adding max(s,0), once subtracting max(-s,0) (exact, since per channel one
    part is zero; RPCS3 does it with programmable blending). The light buffer
    went to (0.54, 0.53, 0.49) and the scene before grading from ~0.05 to
    (0.26, 0.20, 0.16). `SIGNED_BLEND=0` restores the old mapping.
  - After that fix: Sackboy, kart and the Track Studio backdrop curtains are
    lit, but the ground is still dark, the backdrop shows only in some frames,
    and the theme scenery RPCS3 shows (arch, trees) is still not visible.
  - **2026-11-14 later: the dark ground / missing scenery is a game state,
    not (only) a rendering bug.** Timelines (`RSX_CAP_MINDRAWS=1 RSX_CAP=1:10:60`
    with `RSX_CAP_SECONDS=100`) show that after "Loading DLC" the game sits on
    a dark "stage": the kart on the bare FIRSTDRIVE road, kerbs and edge lines
    but no centre dashes, a Track Studio curtain as backdrop, black sky. It
    stays there for minutes with or without X presses. In one run out of ~8
    the game moved on (fade-in) to the real track: light-grey road with centre
    dashes, kerbs, the red mushroom signs RPCS3 shows. So the theme
    (THEGARDENS / ENV_GARDEN) content and lighting are what is missing. The
    theme packs are opened and streamed in the stuck runs too
    (`FS_READ_ALL=1 FS_READ_PATH=1`: 76 reads of THEGARDENSMODELPACKSTREAMING).
  - **The "stage" is the first-drive tutorial's intro, not the menu.** (An
    earlier guess said menu.) Not a deadlock: the main thread's flag-6 waits
    (`EVTFLAG_WATCH=6`) are the per-frame task handshake. Our run loads the
    race HUD (`GAMEHUD.GFX`, `HUDRADAR.GFX`, `TUTORIALPROGRESSOVERLAY.GFX`,
    `GAMEHUD_SUBTITLE.GFX`) and none of the pod files RPCS3 loads
    (`PODROOT.GFX`, `PODCOMPUTER.GFX`, ...): with no save, the game goes from
    the intro movie straight into the TUTORIALLOOP race; the user's RPCS3
    save goes to the pod. X spam never leaves the intro. START presses do:
    one run showed the kart driving the road with centre dashes, and with
    START every 3 s the pause overlay appears.
  - Race HUD: no UI draws at all after FXAA in race frames (not submitted).
    Pause menu: ~28 Scaleform draws (stencil mask `6DB3FFC9` with
    ALWAYS/REPLACE 1, content EQUAL 1, which works); the geometry is there
    (`FP_OUT` silhouette: title panel, buttons, divider) but it outputs alpha
    0. In `E2C07661` the cxform multiplier alpha is 1 and the add is 0, and
    `tc1.x` is 1, so the zero is `lerp(col0.wzyx, tex0, tc1.y).a`: the
    texture or vertex-colour alpha. Not narrowed further yet.
  - **Fixed (2026-11-15): SPU render task assertions -> SPURS abort, and with
    it the missing race scenery.** With START presses, within minutes 4-5
    SPURS5 SPU threads stopped on `heqi` assertions (`0x06A1C`, `0x073F0`,
    `0x0752C`) in EBOOT `spu_0011` (offset 0x13EF200, the SPU render-list
    builder: `mVramAllocatorStream`, `cbLocalTransformStream`, ...), then
    libsre's handler asserted ("handler.c line 198 unexpected value 0x0")
    and SPURS aborted. Each check is "this EA is 16-byte aligned" before a
    DMA. `SPU_HALT_BRANCHES=1 SPU_REGWATCH=<reg>` (new) showed the task
    walking a circular list in main memory until it hit the list's head
    (embedded at +8 in its owner, so 8-mod-16) -- it had gone round the list
    twice: its end-of-walk node had been unlinked under it. `PPU_WRING=1`
    (new) named the PPU writers (`func_006CAA98` self-links the heads,
    `func_006CBB1C` inserts). So the PPU edits the scene lists while the SPU
    still walks them: on hardware the task is long done by then; interpreted
    it ran ~10x slower. Fix: run the task lifted. The embedded tasks' lifted
    code was opt-in because it stalled the boot; the cause was ps3recomp's
    HLE intercept of the taskset syscall entry (LS 0xA70): a task running as
    its own lifted image failed the "is 0xA70 lifted for this image" test,
    got the HLE (syscall number from r3 = 0 = exit) and every SPU stopped.
    The intercept now also requires that nothing is loaded at 0xA70
    (`spu_channels.c`), and the task regions are ON by default
    (`register_spu_tasks.py`; `SPU_TASK_REGIONS=0` turns them off). Result:
    no halts or aborts in three 330 s runs with the crash pattern, the race
    starts and shows the Gardens scenery (trees, sackfolk crowd, fences,
    water, signs, backdrop), and the pause menu ("Karting Lessons", Replay /
    Resume / Skip) renders -- its "alpha 0" was a fade-in crawling at the old
    speed. Still ~2.9 FPS in the race: the interpreted code is now libsre's
    own SPU images (image 3, LS 0x0C00-0x2400: kernel and policy modules) and
    LS 0x11400/0x11C00 on the Wwise SPURS (`HOST_PROF`, `SPU_INTERP_STATS`).
  - **FPS (2026-11-15): the race now runs at ~20 FPS (16-25, `PERF=1`), up
    from ~2.5.** That is the game's own SPU tasks lifted (above), measured
    over a whole race segment with the Gardens scenery and tutorial HUD on
    screen; an earlier 2.9 reading was from the intro. libsre's three SPURS
    policy modules (LS 0xA00, from libsre 0x30021480 / 0x30023680 /
    0x3002A180) can now be lifted as images 30-32 (`port/register_spu_tasks.py`
    registers `spu_pm_libsre_*`), but they stay interpreted by default: 30
    runs yet drops the race to ~1.4 FPS (its SPUs spend their time in
    `spu_lockline_lock`), 31 and 32 make an SPU fall out of its dispatch
    (`status=0x1` at LS 0x1C50 / 0x18000). `SPU_TASK_REGION_SKIP=` (empty)
    turns them on for work on this. Wwise's SPURS (`UFGSpurs1`) is still ~90%
    interpreted.
  - **FPS follow-ups (2026-11-15):** benchmark = `PERF=1`, mean of the last
    60 reports of a 290 s scripted run (X to 200 s, START every 20 s after).
    Defaults: 35.9 FPS mean (4-60); with policy module 30 lifted 19.3, so it
    stays off. Three CPU-side costs cut: the texture-binding prepass scanned
    every earlier draw for each sampled texture (now only display-sized
    ones; that step went from 0.39 s to 0.12-0.26 s per 20 frames); the
    interpreter's "is there lifted code here" check missed on every
    interpreted instruction and redid the full lookup (misses are now cached
    too; `SPU_DCACHE_NEG=0` turns that off); and every PPU thread start
    re-registered its reused context for reservation breaking, filling the
    list to 128 with repeats (now once per context; main-thread time in
    `ppu_resv_break_line` 18% -> 8%, and threads started late are no longer
    left out). Still interpreted: libsre's policy modules and jobs (~50% of
    39M interpreted SPU steps/s, `SPU_INTERP_STATS=30`, now printed by one
    thread at a time).
  - **Pause menu (2026-11-15):** it does close: ○ (B on an Xbox pad) or
    START. The highlighted item is **Replay**, so ✕/A restarts the race after
    a "Are you sure?" prompt.
  - **Fixed (2026-11-15): the menu contents flickering in and out** (pause
    menu, the pod's START menu). Cause: the per-batch texture pool
    (`VP_TEX_SLOTS`, 256) ran out. This title's presents fall mid-frame, so a
    batch carries the end of one frame plus most of the next; with the pod or
    a race behind the menu that is more than 256 distinct textures, and the
    Scaleform draws come last. Their glyph atlas got no texture (alpha 0) and
    the mask the buttons' stencil is built from drew nothing, so the pills
    were stencil-rejected (an `FP_OUT` magenta probe showed the letters but no
    pills). The menu showed only in frames whose batch held little 3D. Now
    1024 slots, with a hash hint in front of the slot scan (no FPS change:
    18.2 vs 18.1 mean in the pod benchmark) and a `[TEXSLOTS]` warning when
    the pool fills. The 3D in big batches was losing textures the same way:
    the pod looks fuller in every frame now. With one START press the menu
    stayed visible in 20 of 20 frames (it was 7 of 28). Also added on the
    way: submit-time copies of UI-pass linear textures (`TEX_SUBMIT_SNAP`),
    since `TEXSUB_DBG` shows Scaleform rewriting its 1024x512 B8 mask
    (`0x0648DE00`) between a draw's submit and our render.
  - **Fixed (2026-11-15): grey/white strip at the right edge of blurred
    backgrounds, and frames with the 3D background missing.** One guest
    offset can be a render target at two sizes in a frame: `0x0F5E0000` is
    320x180 in the shadow pass and 256x256 in the bloom/blur chain. With one
    resource per offset it was recreated (after a GPU wait) at each use and
    one user always had the other's size: the blur read 256 of 320 columns
    plus the shadow pass's white clear. Now each size has its own resource
    (`off_rt_find_wh`: drawing looks up by surface clip, sampling by the
    texture's own size; `OFFRT_MULTI=0` restores one per offset). In the pod
    test 40 of 40 frames were clean (the black-background frames went too).
  - **Fixed (2026-11-16): NV0039 memory-to-memory copies were never run.**
    libgcm binds NV0039 (`cellGcmSetTransferData`) to FIFO subchannel 1 and
    the walker handed subchannel 1 to the 3D engine, so each copy's methods
    landed on 3D state (0x0310..0x0324 = BLEND_ENABLE..COLOR_MASK) and nothing
    was copied. LBP Karting issues ~21,700 of them by the first race. The ones
    that matter here copy every baked lightmap out of its bake surface into
    the textures the road and scenery sample: the road is fragment program
    `4D39E9F3` / `2D51C98A`, whose sun term is `sun colour x tex8.x x shadow x
    N.L`, unit 8 being a small linear B8 lightmap (64x64 / 128x128, local
    `0x055A..0x0614`). At track load the game renders a 512x512 sun depth map
    (`0x0EB4B800`), draws each object's visibility into the B8 surface
    `0x0EB49800` (64x64) or `0x0EB44800` (128x128) with `D242F64C` (5-tap depth
    compare) + `A9BD857D` (filter), and NV0039-copies it to that object's map.
    All of those maps were zero. Now `cellGcmSys.c` `nv0039_method` runs the
    copy (contexts 0xFEED0000 local / 0xFEED0001 main; `GCM_NV0039=0` off;
    `NV0039_DBG=1` logs). The ~20,000 copies out of the report area (context
    0x66626660) are skipped and logged, as before. Because the source is a
    render target that only exists on the host GPU, `RT_WRITEBACK=1` makes
    `rsx_d3d12_flush_for_read` run the pending (offscreen-only) draws first and
    `rt_writeback_b8` read every B8 target drawn back into guest memory (one
    byte per pixel, local memory). With it the 118 lightmap textures in the
    RPCS3 capture hold data (were all zero).
    **Off by default since 2026-11-21: it hung the game.** Flushing,
    rendering and reading back on the FIFO walker before each of the ~460 bake
    copies held the walker up for seconds; the guest's command-ring recycle
    then gave up ("fifo recycle: drain stalled", walker get == put == 0, the
    ring's commands lost) and the game hung loading Garden Grip from the pod,
    3 runs in 4. The repro (user's save copy in `<build>\testpod`,
    `LBPK_TEST_RACE=100`, X every 2 s from 5-45 s) now passes 4 of 4. The same
    flush at label/semaphore/reference writes (`rsx_d3d12_sync_point`) is off
    unless `RT_WRITEBACK_SYNC=1`. A `[STALL]` line after "drain stalled" names
    the backend step in progress. Since the bake output is still wrong (next
    item) the read-back gains nothing visible yet. Right shape for later: a
    copy record in the draw stream (GPU CopyTextureRegion to a read-back buffer
    at that point in the command list), guest memory written once after the
    frame, so the walker never waits.
  - **Road still darker than RPCS3 (open).** The baked maps are mostly 0/1
    (fully shadowed): mean 26 against RPCS3's 120 (RPCS3 19% 0, 21% 1, 30%
    255, 30% in between; ours 39% / 49% / 8% / 3%). So the bake itself comes
    out dark on our GPU. The sun depth map is mostly at the clear value (far),
    the compare is GEQUAL (stored depth >= reference, like the race's sun
    shadow, which looks right), and quantizing the reference to 24 bits
    (`SHADOW_REFQ=1` round / `2` floor, experiment) changed nothing. Next
    suspects: the bake's per-object fragment constants (`fp_constants[0..16]`,
    the sun projection) and its texcoord input. `RT_DRAWLOG=0x0EB49800` lists
    the bake draws; `RSX_CAP=<frame>:n:k` around the bake (frame ~14890-14935
    in a scripted run) captures the depth copy.
    Also ruled out (2026-11-16): the depth texture being dropped as stale
    (`DEPTH_LIVE_FRAMES`, `DEPTH_LIVE_LOG=1`: 7,168 binds, 0 dropped), and the
    flush skipping batches with a depth-only pass (fixed: `no_color` draws no
    longer count as screen work; per-copy read-backs went from 90 to 796).
    Earlier notes: Asphalt measures ~18-26
    per channel against RPCS3's ~55-62. It is drawn (an opaque, textured
    draw in the colour pass; `FP_OUT`/`RT_SNAP` probes), so it is under-lit
    or under-exposed rather than missing. Leads checked: the terrain
    (`4A4154D3`, the ground beside the track) samples a 2048x2048 B8 atlas
    `0x0CB1DD00` that is a baked terrain shadow map, painted at race load by
    `0B49FECE` with a 9-tap depth compare against the 512x512 sun depth map
    `0x0EB4B800` (rendered the frame before, so the compare is real). With
    the depth compare it is half black / half white; before, it held stale
    tile images. Not settled which is right; RPCS3's capture binds the light
    buffer `0x08E50000` on unit 7 of a terrain draw where ours binds none
    (possibly another shader variant). `RT_SNAP` gotcha: it fires at the
    first draw of that program in the batch, which can be a display draw
    before the scene (pick a program that first appears after the pass).
    `FP_IDCOLOR=1` works again (keyed by code hash, names `fph` in the log).
  - **FPS (2026-11-15):** a race profile (`HOST_PROF`) has all six game SPU
    threads 45-60% in the SPU interpreter plus ~9% in `spu_lifted_lookup`,
    and the Wwise SPU thread 99.8% interpreted (20% in that lookup); the PPU
    main thread mostly waits. The interpreter asked "is there lifted code
    here?" on every step; now only where control arrived by a jump (lifted
    entries are branch targets; `SPU_REJOIN_EVERY=1` restores it), and it no
    longer writes a global all SPU threads shared on every step. Race FPS
    went from ~20-34 to a 28.9 mean (peaks 41). What is interpreted
    (`SPU_INTERP_STATS`): image 3, LS 0x0A00-0x2400 (libsre's SPURS kernel /
    policy modules; entries `0x1C58` and `0x2344` ~350k calls/min each) and
    Wwise job code at 0x10000+. Lifting the policy modules is the next lever
    (module 30 lifted once made the race 1.4 FPS: find out why first).
    `-debug` (`scripted_run.ps1 -Debug`) runs the same: Tools menu present,
    28.8 FPS mean.
  - **Fixed (2026-11-15): the mid-race stalls (~1-2 FPS for 30+ s).** Two
    vertex programs (`F8286858`, `995B7EB0`) failed `D3DCompile` with an fxc
    internal error ("Negate modifier not allowed for operand #5": it folds the
    negation of `if (cc[0].x == 0.0) r[0].w = -r[2].x;` into a conditional
    move and rejects its own output). Failures were not cached, so every draw
    using them decompiled and recompiled the program, ~20 a second: the frame
    thread sat in `D3DCOMPILER_47` (`PS3_FC_STATS=1` showed `process_fifo`
    taking 100% of it). Now a failing program is retried with
    `D3DCOMPILE_SKIP_OPTIMIZATION` (both compile), failures are remembered,
    the first ones are logged with fxc's message and the source is written to
    `vs_fail_<hash>.hlsl`. `SHADER_COMPILE_LOG=1` counts runtime compiles.
    Race: no stalls, ~616 frame reports per 325 s run instead of ~480.
  - **libsre policy modules now run lifted by default (2026-11-15).** Three
    fixes made it work: (1) after a nested drain gave up and restarted
    dispatch, `drain_ret_pc` still held a destroyed frame's return pc (module
    31's `0x1C50`, where a task returns), so the interpreter stopped there
    without queueing it and the SPU "fell out of dispatch"
    (`spu_run_with_halt` clears it now; the fall-out is logged with the last
    transfers); (2) the "branched into unlifted high LS -- ending the job"
    guard ended SPUs whose lifted module called job code it had DMA'd to
    `0x18400`; it is opt-in now (`SPU_UNLIFTED_HIGH_STOP=1`) and such code is
    interpreted; (3) module 30's idle loop re-issues GETLLAR on an unchanged
    line, which lifted spun natively and spent ~46% of the SPU threads in
    `spu_lockline_lock`; unchanged re-reads now back off (`SPU_LLAR_BACKOFF=0`
    off). `SPU_TASK_REGION_SKIP=30,31,32` interprets them again. FPS gain is
    within run-to-run noise (28.7-31.3 for identical settings); the stall fix
    is what moved the numbers. Default race mean now 30.6 FPS, 17-43 range.
  - **What limits FPS now:** per-thread CPU over 30 s of race: all seven SPU
    threads ~99% (they poll), the frame/RSX thread 98% and the PPU main thread
    82%. The frame thread is the one to work on next: `process_fifo` (walking
    the command stream, CPU vertex fetch `read_rsx_vertex`/`rsx_fetch_attrib`,
    draw recording) ~55% and `present` ~22% of it (`PS3_FC_STATS=1`).
    `HOST_PROF` files now list loaded modules and `prof_report.py` names the
    DLL behind "<outside image>" samples.
  - **FPS: the game was waiting on our FIFO walker (fixed 2026-11-15).**
    `PERF=1` now also reports `gpuwait` (render_frame waiting on the GPU) and
    `present` (Present + next-frame fence): both ~1%, so neither the GPU nor
    vsync was the limit, and the vertex fetch was only a few percent. A race
    `HOST_PROF` showed the frame thread ~30% asleep and the game's main
    thread ~40% waiting; `PS3_DUMP_AT` once a second put the main thread in
    `sys_timer_usleep(300)` a third of the time, polling an RSX label
    (`cellGcmGetLabelAddress`, loop at `0xA8F820`) for commands it had just
    queued. The frame clock (`port/main.cpp`) started every pass with a flat
    `Sleep(4)`, so each such wait cost up to ~5 ms. It now walks again at once
    while `put` is ahead and the last walk moved `get`, otherwise polls `put`
    for 0.5 ms and then waits on the FIFO kick event for at most 1 ms
    (`FC_FAST_POLL=0` restores the sleep). Race mean 30.6 -> ~45 FPS (peaks
    ~60). Also: a per-draw vertex fetch plan (`rsx_fetch_plan_*` in
    `rsx_vertex_fetch.c`: attributes resolved once per draw instead of per
    vertex and slot; `VTX_PLAN_CHECK=1` compares with the old path) and a
    per-slot SRV cache (`SRV_CACHE`; draw recording 19.5% -> 16.7% of the
    frame). Neither moved the FPS on its own: the frame thread is no longer
    the limit.
  - **Boot freeze on event flag 6 (fixed 2026-11-16).** The lifted `lwarx` /
    `ldarx` loaded the word first and only then set `ctx->reserve_addr`, with
    a plain store. A store-conditional by another thread (or an SPU PUTLLC)
    on the same line in between found no reservation to break, and x86 / the
    compiler may also move the following loads of the line's other words
    above that plain store. libsre's LF queue popper then read "empty" from a
    stale word and still committed its "waiter" bit, while the pusher saw no
    waiter: no wakeup. Now the reservation is published first with a
    seq_cst exchange, then the word is loaded (`tools/ppu_lifter.py`; the
    existing lifted files were rewritten in place, 2,981 sites). 0 of 15
    boots froze at 60 FPS and 0 of 15 at ~6 FPS (was ~3 in 15).
    Also added for unattended tests: `D3D12_FPS_CAP=<hz>` paces presents
    when vsync is off (`D3D12_VSYNC=0`); with the monitor asleep a vsync
    present is throttled to ~6 FPS, which skews every timing-sensitive test.
    Earlier notes on the freeze, kept for reference: About 1 boot in 5
    froze in the first ~20 s (logo / boot movie): main thread in
    `sys_event_flag_wait` on flag 6, `qTaskManager_WorkerThread` asleep on
    event queue 4 -- the old "Loading stall" lost wakeup, still there.
    10-boot loops (`PS3_DUMP_AT=40`, the dump names each thread's syscall):
    with the libsre policy modules lifted 10 of 32 froze, interpreted 5 of
    30, and it froze with every change from this round switched off too
    (`FC_FAST_POLL=0 SRV_CACHE=0 VTX_PLAN=0`, 3 of 10). The modules are
    interpreted by default again (no measurable FPS from lifting them;
    `SPU_TASK_REGION_SKIP=` with an empty value lifts them). Tried and not
    it: `PPU_RESV_LINE_MARK=1` (a `stwcx.` marks its line so plain stores to
    it cancel other PPU reservations; 4-5 of 12 froze), `SPU_LLAR_BACKOFF=0`
    (3 of 10). Workaround: restart the game if the logo screen stops.
  - **FPS round 2 (2026-11-16).** Measured with the monitor asleep, which
    puts the GPU in P8 (~250 MHz) and throttles presents, so these runs use
    `D3D12_VSYNC=0 D3D12_FPS_CAP=60 D3D12_SKIP_PRESENT=1` and compare CPU
    work; the race mean went 22.3 -> ~41 FPS under the same conditions.
    - Write-combined read-back: `read_rsx_vertex` built each vertex in the
      UPLOAD heap and read x/y back for its off-screen test -- uncached loads,
      ~12% of the frame thread on two instructions (this was the
      "unexplained `read_rsx_vertex` attribution"). It now builds a local
      vertex and stores it once.
    - `HOST_PROF` RVA gotcha: map addresses are section offsets + 0x1000;
      `prof_report.py` already uses the VA column, hand lookups must too.
    - Idle SPURS pollers sleep: a GETLLAR that has seen the same line 48
      times waits on a coherent-write sequence number (`WaitOnAddress`,
      <= 1 ms) that every `spu_coh_notify_write*` bumps. The six game SPU
      threads went from ~86% to ~64% busy (they were `pause`-spinning ~30%,
      on cores the PPU and frame threads share by SMT). `SPU_IDLE_WAIT=0`
      restores the spin.
    - x86 FMA (`LBPK_FMA`, default ON, `port/CMakeLists.txt`): `vmx_vmaddfp`
      called `fmaf` per lane without `-mfma` (~7% of the main thread); now
      one instruction. `-ffp-contract=off` is now also on the lifted code
      (clang-cl's MSVC mode never got it), so nothing else is fused.
    - PPU reservation walk filter: lifted `lwarx`/`ldarx` mark their line in
      a 64K-slot hash (`g_ppu_resv_mark`, `PPU_RESV_MARK`), and
      `ppu_resv_break_line` skips the walk over every PPU context for an
      unmarked line. In this game almost every coherent line is also a lwarx
      line, so it saves little; and `spu_coh_notify_write` now fences BEFORE
      reading PPU reservations (it read them before its fence: a Dekker
      race).
    - Still open: ~3 million guest stores a second land on SPU-reserved
      lines (`COH_HIST=1` lists them: `0x015B5Bxx`, heap lines around
      `0x11C7xxxx`/`0x1227xxxx`) and each takes the global lock-line lock and
      two walks, ~20% of the game's main thread. The frame thread's CPU
      vertex fetch (`rsx_fetch_plan_vertex`, 256 bytes written per vertex
      for all 16 slots) is ~10% of it.
  - **FPS round 3 (2026-11-21): Wwise SPU code lifted, race 31.8 -> 43.9 FPS.**
    Measured on a Sugar Rush race from the user's save (`LBPK_TEST_RACE=100`,
    mean of race seconds with `PERF=1`, same settings before and after). In
    the race the PPU main thread sat in an OS wait the whole time, while
    UFGSpurs1's kernel SPU thread was 98.6% busy, 94% in the SPU interpreter
    (`HOST_PROF`). `SPU_INTERP_STATS=20` put image 3, LS 0x11800/0x11C00 on
    top, then 0x6400-0x9000 and 0xE800: raw code blobs from the EBOOT's data
    (not the extracted SPU ELFs) that the job runtime DMAs to an LS address of
    its choosing. A local-store snapshot (`SPU_LS_SNAP=11800,<file>`) matched
    them to EBOOT `0x01338A00` (LS 0x11800), `0x0133B600`, `0x0132F200`,
    `0x01356B80` and `0x01337A00`. `port/register_wwise_regions.py` wraps each
    at the LS address it was seen at, lifts it with `spu_lifter.py --reloc`
    and registers it with `spu_overlay_register_region_reloc` (images 40-44)
    in `spu_workloads.c`; `SPU_WWISE_REGIONS=0` leaves them interpreted.
    Still interpreted: libsre's kernel and policy pages (image 3, LS
    0x0C00/0x1000, then 0x1B000, 0x0FC00, 0x2000-0x2800).
  - **FPS round 4 (2026-11-21, IN PROGRESS, not yet verified).** In races the
    PPU main thread waits on event flag 6 (task completion) in the frame loop
    (`func_006C2B40` -> `func_0021D9D4`, `PS3_DUMP_AT`). Lifting libsre's
    policy modules (30-32, `SPU_TASK_REGION_SKIP=999`) cuts interpreted SPU
    steps from ~166M/s to ~5M/s but drops the race to ~20 FPS: their idle
    loops hammer the one lock-line lock (22-26% of every SPU thread), and the
    main thread then spends ~47% on coherent stores (`spu_lockline_lock`,
    `ppu_resv_break_line`, `spu_coh_notify_write`). `SPU_IDLE_WAIT=0`
    (spinning) is also worse (34.5 vs 49 FPS). Two changes, built but only
    partly tested:
    - `SPU_WrEventAck` no longer takes the lock-line lock (the event bits are
      atomic now); `SPU_EVENTACK_LOCK=1` restores it.
    - The lock-line lock is striped by 128-byte line (64 stripes,
      `runtime/spu/spu_coherency.c`): PPU coherent stores and
      stwcx/stdcx, GETLLAR, PUTLLC, PUTLLUC and per-line DMA puts take one
      stripe (`spu_lockline_lock_ea`); `spu_lockline_lock()` takes all 64 for
      every other user. The reserved-line bitmap is set atomically and the
      holder table is copy-on-add (walkers take no lock; removals hold every
      stripe and free retired copies). OFF by default until verified:
      `SPU_LOCKLINE_STRIPED=1` turns it on; off = the old single lock. The first A/B run used an older off-switch that took all
      64 stripes per store (6.5 FPS); it is fixed in source but not rebuilt.
      Next: rebuild, A/B `SPU_LOCKLINE_STRIPED=0/1`, with and without the
      policy modules, checking for hangs (logs `<build>\mystr_*`).
      First results with stripes on (`RT_WRITEBACK=0`, `D3D12_VSYNC=0
      D3D12_FPS_CAP=60`): 31.0 and 31.2 FPS race mean, and 30.4 with the
      policy modules lifted (about 20 with the single lock), no hangs, halts
      or asserts in three runs. No fair single-lock baseline yet with these
      settings.
    - Measuring: race FPS varies a lot run to run (47-57 for one build).
      Count only race seconds (PERF lines with > 5000 `pso` calls), use
      `D3D12_VSYNC=0 D3D12_FPS_CAP=60`, and run each case more than once.
      The Garden Grip load hang (`fifo recycle: drain stalled`, the
      lightmap read-back path) still hits ~3 runs in 4; `RT_WRITEBACK=0`
      avoids it until that is fixed.
  - **Test hooks (2026-11-21).** `LBPK_TEST_RACE=<s>[:<track>]` starts a
    single-player race from Lua that many seconds after boot (it picks its
    own track order: it loads Garden Grip, then the requested track);
    `LBPK_EDIT_TRACK_FRAME=<n>` presses Tools > Edit track n frames after a
    track file opens. Both log to `<exe dir>\lua_hooks.log`, which survives a
    hang. `scripted_run.ps1 -Log <prefix>` keeps a run's output apart from
    other testers'.
  - **Keyboard with a controller attached (fixed 2026-11-15).** The keyboard
    only drove port 0 when no controller was connected, so with any XInput
    device present (here a Bluetooth Xbox pad and Virtual Desktop's virtual
    gamepad) the bound keys did nothing. It is merged into port 0 now
    (`PAD_KB_MERGE=0` for the old rule). Default face keys are now Z/X/C/V
    (Cross/Circle/Square/Triangle; were Z/X/A/S). Fixed 2026-11-20: keyboard
    face buttons did nothing in the game while arrows and Enter worked. LBP
    Karting turns on pressure-sensitive mode (`SetPortSetting` 0x6) and reads
    the face buttons' pressure bytes, which only the controller backends set;
    `pad_kb_pressure` now gives keyboard buttons full pressure.
  - **Ground and water beside the road (fixed 2026-11-15): vertex textures.**
    The flat grey-white plane with a mirrored fence was the race's ground and
    water drawn without their vertex texture. RPCS3's capture
    (`race_capture.rrc`) has vertex texture unit 0 (NV4097 `0x0900` block)
    enabled for most of the frame: `0x0F50A100`, an 80x45 X32_FLOAT target the
    frame builds by downsampling, which the ground program (`4A4154D3`, one
    3,280-vertex strip) and others read in their vertex programs. The D3D12
    backend compiled every vertex program with `vtex_mask = 0`, so every
    `TXL` read 0. Now: vertex programs declare `rsx_vtex0-3` (t16-t19 of the
    VS), the VP root signature has a vertex-visible SRV table (`rp[19]`, 4 per
    draw at `DRAW_VSRV_BASE`) and 4 static point/clamp samplers, each draw
    records its vertex texture units (`rec_vtex`), a unit that is one of our
    render targets is bound directly (R32_FLOAT replicated to xyzw), anything
    else goes through the texture upload, and uploaded textures / sampled
    targets use a state the VS can read (`SRV_READ_STATE`). `VTEX=0` turns it
    off; `[VTEX]` logs the first bindings. The ground is sand/dirt again and
    the water shows reflections. No FPS cost (38.3 with and without on the
    same build). The kart driving into the water and respawning in test runs
    with the stick held is the game's own behaviour. Side finding on the
    way: the program reads the scene depth through `t3` (`0x09580000` as
    A8R8G8B8, remap `AA93`); that decode was checked with an `FP_OUT` probe
    and is right.
  - The kart leaving the road in scripted runs is the test input, not
    physics: `-Spam 0x4000` holds X with no steering, so it drives straight
    off at the first bend and the game respawns it.
  - `sys_fs_stat`/`sys_fs_fstat` (`runtime/syscalls/sys_fs.c`) wrote a
    `struct _stat64` into a smaller `struct stat` on Windows (stack overrun,
    size and times read from the wrong offsets). Fixed; LBP Karting uses the
    HLE `cellFsStat`, so it was not the cause of anything seen here.
  - Unexplained: a race profile puts ~12% of the frame thread in
    `read_rsx_vertex` (the old no-vertex-program path), yet a log at its one
    obvious caller never fires; `PTS_DBG=1` logs both that caller and the
    function itself for the next look.
  - Pod menu after these changes: items shown in every frame; two of seven
    frames had a much darker background behind it (fade or a remnant of the
    missing-background issue, not checked).
  - **Terrain / "random black objects" (2026-11-15):** the terrain's 2048x2048
    B8 tile atlas (`0x0CB1DD00`) is painted at race load by ~250 brush draws
    (`0B49FECE`, `RT_DRAWLOG`); its 16x16 grid of 128 px tiles looks like a
    virtual-texture cache, not corruption. The visible errors in races are
    whole objects or parts of them rendered pure black (trees, fences, road,
    houses; worst facing backwards) and pale washed-out ground: shading, not
    the atlas. Fixed on the way: the guest scissor was tracked but
    never applied (now intersected with the viewport), and the B8/G8B8 remap
    was inserted before the alpha test, so the test compared blue.
  - **Fixed (2026-11-15): the black objects were the sun shadows.** The
    frame renders two shadow cascades into the 1024x1024 depth surface
    `0x0E6A0000`, then a full-screen resolve (`36F393DE` / `52015DFC`, into
    `0x08380000`) samples it on unit 2 as `DEPTH24_D8` with ADDRESS zfunc
    GEQUAL: an RSX depth comparison (`port/rrc_parse.py`-style walk of the
    user's RPCS3 capture shows `t2 off=0E6A0000 fmt=0x1B029`). The D3D12
    backend dropped depth formats in `bind_texture`, so unit 2 kept a stale
    32x32 texture and the shadow factor was noise: lit objects came out black.
    Now depth formats 0x90-0x93 bind; a unit whose zfunc is 1..6 gets a
    `shadow_key` (func, linear, unnormalized, packed; part of the pipeline
    key) and is decompiled with ps3recomp's existing comparison helper
    (`rsx_fp_decompile_buffered_shadow_ex`), extended with a `packed` mode
    that unpacks our RGBA8 colour copy of the depth surface with `Load`
    (A = d[23:16], R = d[15:8], G = d[7:0]) and does the bilinear PCF itself.
    Trees, fences and houses in the Gardens are lit and coloured now. The road
    is still darker than RPCS3's.
  - **Intermittent SPU halt at LS 0x0F00** (a libsre policy module,
    interpreted): one SPU stops, the game slows and stops advancing. About
    1 run in 4 without dumps, never with `SPU_HALT_DUMP` set so far; now on by
    default in `scripted_run.ps1`.
  - Audio: Wwise rendered only ~9% of blocks before this (`AUDIO_PEAK=1
    AUDIO_RATE=1`); not re-measured with the tasks lifted.
  - **Fixed: Wwise (audio) shut itself down at boot.** ps3recomp's LLE import
    bridge (`runtime/ppu/ppu_hle.cpp`, the `YDKJ_NO_REENTRY_ISO` block) runs a
    libsre function at r1-0x1000 "since args are in registers", but the 9th
    and later integer arguments are in the caller's parameter save area
    (r1+0x70..). Wwise's `_cellSpursJobChainAttributeInitialize` (14
    arguments) read garbage (tag2=0x20) and returned INVAL, so Wwise tore its
    sound engine down right after `cellAudioPortOpen`: no `PortStart`, no
    `AK::EventManager` thread. The bridge now copies r1+0x30..0x100 into the
    moved frame (`LLE_STACKARGS=none` turns it off, `=<nid>,...` limits it). Audio now initializes as in RPCS3's log (notify queue,
    `PortStart`, EventManager; Bink ports open and close). Also added
    `cellAudioSetNotifyEventQueueEx`/`RemoveNotifyEventQueueEx` and
    `cellAudioSetPortLevel` (were unresolved). Found with `PS3_SCTRACE=1`
    and RPCS3's log for the same calls. Still unresolved: `cellAdecOpenEx`,
    `cellSysutilGetBgmPlaybackStatus2`, `cellVideoOutGetScreenSize`,
    `cellFsSetDiscReadRetrySetting`, `_sys_spu_printf_*`, `inet_aton`,
    `cellRtcGet/SetWin32FileTime`.
  - Ruled out on the way: primitive conversion (the user's RPCS3 capture has
    1331 TRIANGLES, 19 strips, 1 points, no restart index); the per-object
    matrices (`RSX_CAP_VC`, sane); stencil (scenery draws: depth LEQUAL+write,
    no stencil, alpha test off). The thin "wire ring" trees in a depth-off
    silhouette run are distant theme objects behind the curtain, not broken
    geometry, and depth-off silhouettes are misleading here: the terrain is
    drawn late and paints over earlier draws.
  - Fixed on the way: the indexed fast path (`upload_tris_vp_ix`) ignored
    `VERTEX_DATA_BASE_INDEX` (the list path adds it). This title never sets it
    (0 throughout the RPCS3 capture), so no visible change here.
  - RPCS3 `.rrc` captures store a multi-word method's further arguments as
    records with header 0 after the first; `rrc_blend.py` only reads first
    arguments (fine for single-word registers). Transform constants need the
    full walk: `port/rrc_consts.py`.
  - Earlier note, kept for reference: why the lit result is so dark. Candidates: the light values'
    scale/encoding (the road shader square-roots `max(r0, c57)` lighting
    terms), the constants the colour programs read (fp_k[]), or a texture the
    lighting samples (the 0x0F330000 white factor, the 0x0F6A0000 downsample).

- **Race world was empty (fixed by VFS step 6's `_INST` junction).** Found by
  tracing the stream requests: a probe on the request processor `0x215020`
  (each request's path is at +0x28) and `FS_READ_ALL=1 FS_READ_PATH=1`, diffed
  against the `sys_fs_open` lines in RPCS3's log. RPCS3's race opens
  `DATA/ROM/TRACK/TUTORIALLOOP_0000034D.TRK` and then every theme's
  `*PHYSICS.BIN` and `*MODELPACKSTREAMING.BIN`; ours opened no `.TRK` at all
  and only the Dev theme. The game listed `NPUA80848_INST/USRDIR/DATA/ROM/*`
  (RPCS3: `NPUA80848/USRDIR/DATA/ROM/*`) because `cellGameBootCheck` reports a
  disc game: the port doesn't read PARAM.SFO. Reading it (CATEGORY `HG`, an
  HDD game) is the faithful fix, but then the game starts its DRM manager on
  `DRM-3195246435.EDAT` (an NPDRM type-2 licence, needs a key from the user's
  `.rap`, which ps3recomp deliberately won't derive) and exits through
  `cellGameContentErrorDialog(BROKEN_EXIT_HDDGAME)`. So the port stays a disc
  boot and the junction supplies the catalogue. With it the game takes the same
  path as RPCS3 (pod, then Tutorial Loop). The material below about the black
  world predates this and is kept for the record; recheck the terrain-shader
  notes against a working scene before acting on them.
- **Race frame rate (2026-11-14).** Two separate problems:
  1. *Fixed: the GPU hung.* `D3D12_DRED=1` showed `DXGI_ERROR_DEVICE_HUNG`.
     Offscreen render targets sampled as textures were never marked `used`, so
     a later draw in the same frame could evict one; its resource was released
     while the open command list (and an SRV) still pointed at it. Depth
     surfaces "regrew" the same way. After the hang every pipeline creation
     failed (`0x887A0005`), so each draw re-decompiled and re-compiled its
     shaders: 0.7 FPS. Now sampled targets are marked used and every mid-frame
     release is deferred to the next frame (`grave_release`). The pipeline
     caches are also larger (VS 128 -> 1024, FP pipelines 256 -> 4096, with a
     hint table in front of the scan).
  2. *Open: SPU tasks run interpreted.* With the hang gone it's ~2.5 FPS, and
     `HOST_PROF` shows the six SPURS threads at ~99% in `spu_step` (plus ~22%
     failed `spu_lifted_lookup`s) while the PPU threads idle, waiting for them.
     The code is the embedded SPU task ELFs `spu_0011`, `spu_0020`, `spu_0021`
     (lifted in step 4, loaded at LS 0x3000). libsre's SPURS kernel DMAs their
     text straight from the EBOOT, and nothing told the runtime that this makes
     the lifted image resident. `port/register_spu_tasks.py` registers every
     embedded image's text as a streamed region (`spu_overlay_register_region`),
     but with it the boot stalls every time (the kernel spins on a zero lock
     line after ~484 file opens; `spu_0011` alone is enough), so it's opt-in:
     `SPU_TASK_REGIONS=1` (`SPU_TASK_REGION_ONLY=` / `_SKIP=` take image ids).
     **Update 2026-11-15:** the stall was ps3recomp's HLE intercept of LS 0xA70
     (see "SPU render task assertions" above); fixed, and the regions are now
     on by default. The race is still ~2.9 FPS: libsre's own SPU images run
     interpreted next.
     Next: find what the lifted task does differently from the interpreter
     under libsre (task yield/context switch through the kernel is the main
     suspect), then turn the regions on. Also cheap: cache negative lifted
     lookups (`spu_channels.c` says misses are not cached).
- **Loading stall (fixed 2026-11-14; "stuck on loading DLC").** About half
  of all boots stuck on the epilepsy-warning / content-loading screen. The main
  thread waited forever in `sys_event_flag_wait` on flag 6, the game's
  task-completion channel (`qTaskManager_WorkerThread` "sets" the finished
  task's address). The worker pops tasks from a SPURS lock-free queue
  (libsre `_cellSpursLFQueuePopBody`) and sleeps on event queue 4 when it looks
  empty; in a stall the main thread pushed a task and no wakeup was sent. The
  queue keeps its push/pop/waiter state in several words of one 128-byte line
  and relies on Cell's line-sized reservation granule, but ps3recomp's PPU
  `stwcx.`/`stdcx.` broke only same-address reservations, and its reservation
  locks were sharded per 16-byte block. So popper and pusher could both commit
  on stale data. Fix (`runtime/ppu/ppu_loader.cpp`): reservation locks sharded
  per line, and a successful store-conditional breaks every reservation in the
  line. 8 of 8 boots reached the race afterwards (about 4 of 8 before). The
  SPURS kernels spinning on an all-zero line (`[spu-spin] pc=0xD24`) was a
  symptom: they had no work.
- **cellFs Rename** resolves paths under `.\gamedata\` instead of the VFS, so the
  game's `.STAT.TMP` -> `.STAT` save renames fail.

- **The 3D world in the race is still black; only the HUD shows.** Six
  backend bugs on that path are fixed (table above). What's left:
  - Frame layout (code hashes from `fph=`): depth pre-pass `230F2B1B` into
    depth `0x09580000`; shadow maps; sky `9B6AB4B1` (three outputs) and
    terrain `4A4154D3` into `0x09920000`; bloom; colour grade `E56C7013` into
    `0x091FC000`; FXAA `AE511B0B` into the display; two 3-pixel letterbox bars;
    HUD.
  - With the terrain forced magenta and the grade passed through, the ground
    shows below the horizon: geometry, depth, targets and the post chain work.
  - `0x0C41DD00` turned out to be a render target (a flat normal map the game
    draws while loading) that was being evicted; that's fixed, but it wasn't
    the colour source. The colour grade (3D cube) is fixed too.
  - The terrain program `4A4154D3` still outputs black. It reads nine units
    (normal map, noise, a 2048² B8 map, depth `0x09580000`, the scene
    downsample `0x0F6A0000`, a blurred depth-chain target, the shadow mask
    `0x08380000`). Its output is `r3 + r2 * tex4 + r4 * r1` (fog in-scatter,
    transmittance, surface), and probing those terms shows black too, so a NaN
    early on (zeroed by the final NaN guard) is the lead. Two suspects: a depth
    target bound as a texture ignores the guest's channel remap (the terrain
    reads depth `0x09580000` with remap `0xAA93` to rebuild linear depth), and
    `dr_cube_mask` / the old cube retargeting only cover units 0-3 and match the
    previous decompiler's output, so cube maps aren't sampled as cubes.
  - `FP_OUT` probes that name `r[...]` see the program's registers; a NaN
    shows as black there too, so test with `isnan()`.
  - Update after comparing with RPCS3 (`analysis/rpcs3_reference_race.png`):
    the race frame here is about 200 draws of terrain patches, shadows, sky,
    post-processing and HUD. The arch, trees, signs and karts RPCS3 shows are
    never submitted. The terrain terms aren't NaN (probed with `isnan`), but
    the depth they read is 1.0 everywhere because the depth pre-pass draws
    nothing on screen: its vertex program (4 instructions, raw words checked,
    the decompile is faithful) places vertices by attribute 8 (a 0..1 grid)
    and scales by attribute 0's x, and with the fetched data (`a0` =
    (-512, 0, -50, 1)...) every vertex lands at the screen centre far away.
    Attribute 0 looks like a position, which suggests the patch data or the
    program choice is wrong rather than the transform. Lead: the draw lists
    and patch data come from SPU jobs (the same SPU work behind the load
    stall). Occlusion queries are ruled out: the race only issues zcull-stats
    reports (types 2 and 3), no pixel counts.
  - Also ruled out: FIFO branches (no resyncs, no bad CALL/JUMP), dropped
    SPU jobs (no dispatch misses this build), backend draw merging (only within
    one BEGIN/END batch), the vertex data base registers (now supported:
    `0x1738`/`0x173C`, but the game never sets them), and the null calls in
    `0x7745D0`-`0x779754` (a startup ordering race: `obj+0x294` is filled by
    `0x771C4C` a few frames later). The 8 unresolved imports are sys_net,
    cellRtc, avconf, sys_fs, cellAudio and `_sys_spu_printf_initialize`.
  - The pre-pass's 97 draws use different constants from the terrain colour
    pass (`c264` = (859, 0, 0, 0) vs (0.0017, ...)), so they are not a depth
    pre-pass of the same view.
  - **RPCS3 comparison** (RSX captures of the race start, decoded with
    `port/rrc_parse.py`): RPCS3 draws about 1,350 times per frame with 400-660
    fragment programs; this port draws about 110. Render targets and passes are
    the same (385 draws into the scene target `0x09920000` there, about 100
    here; 872 depth-only draws there, about 27 here). By vertex format: the
    terrain patches (attribute 0 = 4 half-floats, `0x843`) are drawn in both;
    ordinary meshes (`0x633` half3, `0xC32` float3) are almost all missing
    here. So the game submits far fewer objects; no GPU-side culling is
    involved (no pixel-count queries or conditional rendering in either).
  - **The scenery is never even loaded.** With `FS_READ_ALL=1 FS_READ_PATH=1`,
    the race theme's model pack `THEMES/THEGARDENS/THEGARDENSMODELPACKSTREAMING.BIN`
    and the road's `ROADS/FIRSTDRIVE/FIRSTDRIVEMODELPACKSTREAMING.BIN` get one
    read each (the index), while `BRUSHES` (22), `TRACKSTUDIO` (18) and `RACE`
    (9) stream normally. The game never asks for the scenery models, the same
    decision that leaves them undrawn: its visibility test says nothing is in
    view. Lead: frustum/visibility culling with vector math -- PPU VMX in the
    lifted code, or an SPU job -- where a mistranslated compare/select/permute
    would cull everything that isn't always drawn (the terrain is).
  - Narrowed since: the model streaming worker is `0x2169C8` -> `0x216600` ->
    `0x215020` (request processor) -> `0x20C444` -> `cellFsRead`
    (`FS_READ_STACK=<path part>`); requests come from elsewhere. RPCS3's log
    shows it opens the Gardens and First Drive packs at the same point in the
    load as here. The PPU lifter's conformance suite passes (1,533 checks,
    integer/FP/barriers), and the VMX float helpers the game leans on
    (`vmaddfp` 60k uses, `vnmsubfp`, `vrefp`, `vrsqrtefp`, compares,
    `vcmpbfp`, `vctsxs`/`vcfsx`) match PowerISA by inspection. The race's
    scenery is "Track Studio" content (`SKTSCENERY*` shaders, geo-paint
    patches), probably placed by SPU jobs; with libsre in charge those run in
    the SPURS kernel (lifted or interpreted SPU code), not through ps3recomp's
    job dispatcher, so `SPU_JOBPROF` sees nothing.
  - SPU instruction semantics are ruled out: ps3recomp's SPU differential test
    (`runtime/spu/tests`, against RPCS3's own SPU interpreter) passes on
    Windows in both modes -- the interpreter (199 ops, 2.18M trials) and the
    lifter's C (21,296 lifted cases, 657k trials). Every remaining difference
    is a float lane where ours is the SPU ISA's exact result and RPCS3's float
    model is not, or a conversion with an ISA-undefined scale (0 unresolved by
    `spu_float_referee.py`). It checks single instructions only: channels,
    MFC/DMA, SPURS scheduling and multi-instruction control flow are not
    covered. Next: find the code that issues the model-pack stream requests and
    what it waits on, or diff a SPURS job's DMA traffic against RPCS3.
- **Intermittent load stall**: fixed, see "Loading stall" above (PPU
  reservations were word-granular).
- The old session saw a green tint on boost; not checked since.
- One movie frame showed a few isolated dark speckles (probably an upload
  racing the decoder; the cache checks only 1,024 sparse samples).
- Skipping a movie takes two Cross presses (keyboard **Z**; **X** is
  Circle): the first shows the skip prompt (`NIS_SKIPBUTTON.GFX`), a second
  while it is up skips. Verified with `PAD_FILE`. With Tools > "Spam X" on, the
  pulsed Cross skips every movie by itself and swamps keyboard Cross.
- **Audio** (Wwise runs; whether anything is audible hasn't been checked) and
  **controllers** (keyboard tested; an Xbox controller is detected but
  in-game input from it hasn't been confirmed; the DualShock 4 / DualSense
  HID path not yet tried with a real pad).
- Several fixes were made while SPURS was still HLE: the LF-queue push/pop,
  the dropped Wwise jobs (`register_spurs_jobs.py`), and the dependency stall.
  With libsre loaded, libsre now handles every SPURS/cellSync NID it exports,
  so the HLE LF-queue code is bypassed. Keep the Wwise job registration: jobs
  still run through ps3recomp's SPU job dispatcher.
- The lifted `twu r1,r1` (the game's own assertion trap) is a no-op, so a
  failed game assertion can run on silently and fail later somewhere else.
- The remaining unresolved NIDs: 0x45FE2FCE (sysPrxForUser), 0x91A1BEAA (sys_fs),
  0xA9A079E0 (sys_net), 0xFAA275A4 (cellSysutilAvconfExt).
- The LF queue is serialised only between PPU-side callers. An SPU-side
  producer or consumer on the same line would not be synchronised (none seen so far).
- `PS3_DEV_FLASH` points at RPCS3's `dev_flash`. Whether the game needs anything
  from it has not been checked.
