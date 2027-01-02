// flags: --wrap
// The wrapper, which clang compiles, would pass these in registers where a library built by GCC does not look, or
// lose a part of them. `verify` compares Blood with clang, so it cannot tell.
// has: fn read_lossy(u: Option<lossy>) -> f32 = "read_lossy"
// has: fn with_integers(s: integers) -> i32 = "case_wrap_with_integers"
// has: fn in_memory(s: large) -> f32 = "case_wrap_in_memory"
// has: fn whole(m: mixed) -> f32 = "case_wrap_whole"
// skipped on x86-64: pass_lossy: clang loses bytes of this union when it is passed by value
// skipped on x86-64: make_lossy: clang loses bytes of this union when it is passed by value
// skipped on x86-64: pass_packed: clang loses bytes of this union when it is passed by value
// skipped on x86-64: inside: clang loses bytes of this union when it is passed by value
// skipped on x86-64: nameless_bits: GCC and clang pass this struct in different registers
// skipped on x86-64: only_bits: GCC and clang pass this struct in different registers
// skipped on x86-64: empty_array: GCC and clang pass this struct in different registers
union lossy { struct { float x; long b : 40; } s; float v[4]; };
float read_lossy(const union lossy *u);
float pass_lossy(union lossy u);
union lossy make_lossy(float last);
union packed_lossy { struct __attribute__((packed)) { double d; float f; } s; float first; };
double pass_packed(union packed_lossy u);
struct holds_lossy { union lossy u; };
static inline float inside(struct holds_lossy h) { return h.u.v[1]; }
// The bit-field next to the float puts all of it in an integer register.
union mixed { struct { float x; int b : 5; } s; float v[2]; };
float whole(union mixed m);
struct padded { float x; unsigned : 32; };
float nameless_bits(struct padded p);
struct second { long : 64; long n; };
long only_bits(struct second s);
struct tail { double d; float f; int more[0]; };
struct tail empty_array(int a);
struct integers { int a; unsigned : 8; unsigned b : 8; };
int with_integers(struct integers s);
struct large { float x; unsigned : 32; double d; int b : 3; };
float in_memory(struct large s);
