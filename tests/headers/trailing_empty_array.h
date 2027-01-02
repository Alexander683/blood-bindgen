// C has more data where the empty array is. The struct is bound without it, and never lent as a copy.
// has: fn common_use(p: Option<std.ffi.MutPtr<pdu>>, @ptr mut data: [u8], len: u32) -> i32 = "common_use"
// has: fn look(p: Option<std.ffi.Ptr<pdu>>) -> i32 = "look"
// has: /// In C, the array `specific` follows the last field, at byte 4.
// has: /// In C, the array `payload` follows the last field, at byte 3.
// has: fn in_message(m: Option<std.ffi.Ptr<message>>) -> i32 = "in_message"
// has: fn fill_message(m: Option<std.ffi.MutPtr<message>>, n: i32) -> i32 = "fill_message"
// has: fn in_nameless(m: Option<std.ffi.Ptr<nameless>>) -> i32 = "in_nameless"
// has: fn in_either(m: Option<std.ffi.Ptr<either>>) -> i32 = "in_either"
// has: fn hold(h: Option<holder>) -> i32 = "hold"
// skipped: floats_by_value: by-value struct with a zero-length array
// skipped: packed_by_value: by-value struct with a zero-length array
// skipped: in_callback: by-value struct with a zero-length array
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
int hold(const struct holder *h);
// The size is 4, so the array does not start where the struct ends.
struct frame { uint16_t size; uint8_t type; uint8_t payload[0]; };
int framed(struct frame *f);
// More data also follows a struct that ends in one of these.
struct message { int kind; struct pdu body; };
int in_message(const struct message *m);
int fill_message(struct message *m, int n);
struct nameless { int kind; struct { int n; uint8_t rest[0]; }; };
int in_nameless(const struct nameless *m);
union either { struct pdu p; int i; };
int in_either(const union either *m);
// C passes these in other registers than the same struct without the array: on arm64, in memory if packed on x86-64.
struct floats { float x, y; float more[0]; };
float floats_by_value(struct floats f);
struct __attribute__((packed)) tagged { char tag; int more[0]; };
struct tagged packed_by_value(struct tagged t);
void in_callback(void (*f)(struct floats x));
struct middle { int a; int none[0]; int b; };
int in_middle(struct middle *m);
struct only { int none[0]; };
int alone(struct only *o);
// The empty array asks for more alignment than the fields that are left.
struct wide { char a; long long rest[0]; };
int aligned(struct wide *w);
