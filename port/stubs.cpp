/*
 * ps3recomp game project -- game-specific hooks and overrides.
 *
 * main.cpp is the runner and is game-agnostic. This file is where a port puts
 * everything that is not: the PRX loading hook it must answer, overrides for
 * firmware functions the HLE library gets wrong for this title, and patches
 * over recompiled code.
 *
 * It starts out as the empty version of all of that, which is what a game with
 * no lifted PRX and no overrides needs.
 */

#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <cstdint>

#include "ps3emu/ps3types.h"
#include "ps3emu/error_codes.h"

/* ---------------------------------------------------------------------------
 * PRX loading
 *
 * main.cpp calls this once, after the lifted function table is registered and
 * vm_base is live, before the game runs. A title that lifts a real system PRX
 * -- libsre, which is cellSpurs and cellSync -- loads its image into guest RAM
 * here and registers its exports. Most ports never need to: the HLE library
 * answers those modules instead.
 * -----------------------------------------------------------------------*/

/* LBPKRecomp: Sony's own libsre (SPURS + cellSync), lifted (firmware LLE,
 * docs/FIRMWARE_LLE.md). ps3recomp's HLE SPURS models the taskset, its LF
 * queues and job chains by hand, and this title ran into three of its gaps
 * (task completion, unlifted job dispatch, an LF-queue layout that is not
 * CellSyncLFQueue's). With libsre loaded, ps3_hle_call finds every cellSpurs /
 * cellSync NID libsre exports through prx_resolve_export and runs Sony's code.
 *
 * Built only when the port is configured with LBPK_PRX_DIR (the lifted libsre
 * stays outside the repository: it is derived from your firmware). The
 * relocated image is read at start-up from $LBPK_LIBSRE_IMAGE (default
 * <work folder>/libsre/libsre_image.bin: $LBPK_BUILD_DIR, else the folder
 * above the exe's). PS3_HLE_SPURS=1 keeps the HLE. */
#ifdef LBPK_HAVE_LIBSRE
#include "../tools/ps3recomp/runtime/prx/prx_loader.h"
#include <windows.h>
extern "C" {
extern uint8_t* vm_base;
typedef struct { uint64_t addr; void (*func)(void*); const char* name; } lbpk_func_entry;
extern const lbpk_func_entry libsre_function_table[];
extern const uint64_t        libsre_function_table_count;
extern const prx_export      libsre_exports[];
extern const uint32_t        libsre_export_count;
extern const uint32_t        libsre_load_base;
void ppu_register_function(uint64_t addr, void (*fn)(void*));
}
static void lbpk_prx_register(uint32_t guest_addr, void (*host)(void*))
{
    ppu_register_function(guest_addr, host);
}
#endif

extern "C" void ps3_load_prx_modules(void)
{
#ifdef LBPK_HAVE_LIBSRE
    if (std::getenv("PS3_HLE_SPURS")) {
        std::fprintf(stderr, "[prx] PS3_HLE_SPURS set: libsre not loaded, SPURS stays HLE\n");
        return;
    }
    const char* path = std::getenv("LBPK_LIBSRE_IMAGE");
    static char defpath[MAX_PATH + 40];
    if (!path || !*path) {
        const char* work = std::getenv("LBPK_BUILD_DIR");
        if (work && *work) std::snprintf(defpath, sizeof defpath, "%s\\libsre\\libsre_image.bin", work);
        else {
            GetModuleFileNameA(NULL, defpath, MAX_PATH);
            char* s = std::strrchr(defpath, '\\'); if (s) *s = 0;    /* <work>\build */
            s = std::strrchr(defpath, '\\'); if (s) *s = 0;          /* <work> */
            std::strncat(defpath, "\\libsre\\libsre_image.bin", sizeof defpath - std::strlen(defpath) - 1);
        }
        path = defpath;
    }
    uint32_t size = 0;
    uint8_t* image = prx_image_load_file(path, &size);
    if (!image) {
        std::fprintf(stderr, "[prx] could not read %s -- SPURS stays HLE\n", path);
        return;
    }
    /* The guest window is reserved, not committed: commit the module's pages. */
    if (!VirtualAlloc(vm_base + libsre_load_base, (size + 0xFFFFu) & ~0xFFFFu, MEM_COMMIT, PAGE_READWRITE)) {
        std::fprintf(stderr, "[prx] could not commit guest 0x%08X+0x%X -- SPURS stays HLE\n", libsre_load_base, size);
        std::free(image);
        return;
    }
    prx_module m = {};
    m.name = "libsre";
    m.base = libsre_load_base;
    m.image = image;
    m.image_size = size;
    m.funcs = reinterpret_cast<const prx_func_entry*>(libsre_function_table);
    m.func_count = libsre_function_table_count;
    m.exports = libsre_exports;
    m.export_count = libsre_export_count;
    prx_load_result r = prx_load_module(&m, lbpk_prx_register);
    std::fprintf(stderr, "[prx] libsre %s: %u functions at 0x%08X (%u bytes), %u exports registered\n",
                 r.ok ? "loaded" : "FAILED", r.funcs_registered, r.base, r.image_size, prx_export_registry_count());
    std::free(image);   /* copied into guest RAM */
#endif
}

/* ---------------------------------------------------------------------------
 * LBPKRecomp: guest setjmp/longjmp across lifted host frames (lbpk_setjmp.h).
 *
 * Per thread, a small table of host jump buffers keyed by the guest jump
 * buffer. A setjmp for a key already in the table reuses its slot (the same
 * stack frame calling setjmp again); a new key takes the least recently armed
 * slot. lbpk_longjmp jumps to the slot for its key, if there is one, without
 * unwinding the host frames in between: they are lifted code and runtime C
 * with nothing to clean up, as in the SPU runtime's spu_jmp_no_unwind.
 * LBPK_SJ_TRACE=1 logs the first jumps.
 * -----------------------------------------------------------------------*/
#include <cstdlib>
#include <cstdint>
#include "lbpk_setjmp.h"

#if defined(_MSC_VER)
#define LBPK_TLS __declspec(thread)
#else
#define LBPK_TLS __thread
#endif

extern "C" LBPK_TLS void (*g_trampoline_fn)(void*);

namespace {
struct SjSlot { uint32_t key; uint32_t stamp; jmp_buf buf; };
constexpr int kSjSlots = 64;
LBPK_TLS SjSlot s_sj[kSjSlots];
LBPK_TLS uint32_t s_sj_clock;
}

extern "C" jmp_buf* lbpk_sj_slot(uint32_t key)
{
    int pick = 0;
    for (int i = 0; i < kSjSlots; i++) {
        if (s_sj[i].key == key) { pick = i; goto found; }
        if (s_sj[i].stamp < s_sj[pick].stamp) pick = i;
    }
found:
    s_sj[pick].key = key;
    s_sj[pick].stamp = ++s_sj_clock;
    return &s_sj[pick].buf;
}

extern "C" void lbpk_sj_armed(jmp_buf* b)
{
#if defined(_WIN64) && defined(_MSC_VER)
    reinterpret_cast<_JUMP_BUFFER*>(b)->Frame = 0;   /* restore registers, no RtlUnwindEx */
#else
    (void)b;
#endif
}

extern "C" void lbpk_longjmp(uint32_t key, struct ppu_context* ctx)
{
    (void)ctx;
    for (int i = 0; i < kSjSlots; i++) {
        if (s_sj[i].key != key || !s_sj[i].stamp) continue;
        static int trace = -1;
        if (trace < 0) trace = std::getenv("LBPK_SJ_TRACE") ? 1 : 0;
        static int n = 0;
        if (trace && n < 32) { n++;
            std::fprintf(stderr, "[lbpk-sj] guest longjmp to buf 0x%08X: resuming the setjmp frame\n", key); }
        g_trampoline_fn = nullptr;   /* nothing pending belongs to the frames being skipped */
        longjmp(s_sj[i].buf, 1);
    }
    static int warned = 0;
    if (!warned) { warned = 1;
        std::fprintf(stderr, "[lbpk-sj] guest longjmp to unknown buf 0x%08X: returning as lifted\n", key); }
}

/* ---------------------------------------------------------------------------
 * Example: Override a specific NID
 *
 * The module system resolves function imports by NID.  To replace a default
 * HLE stub with custom logic, register your function at init time.
 * -----------------------------------------------------------------------*/

/*
 * Example: override cellGcmSetFlipMode (NID 0xA53D12AE) to force vsync.
 *
 *   static void my_cellGcmSetFlipMode(u32 mode)
 *   {
 *       printf("[hook] cellGcmSetFlipMode: forcing VSYNC (was %u)\n", mode);
 *       // Force vsync regardless of what the game requested
 *       cellGcmSetFlipMode(CELL_GCM_DISPLAY_VSYNC);
 *   }
 *
 * Then in your init code:
 *
 *   ps3::modules::override_nid(0xA53D12AE,
 *       reinterpret_cast<void*>(my_cellGcmSetFlipMode));
 */

/* ---------------------------------------------------------------------------
 * Example: Hook into module loading
 *
 * You can intercept cellSysmoduleLoadModule to perform custom actions
 * when a particular module is loaded.
 * -----------------------------------------------------------------------*/

/*
 *   static s32 my_loadmodule_hook(u16 id)
 *   {
 *       printf("[hook] Module 0x%04X loaded\n", id);
 *
 *       if (id == CELL_SYSMODULE_AUDIO) {
 *           // Perform custom audio backend initialization
 *           init_my_audio_backend();
 *       }
 *
 *       // Call the original implementation
 *       return cellSysmoduleLoadModule(id);
 *   }
 */

/* ---------------------------------------------------------------------------
 * Game-specific patches
 *
 * Sometimes you need to patch recompiled code at specific addresses.
 * Use the patch system to modify behavior without editing generated code.
 * -----------------------------------------------------------------------*/

/*
 *   // Skip an integrity check at guest address 0x00812FA0
 *   ps3::patches::nop_range(0x00812FA0, 0x00812FB0);
 *
 *   // Replace a function call with a direct return
 *   ps3::patches::force_return(0x009A1000, 0);  // return 0
 */
