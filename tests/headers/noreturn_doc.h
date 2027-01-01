// flags: --std c23
// skipped: NO_RETURN: function-like macro
// has: fn die(code: i32) = "die"
// has: fn c11_die(code: i32) = "c11_die"
// has: fn c23_die(code: i32) = "c23_die"
// has: fn macro_die(code: i32) = "macro_die"
// has: fn documented_die(code: i32) = "documented_die"
// has: fn not_noreturn() -> i32 = "not_noreturn"
// has: /// Does not return.
// has: /// Already documented.
// has: fn plain(code: i32) = "plain"

__attribute__((noreturn)) void die(int code);
_Noreturn void c11_die(int code);
[[noreturn]] void c23_die(int code);
#define NO_RETURN() __attribute__((noreturn))
NO_RETURN() void macro_die(int code);
/** Already documented. */
__attribute__((noreturn)) void documented_die(int code);
typedef int NoReturn;
NoReturn not_noreturn(void);
void plain(int code);
