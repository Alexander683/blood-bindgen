// has: fn g(m: Option<std.ffi.MutPtr<[f32; 4]>>) -> i32 = "g"
typedef struct { float m[4][3]; char n[2][2]; } mx;
mx f(mx x);
int g(float m[4][4]);
typedef enum color { RED, GREEN } color;
// An array of enums is lent like one of integers.
// has on unix: @ptr values: Option<[u32]>
// has on windows: @ptr values: Option<[i32]>
void paint(const color values[2]);
// has on unix: @ptr mut values: [u32]
// has on windows: @ptr mut values: [i32]
void repaint(color values[2]);
