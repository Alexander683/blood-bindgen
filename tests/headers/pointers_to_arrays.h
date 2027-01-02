// has: fn run(n: i32, in: Option<std.ffi.MutPtr<[f64; 2]>>, out: Option<std.ffi.Ptr<[f64; 2]>>) = "run"
// has on unix: fn grid(m: Option<std.ffi.MutPtr<[[i32; 4]; 3]>>) -> Option<std.ffi.Ptr<[i64; 2]>> = "grid"
// has on windows: fn grid(m: Option<std.ffi.MutPtr<[[i32; 4]; 3]>>) -> Option<std.ffi.Ptr<[i32; 2]>> = "grid"
// has: fn points(p: Option<std.ffi.MutPtr<[point; 2]>>) = "points"
// has: fn set_matrix(m: Option<std.ffi.MutPtr<[f32; 4]>>) = "set_matrix"
// has: fn read_matrix(m: Option<std.ffi.Ptr<[f32; 4]>>) = "read_matrix"
// skipped: names: type char *[2]
// skipped: opaque: packed or aligned struct
// skipped: hidden: type struct opaque[2]
typedef double cplx[2];
typedef struct { int x, y; } point;
struct opaque { int a; } __attribute__((aligned(16)));
void run(int n, cplx *in, const cplx *out);
const long (*grid(int (*m)[3][4]))[2];
void points(point (*p)[2]);
void set_matrix(float m[4][4]);
void read_matrix(const float m[4][4]);
void each(void (*f)(const cplx *value, void *data), void *data);
void names(char *(*list)[2]);
void hidden(struct opaque (*p)[2]);
