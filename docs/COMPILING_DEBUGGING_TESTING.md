# Compiling, Debugging, and Testing Ombre Efficiently

This guide covers CMake workflows, memory sizing, static release builds, and
test execution for **Ombre "Phoenix" `v2.0.0`** (based on Monero `v0.18.5.4`).

## Memory & Parallel Build Sizing

Compiling `src/wallet/wallet2.cpp` peaks at roughly **3.1 GB RAM** per compiler
job:

| Available RAM | Recommended `-j` | Notes |
| :--- | :---: | :--- |
| **16 GB+** | `-j4` | Use `-j2` if running browsers or IDEs concurrently |
| **8 GB** | `-j2` | Safe default for desktop development |
| **Under 6 GB** | `-j1` | Add a 4 GB swap file and use `nice -n 19` |

## Fast Development Builds (Shared Libraries / TDD)

By default, Release builds link internal Ombre libraries statically, which
increases link time and disk usage during rapid iteration. Enable shared
internal libraries when developing or iterating on unit tests:

```bash
cmake -S . -B build/dev \
      -DCMAKE_BUILD_TYPE=Release \
      -DBUILD_SHARED_LIBS=ON \
      -DBUILD_TESTS=ON \
      -DUSE_DEVICE_TREZOR=OFF
cmake --build build/dev -j4 --target unit_tests
```

*(Note: Neither Ledger nor Trezor hardware wallets are supported in Ombre.)*

## Portable vs. Native CPU Targets

* **Local machine only:** `-DARCH=native` enables host CPU instructions.
* **Distributable `x86_64` binaries:** `-DARCH=x86-64` avoids host-only
  AVX/AVX2 instructions that crash with `SIGILL` on older CPUs. RandomX
  (`"OmbreRX1"`) still detects AES-NI and JIT support at runtime.
* **CPUs/VMs without AES-NI:** Run `OMBRE_USE_SOFTWARE_AES=1 ./ombred`.

## Zero-`glibc` Static Linux Release Builds (Debian 13 / Modern Hosts)

Modern hosts (such as Debian 13 with `glibc 2.41` and `GCC 14.2`) cannot build
`contrib/depends`'s Boost `1.69.0` with the host compiler and produce binaries
tied to `glibc 2.41`. To build universal static `x86_64` Linux binaries without
Docker or system modifications:

1. Download and relocate the self-contained Bootlin `x86-64--musl--stable-2021.11-5`
   toolchain (`GCC 10.3.0` + `musl`) into `build/toolchain/` and **append**
   `build/toolchain/bin` to the end of `PATH` (never prepend, to avoid shadowing
   host `python3`).
2. Build `contrib/depends` with `BUILD=x86_64-pc-linux-gnu HOST=x86_64-pc-linux-musl`
   and override `x86_64_linux_*`, `linux_*`, and `host_*` compiler variables
   (never bare `CC`/`CXX`, which breaks `native_ccache`).
3. Configure CMake with the generated `toolchain.cmake` plus:

   ```bash
   -DARCH=x86-64 \
   -DSTACK_TRACE=OFF \
   -DUSE_READLINE=OFF \
   -DUSE_DEVICE_TREZOR=OFF \
   -DBUILD_TESTS=OFF \
   -DSTATIC=ON \
   -DCMAKE_EXE_LINKER_FLAGS="-no-pie -static" \
   -DCMAKE_EXE_LINKER_FLAGS_RELEASE="-no-pie -static" \
   -DCMAKE_LINK_SEARCH_START_STATIC=ON \
   -DCMAKE_LINK_SEARCH_END_STATIC=ON
   ```

4. Verify zero dynamic loader headers on every binary in `bin/`:

   ```bash
   readelf -l build/release-static-musl/bin/ombred | grep INTERP || echo "100% static"
   ```

## Generating IDE Project Files

List available CMake generators with `cmake --help`, for example Ninja or
Code::Blocks:

```bash
cmake -G "Ninja" -S . -B build/ninja -DCMAKE_BUILD_TYPE=Debug
cmake -G "CodeBlocks - Unix Makefiles" -S . -B build/cb -DCMAKE_BUILD_TYPE=Debug
```

## Debugging `ombred` and Wallets

Build with debug symbols (`-DCMAKE_BUILD_TYPE=Debug` or `RelWithDebInfo`) and
enable verbose categories via `OMBRE_LOGS` (replaces `MONERO_LOGS`):

```bash
OMBRE_LOGS="*:WARNING,cn:DEBUG,net.p2p:INFO" ./build/debug/bin/ombred --testnet
```

Shut down `ombred` cleanly (`exit` or `SIGINT`/`SIGTERM`) rather than `kill -9`
so LMDB flushes cleanly.

## Running the Ombre Test Suite

Ombre ships an isolated test runner at `tests/ombre/run-tests.py` covering
upstream Monero suites and Ombre-specific regression checks. The runner
requires **Python 3.15+** (Debian 13's system `python3` is 3.13, so invoke
`python3.15` explicitly):

```bash
cmake -S . -B build/tests -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTS=ON
cmake --build build/tests -j4 --target \
  unit_tests test_notifier core_tests make_test_signature cpu_power_test \
  hash-tests hash-target-tests cncrypto-tests cnv4-jit-tests \
  difficulty-tests block_weight monero-wallet-crypto-bench

# Run suites via the Ombre test runner
python3.15 tests/ombre/run-tests.py unit
python3.15 tests/ombre/run-tests.py ctest
python3.15 tests/ombre/run-tests.py checks
```

* **Functional RPC tests and the 3.11 check:** Require at least **4.5 GB**
  available RAM and the Python 3.15 packages `requests`, `psutil`, `monotonic`,
  `pyzmq`, and `deepdiff`.
* **Legacy 1.x claim utilities:** Test `utils/ombre/legacy.py` and
  `utils/ombre/block1.py` with Python 3.15+ (standard library only).
