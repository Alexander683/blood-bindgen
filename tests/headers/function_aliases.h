// flags: --wrap
// A macro that only renames a function binds it under that name too.
// has: fn size(x: i32) -> i32 = "get_size"
// has: fn old_size(x: i32) -> i32 = "get_size"
// has: fn compile(x: i32) -> i32 = "compile_8"
// has: fn length(x: i32) -> i32 = "get_length_v2"
// has: fn twice(x: i32) -> i32 = "case_wrap_twice"
// has: fn twice_again(x: i32) -> i32 = "case_wrap_twice_again"
// skipped: limit_now: not a constant
// skipped: print: function alias
// skipped: following: function alias
// skipped: print_all: variadic
// skipped: PASTE: function-like macro
// skipped: SUFFIXED: function-like macro
int get_size(int x);
#define size get_size
#define old_size size
int compile_8(int x);
#define PASTE(a, b) a##b
#define SUFFIXED(a) PASTE(a, 8)
#define compile SUFFIXED(compile_)
#ifdef __APPLE__
int get_length(int x) __asm__("_get_length_v2");
#else
int get_length(int x) __asm__("get_length_v2");
#endif
#define length get_length
static inline int twice_c(int x) { return 2 * x; }
#define twice twice_c
#define twice_again(y) twice_c(y)
extern int limit;
#define limit_now limit
int print_all(const char *format, ...);
#define print print_all
// A call of `following` runs the macro, not the function alone.
int next_id(int x);
#define next_id(x) (next_id)((x) + 1)
#define following next_id
