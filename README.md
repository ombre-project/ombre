# Ombre ("Phoenix" v2.0.0)

Copyright (c) 2018-2026, The Ombre Project
Copyright (c) 2014-2026, The Monero Project

**Ombre (`OMB`)** is a lightweight, fast, private, and untraceable Proof-of-Work cryptocurrency built as a clean, from-scratch rebuild on **Monero `v0.18.5.4` ("Fluorine Fermi")**.

Continuing the original Ombre mission—a fast **60-second** privacy coin with **no ICO, no premine, and no masternodes**—**Ombre "Phoenix" `v2.0.0`** upgrades the entire protocol to modern Monero cryptography (RingCT, Bulletproofs+, View Tags, CLSAG, RandomX) while removing the legacy 1.x development tax completely so **100% of mined block rewards go to miners**.

---

## Table of Contents

1. [Key Specifications & Changes vs. Monero v0.18.5.4](#key-specifications--changes-vs-monero-v01854)
2. [Changes vs. Legacy Ombre 1.x](#changes-vs-legacy-ombre-1x)
3. [Emission Formula, Chart, and Schedule](#emission-formula-chart-and-schedule)
4. [Legacy 1.x Migration & Data Safety](#legacy-1x-migration--data-safety)
5. [Building from Source](#building-from-source)
6. [Running a Node, Wallet, and Solo Mining](#running-a-node-wallet-and-solo-mining)
7. [Environment Variables & Ports](#environment-variables--ports)
8. [Testing & Verification Suite](#testing--verification-suite)
9. [Ecosystem & Companion Tools](#ecosystem--companion-tools)
10. [Security & License](#security--license)

---

## Key Specifications & Changes vs. Monero v0.18.5.4

Ombre `v2.0.0` preserves Monero `v0.18.5.4`'s audited privacy, ring-signature, and database core while applying strict network isolation, Ombre's monetary policy, and domain-separated PoW:

| Parameter | Monero `v0.18.5.4` | Ombre "Phoenix" `v2.0.0` | Rationale |
| :--- | :--- | :--- | :--- |
| **Ticker & Atomic Units** | `XMR` ($10^{12}$, 12 decimals) | **`OMB`** ($10^{9}$, **9 decimals**) | Matches legacy Ombre denomination (`1 OMB = 1,000,000,000` atomic units). |
| **Maximum Supply** | Uncapped (0.6 XMR tail emission) | **`1,000,000,000 OMB` hard cap** | Fixed 1 billion supply with **zero tail emission**. |
| **Emission Formula** | $(2^{64}-1 - A) \gg 19$, min `0.6 XMR` | $\lfloor (10^{18} - A) / 50{,}000{,}000 \rfloor$ | Smooth exponential decay (~65.94-year half-life), no abrupt halving cliffs. |
| **Block Target** | 120 seconds | **60 seconds** | Faster confirmations (1,440 blocks/day; 525,600 blocks/year). |
| **Proof of Work** | RandomX v1 (`rx/0`, salt `"RandomX\x03"`) | **RandomX v1 (`"OmbreRX1"` salt)** | Keeps audited RandomX v1 VM/JIT intact while blocking stock `rx/0` botnets and hash-rental attacks. |
| **Hard Fork Baseline** | HF v1 -> v16 across chain history | **HF v16 active from Block 1** | Enables CLSAG, Bulletproofs+, View Tags, and 16-ring size from genesis without legacy fork debt. |
| **Future Timestamp Limit** | 2 hours (`7200 s`) | **10 minutes (`600 s`)** | Tighter protection against timestamp manipulation on a 60-second chain. |
| **Unlock Windows** | 10 blocks (tx) / 60 blocks (coinbase) | **10 blocks (~10 min) / 60 blocks (~60 min)** | Preserves block-count security at half the wall-clock wait time. |
| **Developer Fee / Tax** | 0% | **0%** | 100% of every mined block reward goes directly to the miner. |
| **Mainnet Ports (P2P / RPC)** | `18080` / `18081` | **`19743`** / **`19744`** | Complete P2P and RPC port isolation from Monero nodes. |
| **Testnet Ports (P2P / RPC)** | `28080` / `28081` | **`29743`** / **`29744`** | Isolated testnet ports. |
| **Stagenet Ports (P2P / RPC)** | `38080` / `38081` | **`39743`** / **`39744`** | Isolated stagenet ports. |
| **Address Prefixes (Mainnet)** | `4...` / `8...` | **Primary `2...` / Subaddress `3...`** | Visually distinct addresses preventing accidental cross-chain sends. |
| **Binaries & Data Dir** | `monerod`, `monero-*`, `~/.bitmonero` | **`ombred`, `ombre-*`, `~/.ombre`** | Full binary, service, config, and directory separation. |
| **Environment Variables** | `MONERO_*` | **`OMBRE_*`** | All runtime variables renamed (`OMBRE_LOGS`, `OMBRE_RANDOMX_FULL_MEM`, `OMBRE_USE_SOFTWARE_AES`). |
| **Upstream Monero Services** | Monero seeds, checkpoints, DNS Pulse, auto-update | **Removed** | Eliminates accidental connections or telemetry to Monero infrastructure. |
| **Hardware Wallets** | Ledger + Trezor | **Ledger removed** (`USE_DEVICE_LEDGER=0`) | Removes `libhidapi` dependency and Monero-specific Ledger app coupling. |
| **Legacy 1.x Support** | N/A | **Deterministic Block 1 claims + safe rejection** | Allows verifiable 1.x balance recovery while refusing to corrupt legacy LMDB/wallet files. |

---

## Changes vs. Legacy Ombre 1.x

* **Modern Privacy Core:** Replaces the legacy CryptoNote 1.x codebase with Monero `v0.18.5.4` (CLSAG ring signatures, Bulletproofs+, View Tags, mandatory RingCT, modern P2P/Dandelion++).
* **0% Development Reward:** Legacy Ombre 1.x unlocked a dynamic project development reward starting at 6% of each block reward and decaying to 0% over 10 years (up to 2% of total supply). **Ombre `v2.0.0` removes the dev fund completely.**
* **RandomX PoW (`"OmbreRX1"`):** Moves from legacy CryptoNight variants to CPU-friendly, ASIC-resistant RandomX v1 with Ombre's dedicated Argon2 salt.
* **Clean Genesis + Verifiable Legacy Claims:** Replaces the stagnant legacy chain with a fresh HF v16 blockchain and deterministic Block 1 legacy claim support.

---

## Emission Formula, Chart, and Schedule

### Monetary Constants

* **Maximum Supply ($M$):** $1{,}000{,}000{,}000\text{ OMB} = 10^{18}\text{ atomic units}$
* **Atomic Unit Precision:** $9$ decimal places ($1\text{ OMB} = 10^{9}\text{ atomic units}$)
* **Emission Divisor ($D$):** $50{,}000{,}000$
* **Block Target ($T$):** $60\text{ seconds}$ ($1{,}440\text{ blocks/day}$, $525{,}600\text{ blocks/year}$ at 365 days/year)
* **Tail Emission:** $0\text{ OMB}$

### Emission Formula

At block $n$, given the cumulative already-generated supply $A_n$ (in atomic units), the exact consensus base block reward is:

$$R_n = \left\lfloor \frac{10^{18} - A_n}{50{,}000{,}000} \right\rfloor \quad \text{(in atomic units)}$$

In continuous form, the emitted supply $A(n)$ and block reward $R(n)$ follow an exact smooth exponential decay with time constant $\tau = 50{,}000{,}000\text{ blocks} \approx 95.13\text{ years}$ and **half-life $t_{1/2} = \tau \ln(2) \approx 34{,}657{,}359\text{ blocks} \approx 65.94\text{ years}$**:

$$A(n) \approx M - (M - A_1)\,e^{-n / 50{,}000{,}000}, \qquad R(n) \approx \frac{M - A_1}{50{,}000{,}000}\,e^{-n / 50{,}000{,}000}$$

* **Baseline starting reward ($A = 0$):** $\frac{10^{18}}{50{,}000{,}000} = 20.000000000\text{ OMB/block}$ ($28{,}800\text{ OMB/day}$).
* **Effect of Block 1 Legacy Claims ($A_1$):** Because $A_1$ is counted inside $A_n$, legacy claims minted in Block 1 do **not** inflate the `1,000,000,000 OMB` cap. Instead, Block 2 starts smoothly at $20 \times (1 - A_1 / 10^{18})\text{ OMB}$ and the remaining supply $M - A_1$ decays with the same `65.94`-year half-life.

### Emission Chart (Baseline Curve, $A_1 = 0$)

![Emission Chart](./docs/images/gemini-svg.svg)

<!--
```mermaid
xychart-beta
    title "Ombre (OMB) Cumulative Supply Emission Curve (0 to 500 Years)"
    x-axis "Years Since Launch (525,600 blocks/year)" [0, 5, 10, 20, 30, 50, 66, 100, 150, 200, 300, 500]
    y-axis "Cumulative Supply (Million OMB)" 0 --> 1000
    line [0, 51.2, 99.8, 189.6, 270.5, 408.8, 500.0, 650.5, 793.4, 877.8, 957.3, 994.8]
```

```mermaid
xychart-beta
    title "Ombre (OMB) Base Block Reward Decay (0 to 500 Years)"
    x-axis "Years Since Launch (525,600 blocks/year)" [0, 5, 10, 20, 30, 50, 66, 100, 150, 200, 300, 500]
    y-axis "Base Block Reward (OMB)" 0 --> 20
    line [20.00, 18.98, 18.00, 16.21, 14.59, 11.82, 10.00, 6.99, 4.13, 2.44, 0.85, 0.10]
```

-->

### Emission Schedule Table (Baseline $A_1 = 0$, 525,600 Blocks/Year)

| Year | Block Height | Block Reward (OMB) | Cumulative Supply (OMB) | % of 1B Cap | Remaining Supply (OMB) |
| ---: | ---: | ---: | ---: | ---: | ---: |
| **0** | 0 | 20.0000 | 0 | 0.00% | 1,000,000,000 |
| **1** | 525,600 | 19.7909 | 10,456,940 | 1.05% | 989,543,060 |
| **2** | 1,051,200 | 19.5839 | 20,804,530 | 2.08% | 979,195,470 |
| **5** | 2,628,000 | 18.9759 | 51,202,600 | 5.12% | 948,797,400 |
| **10** | 5,256,000 | 18.0043 | 99,783,490 | 9.98% | 900,216,510 |
| **20** | 10,512,000 | 16.2078 | 189,610,230 | 18.96% | 810,389,770 |
| **30** | 15,768,000 | 14.5905 | 270,473,750 | 27.05% | 729,526,250 |
| **50** | 26,280,000 | 11.8240 | 408,799,390 | 40.88% | 591,200,610 |
| **65.94** *(half-life)* | 34,657,359 | 10.0000 | 500,000,000 | 50.00% | 500,000,000 |
| **100** | 52,560,000 | 6.9904 | 650,481,840 | 65.05% | 349,518,160 |
| **150** | 78,840,000 | 4.1327 | 793,364,650 | 79.34% | 206,635,350 |
| **200** | 105,120,000 | 2.4433 | 877,837,060 | 87.78% | 122,162,940 |
| **300** | 157,680,000 | 0.8540 | 957,301,830 | 95.73% | 42,698,170 |
| **500** | 262,800,000 | 0.1043 | 994,783,860 | 99.48% | 5,216,140 |

---

## Legacy 1.x Migration & Data Safety

* **Non-Destructive Legacy Protection:** `ombred` refuses to open legacy Ombre `1.x` LMDB databases (`data.mdb`) and `ombre-wallet-cli` refuses legacy `1.x` `.keys` wallet files **without modifying or corrupting them**. Even so, back up legacy directories or launch `ombred` with `--data-dir /path/to/ombre-v2`.
* **Deterministic Block 1 Claims:** Legacy holders can verify and prepare claims using the standalone Python 3.15+ (standard library only) utilities in `utils/ombre/legacy.py` and `utils/ombre/block1.py`.

---

## Building from Source

Always clone recursively so submodules (`external/randomx`, `external/rapidjson`, `external/supercop`, `external/trezor-common`) are fetched:

```bash
git clone --recursive [https://git.code.sf.net/p/ombre/code](https://git.code.sf.net/p/ombre/code) ombre
cd ombre
```

### Memory & Parallel Jobs (`-j`)

Compiling `src/wallet/wallet2.cpp` peaks at roughly **3.1 GB RAM** per compiler process:
* **16 GB RAM:** `-j4` (or `-j2` with desktop apps open)
* **8 GB RAM:** `-j2`
* **Under 6 GB RAM (e.g., 1.5–4 GB):** Add a **4 GB swap file** and compile with `-j1` (`nice -n 19 make -j1`).

### Linux (Debian / Ubuntu — Native Build)

```bash
sudo apt update && sudo apt install -y \
  git build-essential cmake pkg-config \
  libboost-all-dev libssl-dev libzmq3-dev libunbound-dev libsodium-dev \
  libunwind-dev liblzma-dev libreadline-dev libexpat1-dev \
  libpgm-dev libnorm-dev ccache

cmake -S . -B build/release \
      -DCMAKE_BUILD_TYPE=Release \
      -DARCH=native \
      -DBUILD_TESTS=OFF \
      -DUSE_DEVICE_TREZOR=OFF
cmake --build build/release -j4
```

*(For portable `x86_64` binaries that run on older CPUs, replace `-DARCH=native` with `-DARCH=x86-64`. For universal zero-`glibc` static Linux releases, build with the self-contained Bootlin `musl` toolchain and `contrib/depends` using `-DSTACK_TRACE=OFF -DUSE_READLINE=OFF -DSTATIC=ON -DCMAKE_EXE_LINKER_FLAGS_RELEASE="-no-pie -static"`.)*

### Windows (64-bit via MSYS2 MINGW64)

Install [MSYS2](https://www.msys2.org/) to `C:\msys64`, open **MSYS2 MINGW64**, update with `pacman -Syu`, then run:

```bash
pacman -S --needed git make \
  mingw-w64-x86_64-toolchain mingw-w64-x86_64-cmake \
  mingw-w64-x86_64-boost mingw-w64-x86_64-openssl \
  mingw-w64-x86_64-zeromq mingw-w64-x86_64-libsodium \
  mingw-w64-x86_64-unbound mingw-w64-x86_64-ccache

cmake -G "MSYS Makefiles" -S . -B build/release-win64 \
      -DCMAKE_BUILD_TYPE=Release -DSTATIC=ON -DBUILD_64=ON \
      -DARCH=x86-64 -DBUILD_TESTS=OFF -DUSE_DEVICE_TREZOR=OFF
cmake --build build/release-win64 -j4
```

### macOS (Intel `x86_64` & Apple Silicon `arm64`)

```bash
xcode-select --install
brew install git cmake pkg-config boost openssl@3 zeromq libsodium unbound readline ccache

# Use -DARCH=x86-64 on Intel Mac, or -DARCH=armv8-a on Apple Silicon
cmake -S . -B build/release \
      -DCMAKE_BUILD_TYPE=Release \
      -DARCH=armv8-a \
      -DOPENSSL_ROOT_DIR="$(brew --prefix openssl@3)" \
      -DBUILD_TESTS=OFF \
      -DUSE_DEVICE_TREZOR=OFF
cmake --build build/release -j4
```

*(On macOS with Homebrew's OpenSSL 4 `unbound` formula, build `unbound` against `openssl@3` if CMake reports OpenSSL header/linker conflicts.)*

All 14 compiled binaries appear in `build/release/bin/`: `ombred`, `ombre-wallet-cli`, `ombre-wallet-rpc`, `ombre-gen-ssl-cert`, `ombre-gen-trusted-multisig`, and the 9 `ombre-blockchain-*` utilities.

---

## Running a Node, Wallet, and Solo Mining

### Hardware & Operational Requirements

* **System clock:** Keep NTP active (`systemd-timesyncd` or `chrony`). Ombre enforces a strict **10-minute future-timestamp limit**.
* **Non-mining full node:** 64-bit CPU, **1 GB+ RAM** (uses 256 MiB RandomX light cache), SSD recommended. Pass `--prune-blockchain` to reduce disk footprint by ~2/3.
* **Solo-mining node (fast mode):** **4 GB+ RAM** (8 GB+ recommended for the 2,080 MiB RandomX `"OmbreRX1"` dataset), CPU with AES-NI and 2 MiB L3 cache per mining thread.

### Create a Mainnet Wallet

```bash
./build/release/bin/ombre-wallet-cli --generate-new-wallet ~/ombre-wallet --mnemonic-language English
```

Write down the 25-word mnemonic seed offline. Primary mainnet addresses start with `2`.

### Start a Non-Mining Node (Works on Low-RAM Machines)

```bash
./build/release/bin/ombred --prune-blockchain --no-igd
```

### Solo Mine Directly with `ombred` (Machines with 8 GB+ RAM)

Optional on Linux (15–30% faster RandomX hashing):

```bash
sudo sysctl -w vm.nr_hugepages=1280
```

Launch `ombred` with your **primary** Ombre address (`2...`) and `N = min(physical_cores, floor(L3_cache_MiB / 2))`:

```bash
OMBRE_RANDOMX_FULL_MEM=1 ./build/release/bin/ombred \
  --start-mining <YOUR_PRIMARY_OMBRE_ADDRESS> \
  --mining-threads 4
```

Inside the interactive daemon console, use `status`, `mining_status`, `show_hr`, `stop_mining`, and `exit` (always shut down cleanly rather than killing LMDB with `kill -9`). A sample configuration file ships in `utils/conf/ombred.conf` and a systemd unit in `utils/systemd/ombred.service`.

---

## Environment Variables & Ports

| Variable | Description |
| :--- | :--- |
| `OMBRE_RANDOMX_FULL_MEM=1` | Allocates the 2,080 MiB RandomX fast dataset for verification/sync (use only on 4 GB+ RAM systems). |
| `OMBRE_LOGS="*:INFO"` | Configures logging categories and verbosity (replaces `MONERO_LOGS`). |
| `OMBRE_USE_SOFTWARE_AES=1` | Forces software AES on CPUs or VMs without hardware AES-NI. |
| `DNS_PUBLIC=tcp://9.9.9.9` | Routes DNSSEC lookups over TCP if a local router strips DNSSEC responses. |

Keep unrestricted RPC (`19744`) bound to `127.0.0.1`. If exposing a public wallet node, bind a separate restricted RPC port (`--rpc-restricted-bind-ip 0.0.0.0 --rpc-restricted-bind-port 19745 --confirm-external-bind`).

---

## Testing & Verification Suite

Ombre includes both upstream Monero tests and an isolated Ombre regression suite (`tests/ombre/run-tests.py`, requires 4.5 GB+ RAM for functional RPC tests):

```bash
cmake -S . -B build/tests -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTS=ON
cmake --build build/tests -j4 unit_tests core_tests make_test_signature cpu_power_test \
  hash-tests hash-target-tests cncrypto-tests cnv4-jit-tests \
  difficulty-tests block_weight monero-wallet-crypto-bench

python3 tests/ombre/run-tests.py unit
python3 tests/ombre/run-tests.py ctest
python3 tests/ombre/run-tests.py checks
```

Verified release baseline: **1,270 unit tests**, **18 CTest suites**, **175 core tests**, **19 functional RPC tests**, and **21 custom Ombre regression scripts (297 checks)** at 100% pass.

---

## Ecosystem & Companion Tools

Planned and in-progress companion ports for Ombre "Phoenix" `v2.0.0`:
* **XMRig** — `"OmbreRX1"` Argon2 salt support (including explicit light-mode mining for low-RAM machines)
* **P2Pool (`v4.18.1`)** — Decentralized pool mining for Ombre
* **Onion Blockchain Explorer** — Privacy-preserving block explorer
* **Browser SPV Wallet** — Lightweight client-side wallet
* **Website & Documentation** — Multilingual static site (`ombre.network`)

---

## Security & License

* **Security:** Never expose unrestricted `ombred` or `ombre-wallet-rpc` ports to the public internet. Verify release archive SHA-256 checksums before running prebuilt binaries.
* **License:** Released under the **3-Clause BSD License** (see [LICENSE](LICENSE)).
