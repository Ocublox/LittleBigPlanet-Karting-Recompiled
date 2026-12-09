/*
 * ps3recomp game project -- entry point template.
 *
 * This is the runner. It boots a lifted title through the toolkit's PPU
 * scaffold: allocate the flat guest VM, load the PPU ELF named on the command
 * line, register the lifted function table and the HLE NID handlers, start a
 * frame clock, and dispatch the entry OPD.
 *
 * The scaffold does the work; nothing below reimplements it. ppu_load_elf,
 * ppu_recomp_register, ppu_hle_init, ppu_sysprx_register, ppu_fs_register,
 * lv2_init_syscalls and ppu_run all come from the toolkit, compiled into this
 * project from PS3RECOMP_DIR (see CMakeLists.txt). What is left here is the
 * part a port owns: which backend to present through, how the frame clock is
 * paced, and whatever diagnostics the title turns out to need.
 *
 * runtime/ppu/tests/boot_main.cpp in the toolkit is the same boot in its
 * fully-instrumented form -- crash filter, hang watchdog, guest-PC sampling
 * profiler. Read it when a boot goes wrong; copy from it what the title
 * needs. It is deliberately not what a fresh project starts with.
 *
 * The one part that IS duplicated from it is the frame clock below, because a
 * port is expected to change its pacing and a shared one would be the wrong
 * shape for that. It was copied faithfully, comments and all. If a pacing bug
 * is fixed in one of the two, look at the other.
 *
 * This builds on Windows, macOS and Linux. CI builds and runs it against the
 * boot smoke title on the last two, and compile-checks it against clang-cl on
 * the first (tools/check_ppu_scaffold.py).
 */

/* The lifter's generated header, which declares ppu_context and the function
 * table. It comes first: everything below is written against that struct. */
#include "ppu_recomp.h"

/* The Win32 names -- Sleep, GetTickCount64, CreateThread, InterlockedIncrement,
 * VirtualAlloc, the scalar typedefs -- from one place. On Windows this is a
 * passthrough to <windows.h>; off Windows the toolkit's shim supplies the same
 * names over pthreads and mmap, so the call sites below are written once. */
#include "win32_compat.h"

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifndef _WIN32
#include <sys/mman.h>   /* mmap: the guest arena, see alloc_guest_vm */
#endif

#if defined(__APPLE__)
#include <CoreFoundation/CoreFoundation.h>   /* the main thread's run loop, see run_guest */
#include <pthread.h>
#endif

#ifdef _WIN32
/* timeBeginPeriod: <windows.h> arrives with WIN32_LEAN_AND_MEAN set, which
 * excludes the multimedia timer API, so it is asked for by name -- and after
 * windows.h, since timeapi.h uses UINT. No shim exists off Windows because
 * there is nothing to shim: the 15.6 ms default timer granularity this works
 * around is a Windows problem. */
#include <timeapi.h>
#include <tlhelp32.h>
#include <psapi.h>

/* LBPKRecomp: HOST_PROF=<start s>:<seconds>:<out file> -- a sampling profiler
 * for Windows (ps3recomp's RSX_WALKER_PROF is macOS-only). From <start s>
 * after boot, every ~1 ms each thread of the process is suspended for a moment
 * and its RIP recorded; at the end <out file> gets, per thread (with its
 * description, if set), the sample count and its hottest addresses as offsets
 * from the image base. port/prof_report.py names them with the /MAP file. */
static DWORD WINAPI host_prof_thread(LPVOID)
{
    const char* e = getenv("HOST_PROF");
    int start = 0, secs = 0; char out[512] = "";
    if (!e || sscanf(e, "%d:%d:%511[^\n]", &start, &secs, out) != 3 || secs <= 0) return 0;
    Sleep((DWORD)start * 1000u);
    const DWORD self = GetCurrentThreadId(), pid = GetCurrentProcessId();
    const uintptr_t base = (uintptr_t)GetModuleHandleA(NULL);
    enum { MAXT = 256, MAXS = 1 << 20 };
    static DWORD tids[MAXT]; static HANDLE hs[MAXT]; static int nt = 0;
    struct Smp { uint32_t t; uint64_t rip; };
    Smp* smp = (Smp*)malloc(sizeof(Smp) * MAXS); size_t ns = 0;
    if (!smp) return 0;
    const ULONGLONG t_end = GetTickCount64() + (ULONGLONG)secs * 1000u;
    ULONGLONG t_refresh = 0;
    fprintf(stderr, "[hostprof] sampling %d s from t=%d s -> %s\n", secs, start, out);
    while (GetTickCount64() < t_end && ns < MAXS) {
        if (GetTickCount64() >= t_refresh) {   /* pick up new threads twice a second */
            t_refresh = GetTickCount64() + 500;
            HANDLE sn = CreateToolhelp32Snapshot(TH32CS_SNAPTHREAD, 0);
            THREADENTRY32 te; te.dwSize = sizeof te;
            if (sn != INVALID_HANDLE_VALUE && Thread32First(sn, &te)) do {
                if (te.th32OwnerProcessID != pid || te.th32ThreadID == self) continue;
                int known = 0;
                for (int i = 0; i < nt; i++) if (tids[i] == te.th32ThreadID) { known = 1; break; }
                if (known || nt >= MAXT) continue;
                HANDLE h = OpenThread(THREAD_SUSPEND_RESUME | THREAD_GET_CONTEXT | THREAD_QUERY_INFORMATION,
                                      FALSE, te.th32ThreadID);
                if (h) { tids[nt] = te.th32ThreadID; hs[nt] = h; nt++; }
            } while (Thread32Next(sn, &te));
            if (sn != INVALID_HANDLE_VALUE) CloseHandle(sn);
        }
        for (int i = 0; i < nt && ns < MAXS; i++) {
            if (SuspendThread(hs[i]) == (DWORD)-1) continue;
            CONTEXT c; memset(&c, 0, sizeof c); c.ContextFlags = CONTEXT_CONTROL;
            if (GetThreadContext(hs[i], &c)) { smp[ns].t = (uint32_t)i; smp[ns].rip = c.Rip; ns++; }
            ResumeThread(hs[i]);
        }
        Sleep(1);
    }
    FILE* f = fopen(out, "w");
    if (f) {
        fprintf(f, "# hostprof samples %zu threads %d base 0x%llx\n", ns, nt, (unsigned long long)base);
        /* LBPKRecomp: the loaded modules, so samples outside our image (X
         * lines) can be named by DLL: ucrtbase memcpy, ntdll locks, the GPU
         * driver. "M <base> <size> <name>". */
        { HMODULE mods[512]; DWORD need = 0;
          if (K32EnumProcessModules(GetCurrentProcess(), mods, sizeof mods, &need)) {
              for (DWORD i = 0; i < need / sizeof(HMODULE) && i < 512; i++) {
                  MODULEINFO mi; char nm[MAX_PATH] = "";
                  if (!K32GetModuleInformation(GetCurrentProcess(), mods[i], &mi, sizeof mi)) continue;
                  K32GetModuleBaseNameA(GetCurrentProcess(), mods[i], nm, sizeof nm);
                  fprintf(f, "M %llx %lx %s\n", (unsigned long long)(uintptr_t)mi.lpBaseOfDll,
                          (unsigned long)mi.SizeOfImage, nm);
              }
          } }
        for (int i = 0; i < nt; i++) {
            size_t cnt = 0;
            for (size_t k = 0; k < ns; k++) if (smp[k].t == (uint32_t)i) cnt++;
            if (!cnt) continue;
            char name[128] = "";
            PWSTR wd = NULL;
            HMODULE k32 = GetModuleHandleA("kernel32.dll");
            typedef HRESULT (WINAPI *GTD)(HANDLE, PWSTR*);
            GTD gtd = k32 ? (GTD)GetProcAddress(k32, "GetThreadDescription") : NULL;
            if (gtd && SUCCEEDED(gtd(hs[i], &wd)) && wd) {
                WideCharToMultiByte(CP_UTF8, 0, wd, -1, name, sizeof name, NULL, NULL); LocalFree(wd); }
            fprintf(f, "T %lu %zu %s\n", (unsigned long)tids[i], cnt, name);
            /* A stack scan at the end: suspend the thread and list the words
             * on its stack (64 KB from RSP) that point into our image -- a
             * heuristic call stack, enough to see WHERE a blocked thread waits
             * (prof_report.py prints it under the thread). */
            if (SuspendThread(hs[i]) != (DWORD)-1) {
                CONTEXT c; memset(&c, 0, sizeof c); c.ContextFlags = CONTEXT_CONTROL;
                if (GetThreadContext(hs[i], &c)) {
                    MEMORY_BASIC_INFORMATION mbi;
                    uintptr_t sp = (uintptr_t)c.Rsp, end = sp + 65536;
                    if (VirtualQuery((void*)sp, &mbi, sizeof mbi) &&
                        (uintptr_t)mbi.BaseAddress + mbi.RegionSize < end)
                        end = (uintptr_t)mbi.BaseAddress + mbi.RegionSize;
                    int nk = 0;
                    fprintf(f, "K");
                    for (uintptr_t p = sp & ~(uintptr_t)7; p + 8 <= end && nk < 48; p += 8) {
                        const uint64_t v = *(const uint64_t*)p;
                        if (v >= base + 0x1000 && v < base + 0x40000000ull) { fprintf(f, " %llx", (unsigned long long)(v - base)); nk++; }
                    }
                    fprintf(f, "\n");
                }
                ResumeThread(hs[i]);
            }
            /* every sample of this thread as an image offset (or an absolute
             * address outside the image); prof_report.py aggregates */
            for (size_t k = 0; k < ns; k++) if (smp[k].t == (uint32_t)i) {
                const uint64_t r = smp[k].rip;
                if (r >= base && r < base + 0x40000000ull) fprintf(f, "S %llx\n", (unsigned long long)(r - base));
                else fprintf(f, "X %llx\n", (unsigned long long)r);
            }
        }
        fclose(f);
        fprintf(stderr, "[hostprof] wrote %zu samples to %s\n", ns, out);
    }
    free(smp);
    return 0;
}
#endif

/* ---------------------------------------------------------------------------
 * What the scaffold gives this file
 * -----------------------------------------------------------------------*/
extern "C" {
uint32_t ppu_load_elf(const char* path);      /* ELF -> guest RAM, returns entry OPD */
void     ppu_recomp_register(void);           /* generated: lifted table -> address map */
void     ppu_hle_init(void);                  /* firmware import NID -> HLE handler */
void     ppu_sysprx_register(void);           /* boot-critical CRT (sys_initialize_tls, ...) */
void     ppu_fs_register(void);               /* cellFs over the real game directory */
void     lv2_init_syscalls(void);             /* the lv2 syscall table */
int      ppu_run(uint32_t entry_opd, uint32_t stack_top);

/* This project's own: load whatever real system PRX modules the title needs
 * into guest RAM and register their exports. stubs.cpp has the empty version
 * a game with no lifted PRX wants. */
void     ps3_load_prx_modules(void);

extern const char* ppu_vfs_root;              /* host dir the PS3 mount points map into */
void     cellGame_init_from_paramsfo(const char* sfo_path);   /* cellGame.c: title id + CATEGORY */
void     ps3_host_quit(const char* why);      /* cellSysutil.c: REQUEST_EXITGAME, then exit 0 */

/* sys_ppu_thread.c: the main thread's stack, as sys_ppu_thread_get_stack_information
 * reports it. Left at 0 it names VM_STACK_BASE, the first created thread's stack. */
extern uint32_t g_ppu_main_stack_addr;
extern uint32_t g_ppu_main_stack_size;

/* The status the guest handed to sys_process_exit. A title that exits that way
 * never returns through ppu_run, so this is only read on the path where the
 * entry function unwound instead. */
extern int     g_sys_process_exit_called;
extern int32_t g_sys_process_exit_code;

/* Host-provided symbols the runtime and the HLE libraries link against. */
uint8_t* vm_base = nullptr;
extern uint32_t ppu_vm_size;                  /* ppu_loader.cpp: the OOB guard */

/* Guest-callback dispatch. g_ps3_guest_caller is the hook the HLE runtime
 * calls back into recompiled code through -- cellSysutil events and the GCM
 * vblank/flip handlers. ppu_guest_call does the OPD -> dispatch. */
typedef void (*ps3_guest_caller_fn)(uint32_t, uint64_t, uint64_t, uint64_t, uint64_t,
                                    uint64_t, uint64_t, uint64_t, uint64_t);
extern ps3_guest_caller_fn g_ps3_guest_caller;
uint64_t ppu_guest_call(uint32_t, uint64_t, uint64_t, uint64_t, uint64_t,
                        uint64_t, uint64_t, uint64_t, uint64_t);
void port_settings_network_startup(void);   /* LBPKRecomp: Settings > Network */

/* The GCM half of the frame clock. */
void     cellGcmTickVBlank(void);
void     cellGcmTickFlip(void);
int      cellGcm_take_flip_pending(void);
void     cellGcm_rsx_process_fifo(void);      /* drain get -> put */
unsigned cellGcm_fifo_get_off(void);       /* LBPKRecomp: walker position (IO offset) */
unsigned cellGcm_fifo_put_off(void);       /* guest put (IO offset) */
void     cellGcm_fifo_kick_wait(unsigned ms);
unsigned cellGcm_flip_request_count(void);
}

/* ---------------------------------------------------------------------------
 * RSX present backend
 * -----------------------------------------------------------------------*/
/* D3D12 on Windows, Metal on Apple, and the null backend's headless software
 * path anywhere else -- the same selection runtime/host/host_posix.c and the
 * toolkit's boot harness make. All three expose the same three entry points,
 * so the frame clock below is backend-agnostic. */
#if defined(_WIN32)
extern "C" int  rsx_d3d12_backend_init(uint32_t w, uint32_t h, const char* title);
extern "C" void rsx_d3d12_backend_present(void);
extern "C" int  rsx_d3d12_backend_pump_messages(void);
#  define rsx_backend_init    rsx_d3d12_backend_init
#  define rsx_backend_present rsx_d3d12_backend_present
#  define rsx_backend_pump    rsx_d3d12_backend_pump_messages
#  define RSX_BACKEND_NAME    "D3D12"
#elif defined(__APPLE__)
extern "C" int  rsx_metal_backend_init(uint32_t w, uint32_t h, const char* title);
extern "C" void rsx_metal_backend_present(void);
extern "C" int  rsx_metal_backend_pump_messages(void);
#  define rsx_backend_init    rsx_metal_backend_init
#  define rsx_backend_present rsx_metal_backend_present
#  define rsx_backend_pump    rsx_metal_backend_pump_messages
#  define RSX_BACKEND_NAME    "Metal"
#elif defined(PS3RECOMP_RSX_VULKAN)
extern "C" int  rsx_vulkan_backend_init(uint32_t w, uint32_t h, const char* title);
extern "C" void rsx_vulkan_backend_present(void);
extern "C" int  rsx_vulkan_backend_pump_messages(void);
#  define rsx_backend_init    rsx_vulkan_backend_init
#  define rsx_backend_present rsx_vulkan_backend_present
#  define rsx_backend_pump    rsx_vulkan_backend_pump_messages
#  define RSX_BACKEND_NAME    "Vulkan"
#else
extern "C" int  rsx_null_backend_init(uint32_t w, uint32_t h, const char* title);
extern "C" void rsx_null_backend_present(void);
extern "C" int  rsx_null_backend_pump_messages(void);
#  define rsx_backend_init    rsx_null_backend_init
#  define rsx_backend_present rsx_null_backend_present
#  define rsx_backend_pump    rsx_null_backend_pump_messages
#  define RSX_BACKEND_NAME    "null (headless software)"
#endif

/* ---------------------------------------------------------------------------
 * Configuration
 * -----------------------------------------------------------------------*/
/* The flat VM must span every region the PS3 memory map uses, not just the
 * game image: sys_ppu_thread_create puts thread stacks at 0xD0000000, so a
 * smaller arena makes every spawned thread's stack access out of bounds. */
#define VM_SIZE       0x100010000ull   /* the full 32-bit guest space + a 64K guard */
#define STACK_TOP     0x0FF00000u      /* main-thread stack, below the 0x10000000 segment */
#define STACK_SIZE    0x00100000u      /* what the main thread is told it has */
#define WINDOW_WIDTH  1280
#define WINDOW_HEIGHT 720

/* ---------------------------------------------------------------------------
 * Frame clock
 * -----------------------------------------------------------------------*/
/* On real hardware the RSX raises a vblank interrupt about 60 times a second
 * and that is what drives the game's frame loop. With no RSX it is synthesized
 * here: a host thread calls cellGcmTickVBlank/TickFlip, which invoke the
 * handlers the guest registered, and drains the GCM FIFO. Without this the
 * title initialises, registers its handlers and then waits forever.
 *
 * The ticks are driven off real elapsed time rather than off how long present()
 * took. A hidden or occluded window makes present block hard, and pacing the
 * ticks behind it paces the whole game behind it. */
static volatile LONG g_frames_presented = 0;

/* Frames handed to the backend at a guest FLIP boundary -- one per frame the
 * guest actually finished. The presents made before the guest's first flip, so
 * a fresh window is not left blank through a long boot, carry no guest frame
 * and are deliberately not counted. */
extern "C" unsigned ppu_boot_frames_presented(void)
{
    return (unsigned)g_frames_presented;
}

static void present_guest_frame(void)
{
    rsx_backend_present();
    /* This thread increments and guest threads read, so interlocked rather
     * than a volatile ++, which on arm64 is neither atomic nor a fence. */
    InterlockedIncrement(&g_frames_presented);
}

/* LBPKRecomp: frame_clock watchdog. frame_clock pumps the window's messages,
 * so when it stalls the picture freezes and the menu stops responding. It
 * records which step it is in; a watchdog thread reports a step that has not
 * finished for 3 s. PS3_NO_FC_WATCHDOG=1 disables it. */
static volatile LONG      g_fc_stage = 0;
static volatile ULONGLONG g_fc_stage_t = 0;
static const char* const  g_fc_stage_names[] = {
    "idle/sleep", "TickVBlank", "TickFlip", "present (tick)", "process_fifo (tick)",
    "present (outer)", "process_fifo (outer)", "pump", "present (flip)", "present (boot)" };
extern "C" const char* g_hle_inflight[];   /* ppu_hle.cpp: HLE each guest thread is inside */
extern "C" void ppu_report_guest_lrs(void); /* ppu_loader.cpp */
extern "C" void ppu_report_guest_stacks(void); /* ppu_loader.cpp (LBPKRecomp) */
extern "C" uint64_t ppu_guest_reg(uint32_t tid, int reg); /* ppu_loader.cpp (LBPKRecomp) */
extern "C" uint32_t g_sc_inflight[64];       /* ppu_loader.cpp: lv2 syscall each guest thread is inside */

/* Time spent per stage (QPC ticks) and pumps, reset every report. */
static volatile long long g_fc_acc[10];
static volatile long long g_fc_qpc0 = 0;
static volatile LONG      g_fc_pumps = 0;
static inline long long fc_qpc(void) { LARGE_INTEGER q; QueryPerformanceCounter(&q); return q.QuadPart; }
static inline void fc_stage(LONG n)
{
    long long q = fc_qpc();
    LONG prev = g_fc_stage;
    if (g_fc_qpc0 && prev >= 0 && prev < 10) g_fc_acc[prev] += q - g_fc_qpc0;
    g_fc_qpc0 = q;
    if (n == 7) InterlockedIncrement(&g_fc_pumps);
    g_fc_stage_t = GetTickCount64();
    InterlockedExchange(&g_fc_stage, n);
}
#define FC_STAGE(n) fc_stage(n)
static DWORD WINAPI fc_watchdog(LPVOID)
{
    LONG last_reported = -1; ULONGLONG last_t = 0;
    LARGE_INTEGER fq; QueryPerformanceFrequency(&fq);
    for (int sec = 1;; sec++) {
        Sleep(1000);
        /* PS3_DUMP_AT=20,40: at those seconds, report which HLE call each
         * guest thread is inside and every guest thread's lr -- the core of
         * boot_main.cpp's debug-console "threads", without the console. */
        { static const char* at = (const char*)1;
          if (at == (const char*)1) at = getenv("PS3_DUMP_AT");
          if (at) {
              char buf[16]; snprintf(buf, sizeof buf, "%d", sec);
              const char* q = at; int hit = 0;
              while (q && *q) { if (!strncmp(q, buf, strlen(buf)) && (q[strlen(buf)] == ',' || !q[strlen(buf)])) hit = 1;
                                q = strchr(q, ','); if (q) q++; }
              if (hit) {
                  fprintf(stderr, "[dump] t=%ds flips=%u -- guest threads inside an HLE:\n", sec, cellGcm_flip_request_count());
                  for (unsigned t = 0; t < 64u; t++)
                      if (g_hle_inflight[t]) fprintf(stderr, "[dump]   guest-tid %-3u in %s\n", t, g_hle_inflight[t]);
                  /* LBPKRecomp: and the lv2 syscall each one is blocked in, with
                   * r3..r5 (the object id, usually) -- a thread waiting on a
                   * queue, semaphore or event flag shows no HLE above. */
                  for (unsigned t = 0; t < 64u; t++)
                      if (g_sc_inflight[t]) fprintf(stderr, "[dump]   guest-tid %-3u in syscall %u r3=0x%llX r4=0x%llX r5=0x%llX\n",
                                                    t, g_sc_inflight[t], (unsigned long long)ppu_guest_reg(t, 3),
                                                    (unsigned long long)ppu_guest_reg(t, 4), (unsigned long long)ppu_guest_reg(t, 5));
                  fprintf(stderr, "[dump] guest threads, by guest lr:\n");
                  fflush(stderr);
                  ppu_report_guest_lrs();
                  if (getenv("PS3_DUMP_STACKS")) ppu_report_guest_stacks();
                  /* PS3_DUMP_FIND=tid:reg: every heap word equal to that register
                   * (who points at this object), with 32 bytes around it. */
                  { const char* f = getenv("PS3_DUMP_FIND");
                    extern uint8_t* vm_base;
                    if (f && *f && vm_base) {
                        char* e = NULL;
                        uint32_t tid = (uint32_t)strtoul(f, &e, 10);
                        int reg = (e && *e == ':') ? (int)strtoul(e + 1, &e, 10) : 3;
                        uint32_t v = (uint32_t)ppu_guest_reg(tid, reg);
                        if (e && *e == '+') v += (uint32_t)strtoul(e + 1, &e, 16);   /* tid:reg+off */
                        uint32_t be = ((v & 0xFF) << 24) | ((v & 0xFF00) << 8) | ((v >> 8) & 0xFF00) | (v >> 24);
                        int hits = 0;
                        for (uint32_t a = 0x11000000u; v && a < 0x20000000u && hits < 48; a += 4) {
                            if (*(const uint32_t*)(vm_base + a) != be) continue;
                            hits++;
                            fprintf(stderr, "[dump] find 0x%08X at 0x%08X:", v, a);
                            for (uint32_t q = (a & ~0xFu) - 0x10; q < (a & ~0xFu) + 0x30; q += 4)
                                fprintf(stderr, " %02X%02X%02X%02X", vm_base[q], vm_base[q+1], vm_base[q+2], vm_base[q+3]);
                            fprintf(stderr, "\n");
                        }
                        fprintf(stderr, "[dump] find 0x%08X: %d hit(s)\n", v, hits);
                    } }
                  /* PS3_DUMP_REGMEM=tid:reg:len[,...]: hexdump guest memory at a
                   * guest thread's register (e.g. 1:30:40 -- the object r30 of the
                   * main thread points at), for addresses that differ per run. */
                  { const char* m = getenv("PS3_DUMP_REGMEM");
                    extern uint8_t* vm_base;
                    while (m && *m && vm_base) {
                        char* e = NULL;
                        uint32_t tid = (uint32_t)strtoul(m, &e, 10);
                        int reg = (e && *e == ':') ? (int)strtoul(e + 1, &e, 10) : 3;
                        uint32_t len = (e && *e == ':') ? (uint32_t)strtoul(e + 1, &e, 16) : 0x40;
                        uint32_t a = (uint32_t)ppu_guest_reg(tid, reg);
                        fprintf(stderr, "[dump] tid%u r%d = 0x%08X\n", tid, reg, a);
                        for (uint32_t o = 0; a && o < len && len <= 0x1000; o += 16) {
                            fprintf(stderr, "[dump] mem %08X:", a + o);
                            for (int i = 0; i < 16; i += 4)
                                fprintf(stderr, " %02X%02X%02X%02X", vm_base[a+o+i], vm_base[a+o+i+1], vm_base[a+o+i+2], vm_base[a+o+i+3]);
                            fprintf(stderr, "\n");
                        }
                        m = e ? strchr(e, ',') : NULL; if (m) m++;
                    } }
                  /* PS3_DUMP_MEM=addr[:len],*addr[:len]: hexdump guest memory.
                   * "*addr" follows the big-endian u64 stored at addr first
                   * (a saved register / pointer) and dumps what it points to. */
                  { const char* m = getenv("PS3_DUMP_MEM");
                    extern uint8_t* vm_base;
                    while (m && *m && vm_base) {
                        int deref = (*m == '*'); if (deref) m++;
                        char* e = NULL;
                        uint32_t a = (uint32_t)strtoul(m, &e, 16), len = 0x40;
                        if (e && *e == ':') len = (uint32_t)strtoul(e + 1, &e, 16);
                        if (deref) {
                            uint64_t v = 0; for (int i = 0; i < 8; i++) v = (v << 8) | vm_base[a + i];
                            fprintf(stderr, "[dump] *0x%08X = 0x%016llX\n", a, (unsigned long long)v);
                            a = (uint32_t)v;
                        }
                        for (uint32_t o = 0; o < len && len <= 0x1000; o += 16) {
                            fprintf(stderr, "[dump] mem %08X:", a + o);
                            for (int i = 0; i < 16; i += 4)
                                fprintf(stderr, " %02X%02X%02X%02X", vm_base[a+o+i], vm_base[a+o+i+1], vm_base[a+o+i+2], vm_base[a+o+i+3]);
                            fprintf(stderr, "\n");
                        }
                        m = e ? strchr(e, ',') : NULL; if (m) m++;
                    } }
                  fflush(stderr);
              }
          } }
        static int stats = -1;
        if (stats < 0) stats = getenv("PS3_FC_STATS") ? 1 : 0;
        if (stats && sec % 5 == 0) {
            /* Throughput report: how often the window is pumped, and where the
             * frame thread's time goes (ms per 5 s). */
            long long acc[10]; for (int i = 0; i < 10; i++) { acc[i] = g_fc_acc[i]; g_fc_acc[i] = 0; }
            LONG pumps = InterlockedExchange(&g_fc_pumps, 0);
            fprintf(stderr, "[fc-stats] t=%ds pumps/s=%.1f ms:", sec, pumps / 5.0);
            for (int i = 0; i < 10; i++)
                if (acc[i] * 1000 / fq.QuadPart >= 50)
                    fprintf(stderr, " %s=%lld", g_fc_stage_names[i], acc[i] * 1000 / fq.QuadPart);
            fprintf(stderr, "\n"); fflush(stderr);
        }
        LONG s = g_fc_stage; ULONGLONG t = g_fc_stage_t, now = GetTickCount64();
        if (s != 0 && now - t > 3000 && !(s == last_reported && t == last_t)) {
            fprintf(stderr, "[fc-watchdog] frame_clock stuck in '%s' for %llu ms\n",
                    g_fc_stage_names[s], (unsigned long long)(now - t));
            fflush(stderr);
            last_reported = s; last_t = t;
        }
    }
    return 0;
}

static DWORD WINAPI frame_clock(LPVOID)
{
    if (!getenv("PS3_NO_FC_WATCHDOG")) CreateThread(NULL, 0, fc_watchdog, NULL, 0, NULL);
    const char* title = getenv("PS3_TITLE");
    if (!title || !*title) title = "LittleBigPlanet Karting Recompiled";   /* LBPKRecomp; PS3_TITLE overrides */

    int rsx_ok = (rsx_backend_init(WINDOW_WIDTH, WINDOW_HEIGHT, title) == 0);
    fprintf(stderr, "[rsx] %s backend init %s\n", RSX_BACKEND_NAME,
            rsx_ok ? "OK -- window open" : "FAILED");

    unsigned  last_flip = 0;
    ULONGLONG next_tick = GetTickCount64();

    /* LBPKRecomp: FC_FAST_POLL. The loop used to start with a flat Sleep(4).
     * LBP Karting's main thread polls RSX labels (cellGcmGetLabelAddress +
     * usleep(300)) for commands it has just put in the FIFO, so every pass the
     * walker slept through cost the game up to ~5 ms per wait -- the frame
     * thread sat idle ~30% of a race while the game waited on it. Now: walk
     * again at once while `put` is ahead of `get` and the last walk moved
     * `get` (it stops at an unsatisfied semaphore acquire, which is a reason
     * to wait, not spin); otherwise poll `put` for up to 0.5 ms, then wait on
     * the FIFO kick event for at most 1 ms. FC_FAST_POLL=0: the old Sleep(4). */
    static int fast_poll = -1;
    if (fast_poll < 0) { const char* e = getenv("FC_FAST_POLL"); fast_poll = (e && *e == '0') ? 0 : 1; }
    unsigned last_get = cellGcm_fifo_get_off();
    LARGE_INTEGER qf; QueryPerformanceFrequency(&qf);

    for (;;) {
        FC_STAGE(0);
        /* FC_FAST_POLL_AFTER=<flips>: keep the old sleep until the game has
         * flipped that many frames (default 0). Added while chasing boot
         * freezes (main thread on event flag 6) that turned out to come from
         * the lifted libsre policy modules, not from this loop. */
        static unsigned fast_after = 0xFFFFFFFFu;
        if (fast_after == 0xFFFFFFFFu) { const char* e = getenv("FC_FAST_POLL_AFTER"); fast_after = e ? (unsigned)strtoul(e, NULL, 10) : 0u; }
        if (!fast_poll || cellGcm_flip_request_count() < fast_after) Sleep(4);
        else {
            const unsigned g = cellGcm_fifo_get_off();
            const int moved = g != last_get;
            last_get = g;
            if (!(moved && cellGcm_fifo_put_off() != g)) {
                LARGE_INTEGER t0, t; QueryPerformanceCounter(&t0);
                const long long spin = qf.QuadPart / 2000;   /* 0.5 ms */
                int woke = 0;
                do {
                    if (cellGcm_fifo_put_off() != g) { woke = 1; break; }
                    SwitchToThread();
                    QueryPerformanceCounter(&t);
                } while (t.QuadPart - t0.QuadPart < spin);
                if (!woke) cellGcm_fifo_kick_wait(1);
            }
        }
        ULONGLONG now = GetTickCount64();

        int fired = 0;
        while ((long long)(now - next_tick) >= 0 && fired < 240) {
            FC_STAGE(1); cellGcmTickVBlank();
            FC_STAGE(2); cellGcmTickFlip();
            /* Present a pending flip BEFORE draining any further. The flip
             * fires at a get==put frame boundary on the guest thread, so the
             * batch held right now is exactly the completed frame; presenting
             * after the drain races the guest's next-frame writes and shows a
             * mixed one. */
            if (rsx_ok && cellGcm_take_flip_pending()) {
                FC_STAGE(3); present_guest_frame();
                last_flip = cellGcm_flip_request_count();
            }
            /* Drain the FIFO every tick. This is what writes the RSX sync-fence
             * labels the game's per-frame logic blocks on, so it has to keep
             * advancing at 60 Hz even while present() throttles. */
            if (rsx_ok) { FC_STAGE(4); cellGcm_rsx_process_fifo(); }
            next_tick += 16;             /* ~60 Hz */
            fired++;
        }
        if (fired >= 240) next_tick = now;   /* fell too far behind -- resync */

        /* Drain at the outer cadence too, not only on the 16 ms tick: titles
         * fence every render pass on a label the drain writes, and one wave of
         * those at 16 ms apiece paces the guest into single-figure frame rates.
         * The real RSX writes them in microseconds. */
        if (rsx_ok) {
            if (cellGcm_take_flip_pending()) {
                FC_STAGE(5); present_guest_frame();
                last_flip = cellGcm_flip_request_count();
            }
            FC_STAGE(6); cellGcm_rsx_process_fifo();

            FC_STAGE(7);
            if (rsx_backend_pump() != 0) {
                rsx_ok = 0;              /* window closed */
                /* ...so quit, as the console's Quit Game does, instead of
                 * leaving the game running with no window. */
                ps3_host_quit("window closed");
                continue;
            }
            /* Present on a guest flip. A present on a fixed clock can catch the
             * drain mid-frame and flash a partial one. Before the first flip
             * present freely, so the window is not blank during boot. */
            unsigned fc = cellGcm_flip_request_count();
            if (fc != last_flip) {
                FC_STAGE(8); present_guest_frame();
                last_flip = fc;
            } else if (fc == 0) {
                FC_STAGE(9); rsx_backend_present();
            }
        }
    }
    return 0;
}

/* ---------------------------------------------------------------------------
 * VFS root
 * -----------------------------------------------------------------------*/
/* Derive the directory holding PS3_GAME from the EBOOT path
 * <root>/PS3_GAME/USRDIR/EBOOT.elf -> <root>. $PS3_VFS_ROOT overrides. */
static char s_vfs_root[1024];

static void derive_vfs_root(const char* eboot)
{
    const char* env = getenv("PS3_VFS_ROOT");
    if (env && *env) { ppu_vfs_root = env; return; }

    strncpy(s_vfs_root, eboot, sizeof s_vfs_root - 1);
    for (char* p = s_vfs_root; *p; p++) if (*p == '\\') *p = '/';
    /* strip EBOOT.elf, USRDIR and PS3_GAME */
    for (int i = 0; i < 3; i++) { char* s = strrchr(s_vfs_root, '/'); if (s) *s = 0; }
    if (!s_vfs_root[0]) strcpy(s_vfs_root, ".");
    ppu_vfs_root = s_vfs_root;
}

/* ---------------------------------------------------------------------------
 * Guest VM
 * -----------------------------------------------------------------------*/
#ifdef _WIN32
/* Demand-paging for the flat VM: reserve the whole 4 GB guest space, which
 * costs no commit, and commit each 64 KB page on first access. Every 32-bit
 * guest offset is then valid, so a garbage guest pointer reads zero instead of
 * killing the process. Faults outside the arena fall through untouched. */
static LONG WINAPI vm_commit_veh(EXCEPTION_POINTERS* ep)
{
    if (ep->ExceptionRecord->ExceptionCode == EXCEPTION_ACCESS_VIOLATION) {
        ULONG_PTR fault = ep->ExceptionRecord->ExceptionInformation[1];
        uintptr_t base  = (uintptr_t)vm_base;
        if (vm_base && fault >= base && fault < base + VM_SIZE) {
            void* page = (void*)(fault & ~(uintptr_t)0xFFFF);
            if (VirtualAlloc(page, 0x10000, MEM_COMMIT, PAGE_READWRITE))
                return EXCEPTION_CONTINUE_EXECUTION;
        }
    }
    return EXCEPTION_CONTINUE_SEARCH;
}
#endif

#ifdef _WIN32
/* LBPKRecomp: WRITE_TRAP=<guest hex addr>[,<count>[,<delay s>]] -- make the 64 KB guest
 * page holding that address read-only and log every write fault to it (host
 * thread, RIP as an image RVA for prof_report-style naming, guest address),
 * re-arming after each through a single step. Catches every writer: lifted
 * PPU stores, HLE memcpy, SPU DMA, the RSX emulation. */
extern "C" unsigned int ppu_prof_resolve_host(void*);
extern "C" unsigned long g_rsx_render_tid;
static volatile LONG s_wt_on = 0, s_wt_left = 0;
static uintptr_t s_wt_page = 0;
static uintptr_t s_wt_size = 0x10000;
static DWORD s_wt_tid = 0;
static DWORD s_wt_prot = PAGE_READONLY;   /* TRAP_READS=1: PAGE_NOACCESS, reads fault too */
static LONG WINAPI wtrap_veh(EXCEPTION_POINTERS* ep)
{
    if (!s_wt_on) return EXCEPTION_CONTINUE_SEARCH;
    const DWORD code = ep->ExceptionRecord->ExceptionCode;
    if (code == EXCEPTION_ACCESS_VIOLATION && (ep->ExceptionRecord->ExceptionInformation[0] == 1 ||
        (s_wt_prot == PAGE_NOACCESS && ep->ExceptionRecord->ExceptionInformation[0] == 0))) {
        const uintptr_t a = ep->ExceptionRecord->ExceptionInformation[1];
        if (a >= s_wt_page && a < s_wt_page + s_wt_size) {
            DWORD old;
            VirtualProtect((void*)s_wt_page, s_wt_size, PAGE_READWRITE, &old);
            if (GetCurrentThreadId() == g_rsx_render_tid && !getenv("TRAP_OWN")) {   /* our renderer: not the guest */
                s_wt_tid = GetCurrentThreadId(); ep->ContextRecord->EFlags |= 0x100;
                return EXCEPTION_CONTINUE_EXECUTION;
            }
            const uintptr_t base = (uintptr_t)GetModuleHandleA(NULL);
            fprintf(stderr, "[wtrap] %s guest 0x%08llX host tid %lu rip rva 0x%llX (t=%llu ms)\n",
                    ep->ExceptionRecord->ExceptionInformation[0] ? "write" : "read",
                    (unsigned long long)(a - (uintptr_t)vm_base), GetCurrentThreadId(),
                    (unsigned long long)(ep->ContextRecord->Rip - base), (unsigned long long)GetTickCount64());
            { HMODULE hm = NULL; char mn[MAX_PATH] = "?"; PWSTR td = NULL;
              if (GetModuleHandleExA(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
                                     (LPCSTR)ep->ContextRecord->Rip, &hm) && hm)
                  GetModuleFileNameA(hm, mn, sizeof mn);
              GetThreadDescription(GetCurrentThread(), &td);
              fprintf(stderr, "[wtrap]   in %s +0x%llX thread '%ls' rsp-ret %llX%c", mn,
                      (unsigned long long)(ep->ContextRecord->Rip - (uintptr_t)hm), td ? td : L"",
                      (unsigned long long)(*(uintptr_t*)ep->ContextRecord->Rsp - base), 10);
              if (td) LocalFree(td); }
            if (InterlockedDecrement(&s_wt_left) > 0) {
                s_wt_tid = GetCurrentThreadId();
                ep->ContextRecord->EFlags |= 0x100;   /* single step, then re-arm */
            } else s_wt_on = 0;
            return EXCEPTION_CONTINUE_EXECUTION;
        }
    }
    if (code == EXCEPTION_SINGLE_STEP && s_wt_tid == GetCurrentThreadId()) {
        DWORD old;
        VirtualProtect((void*)s_wt_page, s_wt_size, s_wt_prot, &old);
        s_wt_tid = 0;
        return EXCEPTION_CONTINUE_EXECUTION;
    }
    return EXCEPTION_CONTINUE_SEARCH;
}
extern "C" void (*g_rtwb_hook)(int);
extern "C" unsigned int ppu_prof_resolve_host(void*);
/* Our own GPU read-back writes the trapped page byte by byte: pause around it. */
static void wtrap_pause(int on)
{
    if (!s_wt_page || !s_wt_left) return;
    DWORD old;
    if (on) { s_wt_on = 0; VirtualProtect((void*)s_wt_page, s_wt_size, PAGE_READWRITE, &old); }
    else    { VirtualProtect((void*)s_wt_page, s_wt_size, s_wt_prot, &old); s_wt_on = 1; }
}
static void wtrap_arm(void)
{
    const char* e = getenv("WRITE_TRAP");
    if (!e || !vm_base) return;
    char* d; const unsigned long long ga = strtoull(e, &d, 16);
    const long n = (*d == ',') ? atol(d + 1) : 50;
    { const char* z = getenv("WRITE_TRAP_PAGE"); if (z && atol(z) >= 4096) s_wt_size = (uintptr_t)atol(z); }
    s_wt_page = ((uintptr_t)vm_base + (uintptr_t)ga) & ~(s_wt_size - 1);
    VirtualAlloc((void*)s_wt_page, s_wt_size, MEM_COMMIT, PAGE_READWRITE);
    g_rtwb_hook = wtrap_pause;
    AddVectoredExceptionHandler(1, wtrap_veh);
    { const char* r = getenv("TRAP_READS"); if (r && *r == '1') s_wt_prot = PAGE_NOACCESS; }
    s_wt_left = n; s_wt_on = 1;
    DWORD old; VirtualProtect((void*)s_wt_page, s_wt_size, s_wt_prot, &old);
    fprintf(stderr, "[wtrap] armed on guest page 0x%08llX (%ld hits)\n",
            (unsigned long long)(s_wt_page - (uintptr_t)vm_base), n);
}
static DWORD WINAPI wtrap_thread(LPVOID)
{
    const char* e = getenv("WRITE_TRAP");
    const char* c = e ? strchr(e, ',') : NULL; c = c ? strchr(c + 1, ',') : NULL;
    if (c) Sleep((DWORD)(atol(c + 1) * 1000));
    wtrap_arm();
    return 0;
}
/* LBPKRecomp: GUEST_DUMP=<seconds>,<file> -- write every committed page of the
 * guest address space as records {u32 guest addr, u32 len, bytes} once. */
static DWORD WINAPI gdump_thread(LPVOID)
{
    const char* e = getenv("GUEST_DUMP");
    if (!e) return 0;
    char* d; const long sec = strtol(e, &d, 10);
    if (*d != ',') return 0;
    Sleep((DWORD)(sec * 1000));
    FILE* f = fopen(d + 1, "wb");
    if (!f) return 0;
    unsigned long long tot = 0;
    const uintptr_t lo = (uintptr_t)vm_base, hi = lo + 0x100000000ull;
    for (uintptr_t a = lo; a < hi; ) {
        MEMORY_BASIC_INFORMATION mi;
        if (!VirtualQuery((void*)a, &mi, sizeof mi)) break;
        uintptr_t end = (uintptr_t)mi.BaseAddress + mi.RegionSize;
        if (end > hi) end = hi;
        if (mi.State == MEM_COMMIT && !(mi.Protect & (PAGE_NOACCESS | PAGE_GUARD))) {
            for (uintptr_t p = a; p < end; p += 0x100000) {
                const uint32_t ga = (uint32_t)(p - lo);
                const uint32_t len = (uint32_t)((end - p) < 0x100000 ? (end - p) : 0x100000);
                fwrite(&ga, 4, 1, f); fwrite(&len, 4, 1, f); fwrite((void*)p, 1, len, f);
                tot += len;
            }
        }
        a = end;
    }
    fclose(f);
    fprintf(stderr, "[gdump] wrote %llu MB of guest memory to %s\n", tot >> 20, d + 1);
    return 0;
}
#endif

static bool alloc_guest_vm(void)
{
#ifdef _WIN32
    AddVectoredExceptionHandler(1, vm_commit_veh);
    vm_base = (uint8_t*)VirtualAlloc(NULL, VM_SIZE, MEM_RESERVE, PAGE_READWRITE);
    ppu_vm_size = 0;              /* the whole space is backed; no OOB guard needed */
#else
    /* No vectored exception handlers off Windows, so the arena is mapped up
     * front and lazily backed by the OS: only pages the title touches cost
     * anything. It spans the whole 32-bit space plus the guard, as on Windows.
     * It used to stop below 0xE0000000, but the raw SPU windows (local store
     * and problem-state registers, runtime/spu/spu_raw.c) live from there up.
     * Every load and store a title made into one was reported as an
     * out-of-bounds access and dropped, so a raw SPU was never loaded or
     * started, and sys_raw_spu_create, which clears the registers through
     * vm_base directly, wrote past the end of the mapping. With the whole
     * space backed, ppu_vm_size 0 also gives the loader's bounds check the
     * one-compare fast path Windows already has.
     *
     * mmap, not calloc: vm_commit() hands vm_base + addr to mprotect, which
     * takes page-aligned addresses only. glibc serves an allocation this big
     * from its own mmap chunk and returns a pointer 16 bytes past the page
     * start, so every commit failed with EINVAL and sys_memory_allocate
     * answered ENOMEM to every call. mmap's base is page-aligned and zeroed. */
    void* p = mmap(NULL, VM_SIZE, PROT_READ | PROT_WRITE,
                   MAP_PRIVATE | MAP_ANONYMOUS | MAP_NORESERVE, -1, 0);
    vm_base = (p == MAP_FAILED) ? nullptr : (uint8_t*)p;
    ppu_vm_size = 0;              /* the whole space is backed; no OOB guard needed */
#endif
    return vm_base != nullptr;
}

/* ---------------------------------------------------------------------------
 * Main
 * -----------------------------------------------------------------------*/
static void harness_guest_caller(uint32_t opd, uint64_t a0, uint64_t a1,
                                 uint64_t a2, uint64_t a3, uint64_t a4,
                                 uint64_t a5, uint64_t a6, uint64_t a7)
{
    ppu_guest_call(opd, a0, a1, a2, a3, a4, a5, a6, a7);
}

/* ---------------------------------------------------------------------------
 * Running the guest
 * -----------------------------------------------------------------------*/
#if defined(__APPLE__)
/* AppKit only runs on the process's main thread. The Metal backend creates
 * its window and pumps its events with dispatch_sync onto the main queue
 * when it is called from any other thread, as it is from the frame clock.
 * With the guest on the main thread nothing ever serviced that queue: the
 * frame clock blocked in its first rsx_backend_init, no vblank or flip was
 * ever delivered and the FIFO never drained. A title that waits for a flip
 * hangs there. So the guest runs on a thread of its own, with the same
 * 256 MB host stack every guest thread gets (sys_ppu_thread.c), and the
 * main thread turns the run loop until ppu_run returns. Headless runs never
 * touch the main queue, which is why CI does not see the difference. */
struct guest_run { uint32_t entry, stack_top; int rc; volatile int done; };

static void* guest_thread(void* arg)
{
    guest_run* g = (guest_run*)arg;
    g->rc = ppu_run(g->entry, g->stack_top);
    __atomic_store_n(&g->done, 1, __ATOMIC_RELEASE);
    CFRunLoopStop(CFRunLoopGetMain());
    return nullptr;
}

static int run_guest(uint32_t entry, uint32_t stack_top)
{
    static guest_run g;
    g.entry = entry; g.stack_top = stack_top; g.rc = 0; g.done = 0;
    pthread_attr_t attr;
    pthread_attr_init(&attr);
    pthread_attr_setstacksize(&attr, 256u * 1024u * 1024u);
    pthread_t th;
    int err = pthread_create(&th, &attr, guest_thread, &g);
    pthread_attr_destroy(&attr);
    if (err != 0) {
        fprintf(stderr, "[boot] could not start the guest thread (%d)\n", err);
        return -1;
    }
    /* Short slices: CFRunLoopStop only ends a run that is already going. */
    while (!__atomic_load_n(&g.done, __ATOMIC_ACQUIRE))
        CFRunLoopRunInMode(kCFRunLoopDefaultMode, 0.05, false);
    pthread_join(th, nullptr);
    return g.rc;
}
#else
static int run_guest(uint32_t entry, uint32_t stack_top) { return ppu_run(entry, stack_top); }
#endif

/* LBPKRecomp: name the thread that overflows its stack. The handler runs on
 * the faulting thread with only the guard page's few KB left, so it formats
 * into a static buffer and writes with WriteFile -- no CRT stdio. The host
 * tid matches the "[THREAD n] host thread started ... hosttid=" log lines. */
static LONG CALLBACK lbpk_crash_handler(PEXCEPTION_POINTERS ep)
{
    const DWORD code = ep->ExceptionRecord->ExceptionCode;
    if (code != EXCEPTION_STACK_OVERFLOW && code != EXCEPTION_ACCESS_VIOLATION)
        return EXCEPTION_CONTINUE_SEARCH;
    static volatile LONG once = 0;
    if (code == EXCEPTION_STACK_OVERFLOW && InterlockedExchange(&once, 1)) return EXCEPTION_CONTINUE_SEARCH;
    if (code == EXCEPTION_ACCESS_VIOLATION && !getenv("PS3_REPORT_AV")) return EXCEPTION_CONTINUE_SEARCH;
    static char buf[256];
    const uintptr_t exe = (uintptr_t)GetModuleHandleA(NULL);
    const uintptr_t rip = (uintptr_t)ep->ExceptionRecord->ExceptionAddress;
    int n = wsprintfA(buf, "[crash] %s on host tid %lu, rip=exe+0x%lX rsp=%p\r\n",
                      code == EXCEPTION_STACK_OVERFLOW ? "STACK OVERFLOW" : "ACCESS VIOLATION",
                      GetCurrentThreadId(), (unsigned long)(rip - exe), (void*)ep->ContextRecord->Rsp);
    DWORD w; WriteFile(GetStdHandle(STD_ERROR_HANDLE), buf, (DWORD)n, &w, NULL);
    return EXCEPTION_CONTINUE_SEARCH;
}

/* LBPKRecomp: a crash nobody handled (the guest-VM commit handler and the
 * reporter above both pass on it). Say where, and write a minidump to
 * $PS3_CRASH_DIR (default <work folder>\crashes: $LBPK_BUILD_DIR, else the
 * folder above the exe's, which is <work folder>\build) so an intermittent
 * crash leaves evidence. rip is an exe offset; py port/prof_report.py's map
 * file (build/LBPKRecomp.map) names the function. */
static LONG WINAPI lbpk_unhandled(PEXCEPTION_POINTERS ep)
{
    static volatile LONG once = 0;
    if (InterlockedExchange(&once, 1)) return EXCEPTION_CONTINUE_SEARCH;
    const uintptr_t exe = (uintptr_t)GetModuleHandleA(NULL);
    const uintptr_t rip = (uintptr_t)ep->ExceptionRecord->ExceptionAddress;
    static char buf[512];
    const char* dir = getenv("PS3_CRASH_DIR");
    static char defdir[MAX_PATH + 16];
    if (!dir || !*dir) {
        const char* work = getenv("LBPK_BUILD_DIR");
        if (work && *work) wsprintfA(defdir, "%s\\crashes", work);
        else {
            GetModuleFileNameA(NULL, defdir, MAX_PATH);
            char* s = strrchr(defdir, '\\'); if (s) *s = 0;          /* <work>\build */
            s = strrchr(defdir, '\\'); if (s) *s = 0;                /* <work> */
            lstrcatA(defdir, "\\crashes");
        }
        dir = defdir;
    }
    CreateDirectoryA(dir, NULL);
    SYSTEMTIME st; GetLocalTime(&st);
    static char path[600];
    wsprintfA(path, "%s\\crash_%04u%02u%02u_%02u%02u%02u.dmp", dir, st.wYear, st.wMonth, st.wDay,
              st.wHour, st.wMinute, st.wSecond);
    int n = wsprintfA(buf, "[fatal] exception 0x%08lX on host tid %lu, rip=exe+0x%lX (fault address %p); minidump %s\r\n",
                      ep->ExceptionRecord->ExceptionCode, GetCurrentThreadId(), (unsigned long)(rip - exe),
                      ep->ExceptionRecord->NumberParameters >= 2 ? (void*)ep->ExceptionRecord->ExceptionInformation[1] : NULL,
                      path);
    DWORD w; WriteFile(GetStdHandle(STD_ERROR_HANDLE), buf, (DWORD)n, &w, NULL);
    typedef BOOL (WINAPI *MDWD)(HANDLE, DWORD, HANDLE, int, void*, void*, void*);
    HMODULE dbg = LoadLibraryA("dbghelp.dll");
    MDWD mdwd = dbg ? (MDWD)GetProcAddress(dbg, "MiniDumpWriteDump") : NULL;
    HANDLE f = CreateFileA(path, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (mdwd && f != INVALID_HANDLE_VALUE) {
        struct { DWORD tid; PEXCEPTION_POINTERS ep; BOOL client; } mei = { GetCurrentThreadId(), ep, FALSE };
        mdwd(GetCurrentProcess(), GetCurrentProcessId(), f, 0x00000040 /* MiniDumpWithIndirectlyReferencedMemory */,
             &mei, NULL, NULL);
    }
    if (f != INVALID_HANDLE_VALUE) CloseHandle(f);
    return EXCEPTION_CONTINUE_SEARCH;
}

int main(int argc, char** argv)
{
    AddVectoredExceptionHandler(1, lbpk_crash_handler);
    SetUnhandledExceptionFilter(lbpk_unhandled);
    /* LBPKRecomp: stdout unbuffered. Redirected to a file it is block-buffered,
     * and a run that is stopped (or hangs and gets killed) loses its last few
     * KB -- exactly the part that says where it stopped. */
    setvbuf(stdout, NULL, _IONBF, 0);
    /* LBPKRecomp: the ELF is the first argument that isn't a flag, so
     * "-debug" (shows the Tools menu, see port_settings_debug) can go before
     * or after it. */
    const char* elf_path = NULL;
    for (int i = 1; i < argc && !elf_path; i++)
        if (argv[i][0] != '-' && _stricmp(argv[i], "/debug") != 0) elf_path = argv[i];
    if (!elf_path) {
        printf("usage: %s <PPU ELF> [-debug]\n", argv[0]);
        return 2;
    }

#ifdef _WIN32
#pragma comment(lib, "winmm.lib")
    /* 1 ms timer resolution. The default granularity is about 15.6 ms, which
     * inflates every shorter wait the title makes and throttles the whole
     * thing. POSIX timers are already fine-grained. */
    timeBeginPeriod(1);
    setvbuf(stdout, NULL, _IONBF, 0);   /* unbuffered: do not lose prints on a kill */
#endif

    printf("=== ps3recomp game runner ===\n");

    if (!alloc_guest_vm()) {
        fprintf(stderr, "ERROR: could not allocate the guest address space\n");
        return 1;
    }

    uint32_t entry = ppu_load_elf(elf_path);
    if (!entry) {
        fprintf(stderr, "ERROR: could not load %s\n", elf_path);
        return 1;
    }

    derive_vfs_root(elf_path);
    printf("[boot] VFS root: %s\n", ppu_vfs_root);
#ifdef _WIN32
    if (getenv("WRITE_TRAP")) CreateThread(NULL, 0, wtrap_thread, NULL, 0, NULL);
    if (getenv("GUEST_DUMP")) CreateThread(NULL, 0, gdump_thread, NULL, 0, NULL);
    if (getenv("HOST_PROF")) CreateThread(NULL, 0, host_prof_thread, NULL, 0, NULL);
#endif

    /* PARAM.SFO is deliberately NOT read (unlike ps3recomp's boot_main.cpp):
     * its CATEGORY "HG" makes cellGameBootCheck report an HDD game, and LBP
     * Karting then starts its DRM manager, which needs the NPDRM licence of
     * DRM-*.EDAT (a key derived from the user's .rap) and exits without it.
     * Booted as a disc game it skips that check, but its $(InstallDir) content
     * catalogue then lives under NPUA80848_INST: see the README (vfs setup). */

    ppu_recomp_register();   /* lifted function table -> address map */
    ps3_load_prx_modules();  /* this game's lifted system PRX, if it has any */
    ppu_hle_init();          /* firmware import NID -> HLE handlers */
    ppu_sysprx_register();   /* boot-critical CRT */
    ppu_fs_register();       /* cellFs over the game directory */
    lv2_init_syscalls();     /* the lv2 syscall table */

    /* Install the guest-callback hook, then start the frame clock. It no-ops
     * until the title registers its vblank and flip handlers during init. */
    g_ps3_guest_caller = harness_guest_caller;
    { DWORD fc_tid = 0;
      CreateThread(NULL, 4u * 1024 * 1024, frame_clock, NULL, 0, &fc_tid);
      fprintf(stderr, "[boot] frame_clock host tid %lu, main host tid %lu\n", fc_tid, GetCurrentThreadId()); }

    /* LBPKRecomp: Settings > Network (offline / local psnr server / custom
     * server), before the title's first network or NP call reads it. */
    port_settings_network_startup();

    printf("\n[boot] dispatching entry OPD 0x%08X (stack top 0x%08X)\n\n",
           entry, STACK_TOP);

    /* A title that reads its own stack bounds (to find data its parent left
     * below the top, say) gets the stack it really runs on. */
    g_ppu_main_stack_addr = STACK_TOP - STACK_SIZE;
    g_ppu_main_stack_size = STACK_SIZE;

    int rc = run_guest(entry, STACK_TOP);
    printf("\n[boot] ppu_run returned %d (entry function unwound)\n", rc);

    /* A title that called sys_process_exit never reaches this line: that path
     * ends in the host exit(). Getting here means the entry function returned
     * instead, so hand back the status the guest published if it published
     * one. Returning a hardcoded 0 would report success for a run that never
     * got anywhere. */
    return g_sys_process_exit_called ? (int)g_sys_process_exit_code : 0;
}
