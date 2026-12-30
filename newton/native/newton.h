// What machine code in the package shares: how Newton OS lays its objects out (from
// Apple's objects.h), and bytes read high first. Everything here is inlined, as code for
// the package must stand alone.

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
    return v - ((v & 0x8000) << 1);
}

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

#ifndef HOST_TEST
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
#endif
