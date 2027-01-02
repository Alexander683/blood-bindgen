# I compared the C bindings of 968 Blood projects with their headers

*1 January 2027. Corrected the same day: the first version said that none of the differences needed a new fix. That was wrong,
see [What I had missed](#what-i-had-missed).*

To call a C library from [Blood](https://github.com/anomalyco/blood), you declare its functions by hand. The compiler
cannot see the C side, so it believes you. Here C has `double`, and the declaration says `f32`:

```blood
@repr(C)
struct Range { low: f32, high: f32 }

extern service Stats {
    fn range(values: [f64]) -> Range = "stats_range"
}
```

`blood check` says `ok`. The program runs, and for the values 3, 1 and 2 it prints `low 0.0, high 1.875`. The right answer
is 1 and 3. Nothing crashes, and nothing warns you.

I wrote [blood-bindgen](https://github.com/DiegoCraft26/blood-bindgen), which compares such declarations with the C header.
So I ran it on all the public Blood code that I could find, to see how often this happens.

## What I did

- I searched GitHub for Blood, which gave 17,077 public repositories, many of them unrelated. 2,159 declare C functions.
- I analyzed 2,127 of those: 10,895 files, with 213,878 declarations.
- For 968 of them I had the C side too: in the repository, or in a header installed on my Linux machine.
- The check only reads the code. It builds and runs nothing.

## What I found

**Most bindings are right.** 832 of the 968 projects had no difference at all.

The other 136 had at least one. A project can be in several rows:

| Difference | Projects |
|---|---|
| The type of an argument or a result | 88 |
| The value of a constant | 36 |
| The number of arguments | 20 |
| The layout of a struct | 15 |
| A length that C does not expect | 12 |

**Most of those are not bugs either.** Together they are 615 differences. 324 are real but harmless, such as a signed type for
an unsigned one of the same size, or an extra last argument that C never looks at. 283 were false alarms: code for macOS
compared with a header of Linux, or a constant that only shares its name with another one. The next version reports about half
of those as `unchecked` instead.

**Eight are bugs**: seven mistakes, in six projects.

## What I had missed

I first read only about 30 of the differences, and wrote here that none needed a new fix. A second pass over all
615 found these. I read each one in the code of its project, and did not run the projects:

| Project | What happens | In use? |
|---|---|---|
| [spurt](https://github.com/tosage05/spurt) | A function is linked to another one with one more argument, so the text of a JavaScript error is always empty | Yes |
| [zelda-blood-recomp](https://github.com/IgorWarzocha/zelda-blood-recomp/pull/428) | `@ptr` drops the length, so C takes the size of a buffer from whatever is in the register | Yes |
| [sideglide](https://github.com/Johnnycarriere215/sideglide/pull/1) | The length of a buffer lands in the timeout: 16 ms instead of no wait | Yes |
| [lysis](https://github.com/Timmy6942025/lysis) | `fcntl` returns an `int`, declared as `i64`: -1 arrives as 4294967295, so the error is not seen. Also, a wrong `memcpy` | `fcntl` yes, `memcpy` no |
| [rhage](https://github.com/Zingzy/rhage) | A `CStr` field takes 16 bytes and the `const char *` of C takes 8, so the other fields move | Not yet |
| [moss](https://github.com/jrmd/moss) | The same, in an array of strings | Not yet |

They all compile, and those in use go on with a wrong value instead of stopping.

## The mistake worth knowing

They are all about the same detail. In Blood, `[f32]` passes **two** things to C, a pointer and a length. `@ptr` passes only
the pointer. Both compile, whatever C expects.

**One too few.** In [sherpa-onnx-blood](https://github.com/sankity/sherpa-onnx-blood/pull/1), C takes the samples and their
length, and the declaration had `@ptr`:

```diff
-        @ptr flat: [f32],
+        flat: [f32],
         num_channels: i32,
```

Without the length, every later argument moves one place. C read the number of channels as the length, and separating audio
crashed with SIGSEGV. In [bloodengine](https://github.com/4cecoder/bloodengine/pull/2) it was the last argument, so C took the
size of a buffer from whatever was in the register.

**One too many.** In [sudu](https://github.com/Bernardxu123/sudu/pull/2), C takes two pointers, and the declaration had no
`@ptr`. C would take the length of the first buffer, 4, as the address of the second one, and write there. Nothing called that
function yet.

At the end of the arguments, one too many is harmless, and that is why it is easy to miss: the same line copied to a function
with one more argument is a crash.

## Check yours

It needs clang and Python, but not Blood:

```sh
uvx blood-bindgen check mylib.h src/
```

It prints `correct`, `incorrect` and `unchecked`. The last one matters: it is what the tool cannot prove, and it says so
instead of guessing. It does not know who frees a pointer, or how long C keeps it.

There is a [GitHub Action](reference.md#in-a-pull-request) for pull requests, and if you have no bindings yet,
`blood-bindgen generate` writes them from the header. If it says something wrong about your code,
[tell me](https://github.com/DiegoCraft26/blood-bindgen/issues): that is the most useful report.
