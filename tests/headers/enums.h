enum { X1, X2 = 1<<30 };
typedef enum { N1 = -5, N2 } neg;
enum big { BB = 0x1ffffffffLL };
neg f(neg n);
enum big g(enum big b);
typedef struct { neg n; enum big b; } es;
es h(es e);
// has on unix: pub const INSIDE: u32 = 7
// has on windows: pub const INSIDE: i32 = 7
struct holder { enum { INSIDE = 7 } kind; };
