// Blood calls, and is called, only as C does by default. A callback of another convention looks the same in the IR.
// skipped on unix: windows: calling convention
// skipped: preserved: calling convention
// skipped on unix: windows_callback: calling convention
// skipped on unix: returns_windows: calling convention
// skipped on unix: windows_hook: calling convention
// skipped on windows: system_v: calling convention
// flags: --wrap
typedef int (__attribute__((ms_abi)) *windows_op)(int, int);

__attribute__((ms_abi)) int windows(int a, int b);
__attribute__((preserve_most)) int preserved(int a);
void windows_callback(windows_op op);
windows_op returns_windows(void);
extern windows_op windows_hook;
__attribute__((sysv_abi)) int system_v(void (*done)(int));
