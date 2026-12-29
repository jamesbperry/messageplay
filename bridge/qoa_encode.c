// The encoder for QOA sound ("Quite OK Audio", qoaformat.org), for the bridge, which
// loads it with ctypes (the search for each slice's best step size is too much for
// Python as the sound plays). newton/native/qoa.c is the decoder and says what a block
// holds; what this makes, that plays.

static const int SCALES[16] = {1, 7, 21, 45, 84, 138, 211, 304, 421, 562, 731, 928, 1157, 1419, 1715, 2048};
// 65536 over each scale, for dividing by multiplying.
static const int RECIPROCALS[16] = {65536, 9363, 3121, 1457, 781, 475, 311, 216, 156, 117, 90, 71, 57, 47, 39, 32};
// Which of the 8 steps a difference of -8 to 8 scales takes.
static const int QUANT[17] = {7, 7, 7, 5, 5, 3, 3, 1, 0, 0, 2, 2, 4, 4, 6, 6, 6};

static int clamp16(int v) { return v > 32767 ? 32767 : v < -32768 ? -32768 : v; }

// The 8 steps of a scale, as the decoder works them out.
static void steps_of(int sf, int steps[8])
{
    int m[4] = {(3 * sf + 2) >> 2, (5 * sf + 1) >> 1, (9 * sf + 1) >> 1, 7 * sf};
    for (int q = 0; q < 8; q++) steps[q] = (q & 1) ? -m[q >> 1] : m[q >> 1];
}

static int divide(int v, int scale)
{
    int n = (v * RECIPROCALS[scale] + (1 << 15)) >> 16;
    return n + ((v > 0) - (v < 0)) - ((n > 0) - (n < 0));       // rounds away from 0
}

// One block: 16 bytes of state and `slices` slices of 20 samples each to `out`.
// lms is the last four samples and then the four weights, kept from block to block;
// before is the scale the last slice used. For a first block: lms = {0, 0, 0, 0, 0, 0,
// -8192, 16384}, *before = 0.
void mpqoa_block(const short *samples, int slices, int *lms, int *before, unsigned char *out)
{
    // The decoder starts each block from what the block says, 16 bits each: so do we.
    for (int i = 0; i < 8; i++) {
        lms[i] = (short)lms[i];
        *out++ = (unsigned char)(lms[i] >> 8);
        *out++ = (unsigned char)lms[i];
    }
    for (int s = 0; s < slices; s++, samples += 20) {
        unsigned long long best_error = ~0ULL, best_slice = 0;
        int best_lms[8], best_scale = 0;
        for (int turn = 0; turn < 16; turn++) {
            // The last slice's scale is most often right again: try it first.
            int scale = (turn + *before) & 15, steps[8], now[8];
            unsigned long long slice = (unsigned long long)scale, error = 0;
            steps_of(SCALES[scale], steps);
            for (int i = 0; i < 8; i++) now[i] = lms[i];
            for (int i = 0; i < 20; i++) {
                int guess = (now[0] * now[4] + now[1] * now[5] + now[2] * now[6] + now[3] * now[7]) >> 13;
                int scaled = divide(samples[i] - guess, scale);
                int q = QUANT[(scaled < -8 ? -8 : scaled > 8 ? 8 : scaled) + 8];
                int made = clamp16(guess + steps[q]);
                long long off = samples[i] - made;
                // Weights that grow too large make the decoder wild: count them as error.
                long long heavy = (((long long)now[4] * now[4] + (long long)now[5] * now[5]
                    + (long long)now[6] * now[6] + (long long)now[7] * now[7]) >> 18) - 0x8ff;
                if (heavy < 0) heavy = 0;
                error += (unsigned long long)(off * off) + (unsigned long long)(heavy * heavy);
                if (error >= best_error) break;
                int lean = steps[q] >> 4;
                for (int k = 0; k < 4; k++) now[4 + k] += now[k] < 0 ? -lean : lean;
                now[0] = now[1]; now[1] = now[2]; now[2] = now[3]; now[3] = made;
                slice = (slice << 3) | (unsigned long long)q;
            }
            if (error < best_error) {
                best_error = error;
                best_slice = slice;
                best_scale = scale;
                for (int i = 0; i < 8; i++) best_lms[i] = now[i];
            }
        }
        for (int i = 0; i < 8; i++) lms[i] = best_lms[i];
        *before = best_scale;
        for (int i = 7; i >= 0; i--) *out++ = (unsigned char)(best_slice >> (8 * i));
    }
}
