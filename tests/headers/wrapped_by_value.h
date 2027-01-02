// flags: --wrap
// C passes these structs in other registers than Blood, so the wrapper takes and fills them through a pointer.
// has: fn read_flags(f: flags) -> i32 = "case_wrap_read_flags"
// has: fn make_flags(a: i32, mut result: flags) = "case_wrap_make_flags"
// has: fn change(f: flags, result_: i32, mut result: big) = "case_wrap_change"
// has: fn plain(p: point) -> i32 = "case_wrap_plain"
// has: fn fixed(a: i32, mut result: flags) = "case_wrap_fixed"
// has: fn tail(t: tagged, mut result: tagged) = "case_wrap_tail"
// has: fn make(a: i32, mut result: flags) = "case_wrap_make"
// skipped: make_two: function-like macro
// skipped: callback: by-value struct with bit-fields or packed members
struct flags { unsigned a : 3; unsigned b : 5; };
struct big { long first; unsigned x : 3; double y; };
struct __attribute__((packed)) point { char tag; int x; };
int read_flags(struct flags f);
struct flags make_flags(int a);
struct big change(const struct flags f, int result_);
static inline int plain(struct point p) { return p.x; }
void callback(void (*f)(struct flags m));
// The result of a wrapper can be written, although C says const.
const struct flags fixed(int a);
struct __attribute__((packed)) tagged { char tag; int more[0]; };
struct tagged tail(struct tagged t);
// The parameter for the result is not one of C.
#define make(a) make_flags(a)
#define make_two(a, b) make_flags(a, b)
