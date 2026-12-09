/*
 * LBPKRecomp - guest setjmp/longjmp across lifted host frames.
 *
 * The title's own setjmp (0xE65940) and longjmp (0xE65A64) are lifted like any
 * other code. The lifted longjmp restores the guest registers from the jump
 * buffer correctly, but then "returns" -- in C that is an ordinary return to
 * whichever host function called it, not a resumption of the host frame that
 * called setjmp. Execution carried on inside the throwing function with the
 * catching frame's registers. Lua raises every error this way (luaD_throw),
 * and the first one, during a GC string-table sweep, ran the sweep loop with
 * the outer frame's registers until it freed code words as heap blocks.
 *
 * patch_setjmp.py rewrites the lifted code after every lift:
 *  - each call to the guest setjmp is followed by LBPK_SETJMP(key), a host
 *    setjmp in the CALLER's frame (the one Lua's error handler lives in),
 *    keyed by the 16-byte-aligned guest jump buffer;
 *  - the guest longjmp calls lbpk_longjmp() just before it returns: when a
 *    host buffer is registered for that guest buffer on this thread, it jumps
 *    there (the guest registers are already restored, r3 = the value).
 */
#ifndef LBPK_SETJMP_H
#define LBPK_SETJMP_H

#include <setjmp.h>
#include <stdint.h>

struct ppu_context;

#ifdef __cplusplus
extern "C" {
#endif
jmp_buf* lbpk_sj_slot(uint32_t key);   /* host buffer for guest buffer `key` on this thread */
void     lbpk_sj_armed(jmp_buf* b);    /* after setjmp returned 0 */
void     lbpk_longjmp(uint32_t key, struct ppu_context* ctx);   /* no return if key is registered */
#ifdef __cplusplus
}
#endif

/* Same alignment the guest routines apply: (buf + 15) & ~15. */
#define LBPK_SJ_KEY(r3) ((uint32_t)(((uint64_t)(r3) + 15u) & ~(uint64_t)15u))

/* Must expand in the caller's frame: setjmp's frame is the one longjmp resumes. */
#define LBPK_SETJMP(key) do { jmp_buf* _lbpk_sjs = lbpk_sj_slot(key); \
    if (setjmp(*_lbpk_sjs) == 0) lbpk_sj_armed(_lbpk_sjs); } while (0)

#endif
