# Native libraries

```toml
[natives.celeris_physics]
cmake_dir = "native"            # the CMake project; without it, the repository has the binaries
platforms = ["linux-x86_64", "linux-aarch64", "windows-x86_64", "macos-x86_64", "macos-aarch64"]
required = false                # the mod runs without it (default true)
jni_classes = "Jni*Kernel"      # the classes, by file name, whose native methods it implements
glibc = "2.17"                  # CI refuses a Linux build that needs a newer one
headers = "native/include"      # published as the native-headers artifact
jar_name_linux = "libfoo.so.1"  # name inside the jar, also _windows and _macos
ci_linux_script = "native/build-linux.sh"  # builds every Linux platform in one CI job
```

Only the first three matter for most. CI builds every platform from source, on a machine of its own, and the
repository must not have binaries that `cmake_dir` builds: CI stops if it finds one.

## Building them

They live in `natives/<os>/<arch>/`, which git ignores, and go into the jar as `natives/<os>-<arch>/`.

| Task | Does |
|---|---|
| `buildNative<Name>` | builds it for this machine with CMake and runs its CTest suite |
| `buildNatives` | builds all of them |
| `nativeHeaders<Name>` | zips `headers` |
| `verifyJniSymbols<Name>` | compares what every built library exports with the `native` methods of `jni_classes`; part of `check` |

| Property | Does |
|---|---|
| `-Pbichal.native.build=true` | builds this machine's before the jar. Without it a local jar has what `natives/` has |
| `-Pbichal.native.strict=true` | CI: a missing platform fails the build, and the tests get `REQUIRE_LIBRARIES=1` so that none skips itself for lack of a library |
| `-Pbichal.native.mode=fat\|auto\|off` | every platform there is, this machine's only, or none |
| `-Pbichal.native.target=<os>-<arch>` | that platform only |
| `-Pbichal.native.buildType`, `cmakeArgs`, `test` | CMake's build type, more arguments for it, and whether to run CTest |

## Keeping them small

There is one for each system in the file most players download, so what a library carries counts five times. Three things
took a third off those of Celeris and Tessera without changing a byte of what they compute:

- Export only what Java calls. Whatever is exported is kept, used or not, and a static `libstdc++` or `zstd` exports
  hundreds of names: `-Wl,--exclude-libs,ALL` or a version script on Linux, `-exported_symbol` on macOS, with
  `-ffunction-sections -fdata-sections` and `--gc-sections` (`-dead_strip`) to drop the rest.
- Look at what the initialiser of a third-party library reaches. The one of Basis Universal fills the tables of every format.
- Strip it (`-s`, `-Wl,-x`), and leave out the unwind tables of what is built without exceptions.

`nm -S --size-sort -C` on the library before it is stripped, or the linker's `-Map`, says what is in it.

## Results of the tests

Results of the tests are not reused on a machine with another CPU: a kernel picks its code by what the CPU has.

## Third-party sources

What a library compiles but the repository should not carry is pinned here, and `bichal vendor` fetches it. CI does it
before each native build.

```toml
[vendor.astcenc]
git     = "https://github.com/ARM-software/astc-encoder.git"
commit  = "d0f91386350222fcbf6da533c0f7a3f9b5c6b783"
dest    = "native/vendor/astcenc"
copy    = ["Source/astcenc*.cpp", "Source/astcenc*.h"]   # globs from the repository's root, copied flat
skip    = ["astcenccli_*"]                               # file names left out of them
rename  = { "LICENSE.txt" = "LICENSE" }                  # single files, with the name they get
patches = ["native/vendor/patches/astcenc.patch"]        # unified diffs of the mod, applied last
```

`dest` keeps a `.vendored.json` with the pin and the files written. An up-to-date directory is left alone, and a new pin
replaces exactly what the old one wrote. `--check` only reports, `--force` fetches again.

Its license goes in [`[legal.third_party]`](Shared-files-and-licenses.md#licenses).
