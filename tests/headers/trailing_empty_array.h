// C has more data where the empty array is. The struct is bound without it, and never lent as a copy.
// has: fn common_use(p: Option<std.ffi.MutPtr<pdu>>, @ptr mut data: [u8], len: u32) -> i32 = "common_use"
// has: fn look(p: Option<std.ffi.Ptr<pdu>>) -> i32 = "look"
// has: /// In C, the array `specific` follows the last field.
// skipped: middle: zero-length array
// skipped: only: zero-length array
// skipped: wide: packed or aligned struct
#include <stdint.h>
struct pdu { uint32_t subtype; uint8_t specific[0]; };
int common_use(struct pdu *p, uint8_t *data, unsigned len);
int look(const struct pdu *p);
struct with_bits { unsigned a : 3; unsigned char rest[0]; };
int bits(struct with_bits *w);
struct holder { struct pdu head; int n; };
int hold(struct holder *h);
struct middle { int a; int none[0]; int b; };
int in_middle(struct middle *m);
struct only { int none[0]; };
int alone(struct only *o);
// The empty array asks for more alignment than the fields that are left.
struct wide { char a; long long rest[0]; };
int aligned(struct wide *w);
