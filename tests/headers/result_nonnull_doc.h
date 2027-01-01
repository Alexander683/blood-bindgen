// has: /// The result is never null.
// has: /// Kept above.
/** Kept above. */
__attribute__((returns_nonnull)) int *pick(int *q);

int * _Nonnull qualified(int *q);

int * _Nonnull *inner(int *q);

typedef int *IP;
IP f(int *_Nonnull p) __attribute__((deprecated("("))), g(void);
