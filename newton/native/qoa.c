// The decoder for QOA sound ("Quite OK Audio", qoaformat.org) as machine code for the
// Newton (StrongARM: ARMv4, big-endian). newton/native-build.sh compiles it into
// src/native.ns as a function object the package carries. It must stand alone: no calls
// out, no outside data, nothing to relocate; and it uses no division, no floating point
// and no long multiply. bridge/test_bridge.py runs the same C on this computer.
//
// QOA says each sample in 3 bits: how far it lies, in one of 8 steps, from what four
// weights make of the last four samples. A slice is 8 bytes: 4 bits that choose how big
// the steps are for the slice, then 20 samples. The weights lean after every sample
// towards what would have guessed it better, in the decoder as in the encoder, so they
// need not be sent; but a MessagePlay block starts with them, and the four samples, so
// that each block stands alone:
//
//   bytes 0-7    the last four samples, oldest first, 16 bits each, high byte first
//   bytes 8-15   the four weights, likewise
//   then slices

typedef unsigned int u32;
typedef int s32;
typedef unsigned char u8;

static inline u32 be32(const u8 *p)
{
    return ((u32)p[0] << 24) | ((u32)p[1] << 16) | ((u32)p[2] << 8) | (u32)p[3];
}

static inline s32 be16s(const u8 *p)
{
    s32 v = ((s32)p[0] << 8) | (s32)p[1];
    return v >= 32768 ? v - 65536 : v;
}

// Decodes `slices` slices after the 16 bytes of state at `in` into 20 samples each at
// `out`, 16 bits, high byte first. scale(i) is the size of slice step i.
// Always inlined: a real call would need relocating.
#define QOA_DECODE(in, slices, SCALE, out)                                              \
    do {                                                                                \
        s32 h0 = be16s(in), h1 = be16s(in + 2), h2 = be16s(in + 4), h3 = be16s(in + 6); \
        s32 w0 = be16s(in + 8), w1 = be16s(in + 10), w2 = be16s(in + 12), w3 = be16s(in + 14); \
        in += 16;                                                                       \
        while (slices--) {                                                              \
            u32 hi = be32(in), lo = be32(in + 4);                                       \
            s32 sf = SCALE(hi >> 28);                                                   \
            /* The four step sizes: 0.75, 2.5, 4.5 and 7 times sf, halves rounded up. */\
            s32 m0 = (3 * sf + 2) >> 2, m1 = (5 * sf + 1) >> 1, m2 = (9 * sf + 1) >> 1, m3 = 7 * sf; \
            int i;                                                                      \
            hi = (hi << 4) | (lo >> 28);                                                \
            lo <<= 4;                                                                   \
            in += 8;                                                                    \
            for (i = 0; i < 20; i++) {                                                  \
                u32 q = hi >> 29;                                                       \
                s32 d = (q & 4) ? ((q & 2) ? m3 : m2) : ((q & 2) ? m1 : m0);            \
                s32 s, t;                                                               \
                if (q & 1) d = -d;                                                      \
                hi = (hi << 3) | (lo >> 29);                                            \
                lo <<= 3;                                                               \
                s = ((h0 * w0 + h1 * w1 + h2 * w2 + h3 * w3) >> 13) + d;                \
                if (s > 32767) s = 32767;                                               \
                if (s < -32768) s = -32768;                                             \
                t = d >> 4;                                                             \
                w0 += h0 < 0 ? -t : t;                                                  \
                w1 += h1 < 0 ? -t : t;                                                  \
                w2 += h2 < 0 ? -t : t;                                                  \
                w3 += h3 < 0 ? -t : t;                                                  \
                h0 = h1; h1 = h2; h2 = h3; h3 = s;                                      \
                out[0] = (u8)(s >> 8);                                                  \
                out[1] = (u8)s;                                                         \
                out += 2;                                                               \
            }                                                                           \
        }                                                                               \
    } while (0)

#ifdef HOST_TEST

// For the tests: scales is 16 ints.
void qoa_decode_host(const u8 *in, u32 slices, const s32 *scales, u8 *out)
{
#define HOST_SCALE(i) scales[i]
    QOA_DECODE(in, slices, HOST_SCALE, out);
}

#else

// ---- The Newton's side (layout from Apple's objects.h)
//
// Ref: 32 bits. Low bits 00 = integer (value * 4); 01 = pointer to an object, plus 1.
// Object: word 0 = size in bytes (top 24 bits) and flags (low 8); word 1 = collector's;
// word 2 = class; contents from word 3.
// Arguments arrive as RefArg, a pointer to a pointer to the Ref.

typedef u32 Ref;
typedef Ref **RefArg;

#define NILREF 2u
#define OBJ_SLOTTED 0x01u    // array or frame, not binary
#define OBJ_FRAME 0x02u      // frame, not array
#define OBJ_FORWARD 0x20u    // moved: word 2 is the Ref of the new object

// The object a Ref points to, following forwards; 0 if it is not a pointer.
static inline u32 *object(Ref r)
{
    for (;;) {
        u32 *o;
        if ((r & 3) != 1) return 0;
        o = (u32 *)(r - 1);
        if (!(o[0] & OBJ_FORWARD)) return o;
        r = o[2];
    }
}

// QoaDecode(block, offset, slices, scales, samples): the package's entry point.
//
// block: a binary with 16 bytes of state and then `slices` slices at `offset`.
// scales: an array of the 16 step sizes, integers. samples: a binary with room for 40
// bytes a slice. Returns how many samples it wrote there, or nil, having written
// nothing, if an argument is wrong. `receiver` is unused.
Ref QoaDecode(RefArg receiver, RefArg block, RefArg offset, RefArg slices, RefArg scales, RefArg samples)
{
    u32 *b = object(**block);
    u32 *t = object(**scales);
    u32 *o = object(**samples);
    Ref at = **offset, n = **slices;
    u32 length, start, count, i;
    const u8 *in;
    u8 *out;
    const Ref *scale;

    (void)receiver;

    if (!b || !t || !o) return NILREF;
    if ((b[0] & OBJ_SLOTTED) || (b[0] >> 8) < 12) return NILREF;
    if ((o[0] & OBJ_SLOTTED) || (o[0] >> 8) < 12) return NILREF;
    if ((t[0] & (OBJ_SLOTTED | OBJ_FRAME)) != OBJ_SLOTTED || (t[0] >> 8) < 12 + 16 * 4) return NILREF;
    if ((at | n) & 3) return NILREF;
    for (i = 0; i < 16; i++)
        if (t[3 + i] & 3) return NILREF;

    length = (b[0] >> 8) - 12;
    start = at >> 2;
    count = n >> 2;
    // The state and the slices must lie inside the block, and the samples inside theirs.
    // Negatives are huge here and fail too; the order of the tests avoids overflow.
    if (start > length || length - start < 16 || count > (length - start - 16) >> 3) return NILREF;
    if (count > 0x00FFFFFFu || count * 40 > (o[0] >> 8) - 12) return NILREF;

    in = (const u8 *)(b + 3) + start;
    out = (u8 *)(o + 3);
    scale = t + 3;
    i = count;
#define NEWTON_SCALE(k) ((s32)scale[k] >> 2)
    QOA_DECODE(in, i, NEWTON_SCALE, out);
    return (count * 20) << 2;
}

#endif
