# Ombre Release Checklist

Follow this checklist in order before tagging and publishing any Ombre release
binary on SourceForge FRS (`https://sourceforge.net/projects/ombre/files/`).

## 1. Version & Metadata Bump

* [ ] Update `DEF_MONERO_VERSION` / Ombre version string and release codename
      in `src/version.cpp.in` (e.g., `2.0.0`, `"Phoenix"`).
* [ ] Confirm `README.md` and `docs/` reflect all breaking changes, ports, and
      build instructions.
* [ ] Confirm zero leftover upstream Monero references (`monerod`, `18080`,
      `18081`, `MONERO_*`, Monero seeds/checkpoints) in user-facing docs and
      configs (`utils/conf/ombred.conf`, `utils/systemd/ombred.service`).
* [ ] Mainnet launch values in `src/cryptonote_config.h`: `LAUNCH_TIMESTAMP`,
      `LAUNCH_MIN_DIFFICULTY` and `BLOCK1_CLAIMS_TX_HASH`, the last computed
      with a launch secret (`utils/ombre/block1.py secret`, then `hash
      --secret`). The secret stays offline and private; block 1 is mined
      before the launch without `--submit`, and its file is as private as the
      secret until it is sent at `LAUNCH_TIMESTAMP` with `block1.py submit`.
      The secret is published once the nodes have block 1. The steps are at
      the top of `utils/ombre/block1.py`.

## 2. Full Test Suite Gate (All Suites Passing)

* [ ] Build all test binaries from a clean directory with `-DBUILD_TESTS=ON`.
* [ ] Run and record clean passes across all suites using **Python 3.15+**
      (install `requests`, `psutil`, `monotonic`, `pyzmq`, and `deepdiff` for
      functional RPC tests and the 3.11 check):
  * `python3.15 tests/ombre/run-tests.py unit` (unit tests)
  * `python3.15 tests/ombre/run-tests.py ctest` (CTest suites)
  * `python3.15 tests/ombre/run-tests.py checks` (custom Ombre regression checks)
  * Core tests (`core_tests`) and functional RPC tests (4.5 GB+ RAM host)
* [ ] Verify `utils/ombre/legacy.py` and `utils/ombre/block1.py` deterministic
      outputs match expected test vectors on Python 3.15+.
* [ ] Perform multi-node local network smoke test (mining, sync, transaction
      relay, wallet send/receive, clean shutdown) across at least two machines.

## 3. Git Tagging

* [ ] Confirm `git status` is clean on the release commit.
* [ ] Create a GPG-signed annotated tag and push it to SourceForge:

```bash
git tag -s v2.0.0 -m "Ombre Phoenix v2.0.0"
git push origin main v2.0.0
```

## 4. Portable Release Builds

Build from a clean clone (`git clone https://git.code.sf.net/p/ombre/code ombre`)
checked out at the exact release tag:

* [ ] **Linux `x86_64` (Universal Static `musl`):**
  * Built on Debian 13 using Bootlin `x86-64--musl--stable-2021.11-5` +
    `contrib/depends`, `-DARCH=x86-64`, `-DSTACK_TRACE=OFF`,
    `-DUSE_READLINE=OFF`, `-DUSE_DEVICE_TREZOR=OFF`, `-DSTATIC=ON`,
    `-DCMAKE_EXE_LINKER_FLAGS="-no-pie -static"`,
    `-DCMAKE_EXE_LINKER_FLAGS_RELEASE="-no-pie -static"`,
    `-DCMAKE_LINK_SEARCH_START_STATIC=ON`, `-DCMAKE_LINK_SEARCH_END_STATIC=ON`.
  * Audit all 14 executables in `bin/`: zero `PT_INTERP` headers (`readelf -l`),
    `ldd` shows `not a dynamic executable` / `statically linked`.
  * Strip with `x86_64-pc-linux-musl-strip` and re-test `--version`.
  * Package as `ombre-linux-x64-v2.0.0.tar.bz2`.
* [ ] **Windows `x86_64` (MSYS2 MINGW64 — untested on `v2.0.0`, when ready):**
  * Built with `make USE_SINGLE_BUILDDIR=1 release-static-win64`.
  * Confirm no stray MinGW DLL dependencies (`objdump -p ombred.exe | grep "DLL Name"`).
  * Package as `ombre-win-x64-v2.0.0.zip`.
* [ ] **macOS `arm64` / `x86_64` (untested on `v2.0.0`, when ready):**
  * Built with `-DARCH=armv8-a` (`arm64`) and/or `-DARCH=x86-64` (Intel) against `openssl@3`.
  * Package as `ombre-mac-armv8-v2.0.0.tar.bz2` and `ombre-mac-x64-v2.0.0.tar.bz2`.

## 5. Checksums, GPG Signature, and SourceForge FRS Upload

* [ ] Stage all release archives in `build/sf-release/v2.0.0/`.
* [ ] Generate combined `SHA256SUMS.txt` and detached GPG signature:

```bash
(cd build/sf-release/v2.0.0 && sha256sum ombre-*-v2.0.0.* > SHA256SUMS.txt)
gpg --armor --detach-sign --output build/sf-release/v2.0.0/SHA256SUMS.txt.asc \
  build/sf-release/v2.0.0/SHA256SUMS.txt
gpg --verify build/sf-release/v2.0.0/SHA256SUMS.txt.asc \
  build/sf-release/v2.0.0/SHA256SUMS.txt
```

* [ ] Add concise release notes as `build/sf-release/v2.0.0/README.rst` (under 64 KB).
* [ ] Upload via `rsync` over SSH to `/home/frs/project/ombre/v2.0.0/` (never
      overwrite an already-published filename).
* [ ] In SourceForge File Manager (`i` icon):
  * Set **Default download for** -> **Linux** (`ombre-linux-x64-v2.0.0.tar.bz2`),
    **Windows** (`ombre-win-x64-v2.0.0.zip`), and **Mac** (`ombre-mac-armv8-v2.0.0.tar.bz2`).
  * Check **Exclude stats** on `SHA256SUMS.txt`, `SHA256SUMS.txt.asc`, and `README.rst`.

## 6. Post-Release Verification

* [ ] Download each published archive from SourceForge's public mirror URL into
      a clean temporary directory and verify `sha256sum -c SHA256SUMS.txt` and
      `gpg --verify SHA256SUMS.txt.asc SHA256SUMS.txt`.
* [ ] Test `/files/latest/download` OS routing with `curl -sI -A ...`.
* [ ] Publish release notes and checksums on `ombre.network`.
