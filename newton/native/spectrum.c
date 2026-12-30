// The spectrum on the app's screen, as machine code for the Newton (StrongARM: ARMv4,
// big-endian). newton/native-build.sh compiles it into src/native.ns. Like qoa.c it must
// stand alone: no calls out, no outside data (the tables come from the app), no division,
// no floating point and no long multiply. bridge/test_bridge.py runs the same C on this
// computer.
//
// One call is one picture: it takes the 512 samples that are playing (24 ms at 21.6 kHz),
// finds how loud each band of pitch is, and draws the bars into the bits of a bitmap,
// which the app then puts on the screen. In order:
//
//   - The samples: 16-bit ones as they are, or ADPCM (IMA, as PROTOCOL.md has it) decoded
//     here, 8 packets of it; the ROM's codec plays that, and gives nobody the samples.
//   - Made as large as 17 bits allow, since everything after is whole numbers, and faded
//     in and out (a Hann window) so that the cut ends do not show as pitches of their own.
//   - A Fourier transform (radix 2, in place), halved at every stage so that nothing
//     outgrows 32 bits when multiplied by a sine of 14 bits.
//   - Bands: the energy of the bins between two edges, as 16 times its logarithm to
//     base 2 (so 16 is 3 decibels), less what the samples were enlarged by.
//   - Bars: a band's bar jumps up with the sound and falls at its own pace, with a cap
//     that falls more slowly. The top of the picture follows the loudest band of late, so
//     that quiet music fills it too; the bottom is 30 decibels below.

#include "newton.h"

#define POINTS 512              // samples in a picture; the sines are for this many
#define PCM_BYTES (POINTS * 2)
#define IMA_PACKETS (POINTS / 64)
#define IMA_BYTES (IMA_PACKETS * 34)
#define BANDS_MOST 32

// What a call keeps for the next, and works in: all words.
#define ST_RE 0                             // POINTS of them
#define ST_IM POINTS                        // and POINTS
#define ST_SHOWN (2 * POINTS)               // each bar's level
#define ST_CAP (ST_SHOWN + BANDS_MOST)      // each cap's
#define ST_ROWS (ST_CAP + BANDS_MOST)       // the bars in segments, as drawn
#define ST_CAPROWS (ST_ROWS + BANDS_MOST)   // the caps
#define ST_TOP (ST_CAPROWS + BANDS_MOST)    // the level at the top of the picture
#define ST_WORDS (ST_TOP + 1)

// Levels: 16 is twice the energy. A sine as loud as 16 bits can say is about 928.
#define RANGE 160               // the picture is this high in levels: 30 decibels
#define PER_RANGE 205           // 32768 / RANGE: there is no dividing here
#define TOP_LEAST 736           // the top never comes below this: 36 decibels under the loudest
#define TOP_FALL 1              // what it comes down by each picture with nothing loud
#define BAR_FALL 24             // 4.5 decibels a picture
#define CAP_FALL 6

// Where the picture goes: a bitmap of one bit a point.
typedef struct {
    u8 *pix;                    // its first row
    u32 rowBytes, height;       // bytes from a row to the next, and how many rows
    u32 left, pitch, bar;       // the first bar's left edge, bar to bar, and a bar's width
    u32 rows, rowPitch, seg;    // segments in a full bar, segment to segment, a segment's height
} Picture;

// A table from the app is an array of integers: Refs, each four times its value.
static inline s32 entry(const Ref *table, u32 i)
{
    return (s32)table[i] >> 2;
}

// sines[k] is 16384 sin(2 pi k / POINTS), for a quarter turn: k from 0 to POINTS / 4.
// These give the sine and cosine for half a turn, k from 0 to POINTS / 2.
static inline s32 sine(const Ref *sines, u32 k)
{
    return entry(sines, k <= POINTS / 4 ? k : POINTS / 2 - k);
}

static inline s32 cosine(const Ref *sines, u32 k)
{
    return k <= POINTS / 4 ? entry(sines, POINTS / 4 - k) : -entry(sines, k - POINTS / 4);
}

// 16 times the logarithm to base 2 of e, which is not 0: the whole part from where its
// highest bit is, the rest from the four bits after it.
static inline s32 level(u32 e)
{
    s32 n = 4;
    while (e >= 32) { e >>= 1; n++; }
    while (e < 16) { e <<= 1; n--; }
    return 16 * n + (s32)(e - 16);
}

// The samples into x, as they are; returns the largest, sign aside.
static inline s32 load_pcm(const u8 *in, s32 *x)
{
    s32 peak = 0;
    u32 n;
    // in walks, and is not indexed: see native-check.py.
    for (n = 0; n < POINTS; n++, in += 2) {
        s32 v = be16s(in);
        x[n] = v;
        if (v < 0) v = -v;
        if (v > peak) peak = v;
    }
    return peak;
}

// Likewise from ADPCM. The first packet's header says where the decoder stands, less
// the low 7 bits of its value; the decoder then runs on through the rest, as the codec
// does. steps is the 89 step sizes.
static inline s32 load_ima(const u8 *in, const Ref *steps, s32 *x)
{
    s32 peak = 0;
    s32 at = be16s(in) & ~127;
    s32 index = in[1] & 127;
    u32 p, i;
    if (index > 88) index = 88;
    for (p = 0; p < IMA_PACKETS; p++) {
        const u8 *q = in + 34 * p + 2;
        for (i = 0; i < 64; i++) {
            u32 nibble = (i & 1) ? (u32)q[i >> 1] >> 4 : (u32)q[i >> 1] & 15;
            s32 step = entry(steps, (u32)index);
            s32 moved = step >> 3;
            s32 v;
            if (nibble & 4) moved += step;
            if (nibble & 2) moved += step >> 1;
            if (nibble & 1) moved += step >> 2;
            at = (nibble & 8) ? at - moved : at + moved;
            if (at > 32767) at = 32767;
            if (at < -32768) at = -32768;
            index += (nibble & 4) ? (s32)((nibble & 3) << 1) + 2 : -1;
            if (index < 0) index = 0;
            if (index > 88) index = 88;
            *x++ = at;
            v = at < 0 ? -at : at;
            if (v > peak) peak = v;
        }
    }
    return peak;
}

// The transform of the samples in im, whose largest is peak (not 0), into re and im.
// Returns how many times the samples were doubled first.
static inline s32 transform(s32 *re, s32 *im, s32 peak, const Ref *sines)
{
    s32 doubled = 0;
    u32 n, j, half, turn;

    while ((peak << doubled) < 32768) doubled++;
    // Windowed, and each put where the transform's first stage wants it: at its own
    // number with the bits in the other order.
    j = 0;
    for (n = 0; n < POINTS; n++) {
        s32 c = n <= POINTS / 2 ? cosine(sines, n) : cosine(sines, POINTS - n);
        u32 bit = POINTS >> 1;
        re[j] = (im[n] * (1 << doubled) * ((16384 - c) >> 1)) >> 14;
        while (j & bit) { j ^= bit; bit >>= 1; }
        j |= bit;
    }
    for (n = 0; n < POINTS; n++) im[n] = 0;

    turn = POINTS / 2;
    for (half = 1; half < POINTS; half <<= 1) {
        for (j = 0; j < half; j++) {
            s32 wr = cosine(sines, j * turn), wi = -sine(sines, j * turn);
            for (n = j; n < POINTS; n += half << 1) {
                s32 *ar = re + n, *ai = im + n, *br = ar + half, *bi = ai + half;
                s32 tr = (wr * *br - wi * *bi) >> 14;
                s32 ti = (wr * *bi + wi * *br) >> 14;
                *br = (*ar - tr + 1) >> 1;
                *bi = (*ai - ti + 1) >> 1;
                *ar = (*ar + tr + 1) >> 1;
                *ai = (*ai + ti + 1) >> 1;
            }
        }
        turn >>= 1;
    }
    return doubled;
}

// One picture. in is the sound, or 0 for silence; steps the ADPCM steps, or 0 if the
// sound is 16-bit samples; edges the bins at which the bands meet, bands + 1 of them.
// Returns the tallest bar or cap, in segments.
static inline s32 spectrum(const u8 *in, const Ref *sines, const Ref *steps, const Ref *edges,
                           u32 bands, s32 *state, const Picture *to)
{
    s32 *re = state + ST_RE, *im = state + ST_IM;
    s32 *shown = state + ST_SHOWN, *cap = state + ST_CAP;
    s32 *barRows = state + ST_ROWS, *capRows = state + ST_CAPROWS;
    s32 peak = 0, doubled = 0, loudest = 0, top, bottom, tallest = 0;
    u32 b, r, i;
    u8 *line;

    if (in) peak = steps ? load_ima(in, steps, im) : load_pcm(in, im);
    if (peak) doubled = transform(re, im, peak, sines);

    for (b = 0; b < bands; b++) {
        s32 now = 0;
        if (peak) {
            u32 lo = (u32)entry(edges, b), hi = (u32)entry(edges, b + 1), e = 0;
            if (hi > POINTS / 2) hi = POINTS / 2;
            for (i = lo; i < hi; i++) e += (u32)(re[i] * re[i]) + (u32)(im[i] * im[i]);
            // The samples were doubled `doubled` times, so the energy four times as often.
            if (e) now = level(e) + 32 * (16 - doubled);
        }
        if (now > loudest) loudest = now;
        shown[b] = now > shown[b] - BAR_FALL ? now : shown[b] - BAR_FALL;
        cap[b] = shown[b] > cap[b] - CAP_FALL ? shown[b] : cap[b] - CAP_FALL;
    }

    top = state[ST_TOP] - TOP_FALL;
    if (top < loudest) top = loudest;
    if (top < TOP_LEAST) top = TOP_LEAST;
    state[ST_TOP] = top;
    bottom = top - RANGE;

    for (b = 0; b < bands; b++) {
        s32 bar = shown[b] - bottom, c = cap[b] - bottom;
        bar = bar <= 0 ? 0 : (s32)(((u32)bar * to->rows * PER_RANGE) >> 15);
        c = c <= 0 ? 0 : (s32)(((u32)c * to->rows * PER_RANGE) >> 15);
        if (bar > (s32)to->rows) bar = (s32)to->rows;
        if (c > (s32)to->rows) c = (s32)to->rows;
        barRows[b] = bar;
        capRows[b] = c;
        if (bar > tallest) tallest = bar;
        if (c > tallest) tallest = c;
    }

    // White all over, then each row of segments from the bottom one up: its first line
    // of points bar by bar, and that line again for the rest of the segment's height.
    line = to->pix;
    for (r = 0; r < to->height; r++)
        for (i = 0; i < to->rowBytes; i++) *line++ = 0;
    for (r = 0; r < to->rows; r++) {
        u32 any = 0;
        line = to->pix + (to->height - r * to->rowPitch - to->seg) * to->rowBytes;
        for (b = 0; b < bands; b++) {
            if ((u32)barRows[b] > r || (u32)capRows[b] == r + 1) {
                u32 x = to->left + b * to->pitch, end = x + to->bar;
                for (; x < end; x++) line[x >> 3] |= (u8)(0x80u >> (x & 7));
                any = 1;
            }
        }
        if (!any) continue;
        for (i = to->rowBytes; i < to->seg * to->rowBytes; i++) line[i] = line[i - to->rowBytes];
    }
    return tallest;
}

#ifdef HOST_TEST

// For the tests. The tables are as the Newton has them: each entry four times its
// value. state is ST_WORDS ints, zeros before the first picture; to[] is the Picture's
// eight numbers after pix, in order.
int spectrum_host(const u8 *in, const u32 *sines, const u32 *steps, const u32 *edges, u32 bands,
                  s32 *state, u8 *pix, const u32 *to)
{
    Picture p = {pix, to[0], to[1], to[2], to[3], to[4], to[5], to[6], to[7]};
    return spectrum(in, sines, steps, edges, bands, state, &p);
}

#else

// ---- The Newton's side

// The contents of a binary of at least `least` bytes, or 0.
static inline u8 *binary(Ref r, u32 least)
{
    u32 *o = object(r);
    if (!o || (o[0] & OBJ_SLOTTED) || (o[0] >> 8) < 12 + least) return 0;
    return (u8 *)(o + 3);
}

// The slots of an array of at least `least`, or 0.
static inline const Ref *array(Ref r, u32 least)
{
    u32 *o = object(r);
    if (!o || (o[0] & (OBJ_SLOTTED | OBJ_FRAME)) != OBJ_SLOTTED || (o[0] >> 8) < 12 + 4 * least) return 0;
    return o + 3;
}

// Spectrum(sound, offset, setup, state): the package's entry point.
//
// sound: a binary with the samples that are playing at `offset` bytes, 1024 bytes of
// 16-bit ones or 272 of ADPCM; or nil for silence, which lets the bars fall.
// setup: an array, the same for every call:
//    0  the sines, an array of 129 integers
//    1  the 89 ADPCM steps, an array; or nil if the sound is 16-bit samples
//    2  the bands' edges, an array of one more integer than there are bands
//    3  the bitmap's bits, a binary       4  the offset of the first row in them
//    5  bytes a row                       6  rows
//    7  the first bar's left edge         8  points from bar to bar
//    9  a bar's width                    10  segments in a full bar
//   11  points from segment to segment   12  a segment's height
// state: a binary of 4612 bytes, zeros at first, that only this code reads or writes.
// Returns the tallest bar or cap in segments (0: the picture is blank), or nil, having
// drawn nothing, if an argument is wrong. `receiver` is unused.
Ref Spectrum(RefArg receiver, RefArg sound, RefArg offset, RefArg setup, RefArg state)
{
    const Ref *s = array(**setup, 13);
    const Ref *sines, *steps = 0, *edges;
    u32 bands, i, n[13];
    Picture to;
    u8 *work, *pix;
    const u8 *in = 0;

    (void)receiver;

    if (!s) return NILREF;
    sines = array(s[0], POINTS / 4 + 1);
    edges = array(s[2], 2);
    work = binary(**state, ST_WORDS * 4);
    if (!sines || !edges || !work) return NILREF;
    if (s[1] != NILREF && !(steps = array(s[1], 89))) return NILREF;
    bands = ((object(s[2])[0] >> 8) - 12) / 4 - 1;
    if (bands > BANDS_MOST) return NILREF;
    // The numbers: integers, and none so large that a product of two could overflow.
    for (i = 4; i < 13; i++) {
        if ((s[i] & 3) || s[i] > (4096u << 2)) return NILREF;
        n[i] = s[i] >> 2;
    }
    to.rowBytes = n[5]; to.height = n[6];
    to.left = n[7]; to.pitch = n[8]; to.bar = n[9];
    to.rows = n[10]; to.rowPitch = n[11]; to.seg = n[12];
    pix = binary(s[3], n[4] + to.rowBytes * to.height);
    if (!pix) return NILREF;
    to.pix = pix + n[4];
    // Every point drawn must lie in the bitmap.
    if (to.bar > to.pitch || to.left + bands * to.pitch > to.rowBytes * 8) return NILREF;
    if (to.seg < 1 || to.seg > to.rowPitch || to.rows * to.rowPitch > to.height) return NILREF;

    if (**sound != NILREF) {
        Ref at = **offset;
        u32 need = steps ? IMA_BYTES : PCM_BYTES;
        if (at & 3) return NILREF;
        // Negatives are huge here and fail too.
        if ((at >> 2) > 0x00FFFFFFu || !(in = binary(**sound, (at >> 2) + need))) return NILREF;
        in += at >> 2;
    }
    return (Ref)spectrum(in, sines, steps, edges, bands, (s32 *)work, &to) << 2;
}

#endif
