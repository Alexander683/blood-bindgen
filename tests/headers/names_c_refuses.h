// skipped on unix: overloaded: name that C cannot refer to
// skipped on windows: overloaded: symbol that Blood cannot write
// skipped: sized: name that C cannot refer to
// skipped: poisoned: name that C cannot refer to
int overloaded(int a) __attribute__((overloadable));
int overloaded(double a) __attribute__((overloadable));
void sized(void *const p __attribute__((pass_object_size(0))));
int poisoned(int a);
#pragma GCC poison poisoned
int plain(int a);
int covered(int a);
#define covered not_declared
