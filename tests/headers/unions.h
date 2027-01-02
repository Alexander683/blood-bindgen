#include <stdbool.h>
union number { int i; float f; double d; unsigned char bytes[8]; };
typedef union { float f[4]; double d[2]; } vec;
typedef union { struct { char tag; long at; } s; unsigned char raw[16]; char c; } padded;
union flags { bool on; bool many[3]; unsigned all; };
union nested { union number n; struct { union flags a, b; } pair; union number list[2]; };
union links { union links *next; void (*call)(int); const char *text; };
struct holds { union number n; union nested deep[2]; union links l; };
// skipped: bits: bit-field a in a union
union bits { int a : 3; int b; };
// skipped: packed: packed or aligned union
union __attribute__((packed)) packed { int i; char c[5]; };
// skipped: none: empty union
union none {};
// skipped on sysv: holes: clang loses bytes of this union when it is passed by value
typedef union { struct { float a; double b; } s; float f[4]; } holes;
typedef union { struct { int a; long b; } s; int i[4]; } integer_holes;
typedef union { struct { float a, b; double c; } s; float two[2]; float one; double d[2]; } no_holes;
int keep(holes *h, integer_holes i, no_holes n);
union opaque;
int f(union number a, vec b, padded c, union flags d, union nested e, struct holds h);
vec g(const padded *items, int count);
int h(union opaque *o, union bits *b, union links *l);
