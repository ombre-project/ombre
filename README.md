# Ombre ("Phoenix" v2.0.0)

Copyright (c) 2018-2026, The Ombre Project
Copyright (c) 2014-2026, The Monero Project

> **Status:** In development. The public testnet starts on **3 January 2027 at 10:00 UTC**: `ombred --testnet` joins it, and one person runs all five of its checkpoint signers. See [docs/TESTNET.md](docs/TESTNET.md). There is no public mainnet yet: it has no seed nodes and uses a year-2100 launch placeholder, so no block after Block 1 can be mined on mainnet until launch. The mainnet node, wallet, and mining commands below apply after launch.

**Ombre (`OMB`)** is a lightweight, fast, private, and untraceable Proof-of-Work cryptocurrency built as a clean, from-scratch rebuild on **Monero `v0.18.5.4` ("Fluorine Fermi")**. It also carries the fixes of Monero `v0.18.5.5` and forty later fixes.

Continuing the original Ombre mission—a fast **60-second** privacy coin with **no ICO, no developer premine, and no masternodes**—**Ombre "Phoenix" `v2.0.0`** upgrades the protocol to modern Monero cryptography (RingCT, Bulletproofs+, View Tags, CLSAG, RandomX) while removing the legacy 1.x development tax completely so **100% of mined block rewards go to miners**. Block 1 only re-issues the balances of verified legacy Ombre 1.x holders; legacy 1.x dev-fund addresses are excluded.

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
| **Ticker & Atomic Units** | `XMR` (10^12, 12 decimals) | **`OMB`** (10^9, **9 decimals**) | Matches legacy Ombre denomination (`1 OMB = 1,000,000,000` atomic units). |
| **Maximum Supply** | Uncapped (0.6 XMR tail emission) | **`1,000,000,000 OMB` hard cap** | Fixed 1 billion supply with **zero tail emission**. |
| **Emission Formula** | `(2^64 - 1 - A) >> 19`, min `0.6 XMR` | `floor((10^18 - A) / 50,000,000)` | Smooth exponential decay (~65.94-year half-life), no abrupt halving cliffs. |
| **Block Target** | 120 seconds | **60 seconds** | Faster confirmations (1,440 blocks/day; 525,600 blocks/year). |
| **Proof of Work** | RandomX v1 (`rx/0`, salt `"RandomX\x03"`) | **RandomX v1 (`"OmbreRX1"` salt)** | Keeps audited RandomX v1 VM/JIT intact while keeping unmodified stock `rx/0` miners off the network and making commodity `rx/0` hash-rental attacks harder. |
| **Hard Fork Baseline** | HF v1 -> v16 across chain history | **HF v16 active from Block 1** | Enables CLSAG, Bulletproofs+, View Tags, and 16-ring size from Block 1 without legacy fork debt. |
| **Future Timestamp Limit** | 2 hours (`7200 s`) | **10 minutes (`600 s`)** | Tighter protection against timestamp manipulation on a 60-second chain. |
| **Unlock Windows** | 10 blocks (tx) / 60 blocks (coinbase) | **10 blocks (~10 min) / 60 blocks (~60 min)** | Preserves block-count security at half the wall-clock wait time. |
| **Developer Fee / Tax** | 0% | **0%** | 100% of every mined block reward goes directly to the miner. |
| **Mainnet Default Ports (P2P / RPC / ZMQ RPC)** | `18080` / `18081` / `18082` | **`19743`** / **`19744`** / **`19745`** | Complete P2P, RPC, and ZMQ port isolation from Monero nodes. |
| **Testnet Default Ports (P2P / RPC / ZMQ RPC)** | `28080` / `28081` / `28082` | **`29743`** / **`29744`** / **`29745`** | Isolated testnet default ports. |
| **Stagenet Default Ports (P2P / RPC / ZMQ RPC)** | `38080` / `38081` / `38082` | **`39743`** / **`39744`** / **`39745`** | Isolated stagenet default ports. |
| **Address Prefixes (Mainnet)** | `4...` / `8...` | **Primary `2...` / Subaddress `3...`** | Visually distinct addresses preventing accidental cross-chain sends. |
| **Binaries & Data Dir** | `monerod`, `monero-*`, `~/.bitmonero` | **`ombred`, `ombre-*`, `~/.ombre`** | Full binary, service, config, and directory separation. |
| **Environment Variables** | `MONERO_*` | **`OMBRE_*`** | All runtime variables renamed (`OMBRE_LOGS`, `OMBRE_RANDOMX_FULL_MEM`, `OMBRE_USE_SOFTWARE_AES`). |
| **Upstream Monero Services** | Monero seeds, checkpoints, DNS Pulse, auto-update | **Removed** | Prevents accidental connections to Monero infrastructure. |
| **Reorganizations** | More work undoes any number of blocks | **Signed checkpoints every five blocks, and a limit of 600 blocks without them** | Whoever has most of the hash rate cannot undo payments that are settled. Testnet has its five signers; a release brings mainnet's. See [docs/SIGNED_CHECKPOINTS.md](docs/SIGNED_CHECKPOINTS.md). |
| **Hardware Wallets** | Ledger + Trezor | **Neither Ledger nor Trezor supported** | Removes `libhidapi` dependency and Monero-specific hardware-wallet coupling. |
| **Legacy 1.x Support** | N/A | **Deterministic Block 1 claims + safe rejection** | Allows verifiable 1.x balance recovery while refusing to corrupt legacy LMDB/wallet files. |

---

## Changes vs. Legacy Ombre 1.x

* **Modern Privacy Core:** Replaces the legacy CryptoNote 1.x codebase with Monero `v0.18.5.4` (CLSAG ring signatures, Bulletproofs+, View Tags, mandatory RingCT, modern P2P/Dandelion++).
* **0% Development Reward:** Legacy Ombre 1.x unlocked a dynamic project development reward starting at 6% of each block reward and decaying to 0% over 10 years (up to 2% of total supply). **Ombre `v2.0.0` removes the dev fund completely**, and legacy 1.x dev-fund addresses are excluded from Block 1 claims.
* **RandomX PoW (`"OmbreRX1"`):** Moves from legacy CryptoNight variants to CPU-friendly, ASIC-resistant RandomX v1 with Ombre's dedicated Argon2 salt.
* **Clean Genesis + Verifiable Legacy Claims:** Replaces the stagnant legacy chain with a fresh HF v16 blockchain and deterministic Block 1 legacy claim support.

---

## Emission Formula, Chart, and Schedule

### Monetary Constants

* **Maximum Supply (`M`):** `1,000,000,000 OMB` (`10^18` atomic units)
* **Genesis Block 0 Reward:** `20 OMB` (`20,000,000,000` atomic units)
* **Block 1 Legacy Claims (`A_1`):** Deterministic claim output for verified legacy Ombre 1.x holders, excluding 1.x dev-fund addresses (*illustrative value used below: `100,000,000 OMB` = `10^17` atomic units; exact final `A_1` depends on completed legacy claims*)
* **Mineable Supply from Block 2 Onward (`M - 20 OMB - A_1`):** `899,999,980 OMB` (under the 100M illustrative example)
* **Atomic Unit Precision:** 9 decimal places (`1 OMB = 10^9` atomic units)
* **Emission Divisor (`D`):** `50,000,000`
* **Block Target (`T`):** 60 seconds (`1,440` blocks/day; `525,600` blocks/year at 365 days/year)
* **Tail Emission:** `0 OMB`

### Emission Formula

* **Block 0 (Genesis):** Mints `20 OMB`.
* **Block 1 (Legacy Claims):** Mints the verified legacy claim total `A_1` atomically inside Block 1. Because `A_1` is counted inside already-generated coins, legacy claims never inflate the `1,000,000,000 OMB` cap.
* **Block `n >= 2` (Proof-of-Work Mining):** Given the cumulative already-generated supply `A(n-1)` (in atomic units, including Block 0's `20 OMB` and Block 1's `A_1`), the exact consensus base block reward is:

```text
R(n) = floor( (10^18 - A(n-1)) / 50,000,000 )    [in atomic units]
```

In continuous form after `k = n - 1` mined blocks, the total supply `A(k)` and base block reward `R(k)` follow a smooth exponential decay with time constant `tau = 50,000,000 blocks` (~95.13 years) and **mining half-life `t_1/2 = tau * ln(2) = 34,657,359 blocks` (~65.94 years)**:

```text
A(k) ~= M - (M - A_1) * exp(-k / 50,000,000)
R(k) ~= ((M - A_1) / 50,000,000) * exp(-k / 50,000,000)
```

Under the illustrative `A_1 = 100,000,000 OMB` assumption, Block 2 pays exactly **`17.999999600 OMB`** (`floor((10^18 - 10^17 - 20*10^9) / 50,000,000)`, because genesis Block 0 paid `20 OMB`, or roughly `25,920 OMB/day`). Under this 100M example, Block 1 claims represent about **91%** of circulating coins after Year 1 and **53%** after Year 10, with PoW-mined coins catching up to Block 1 claims after about **11 years** (~11.2 years). If the final verified `A_1` differs, Block 2 starts at `floor((10^18 - 20*10^9 - A_1) / 50,000,000)` atomic units and all subsequent mined supply figures scale proportionally.

### Emission Chart (Illustrative 100M Block 1)

![Ombre (OMB) Emission Schedule (Illustrative 100M Block 1)](https://sourceforge.net/p/ombre/code/ci/main/tree/docs/images/emission.png?format=raw)

```text
Ombre (OMB) Emission Overview (Illustrative Block 1 = 100M OMB)
[####] = Block 1 Legacy Claims (100M)   [====] = PoW Mined Supply

Year    Total Supply (% of 1B Cap)                              Reward/blk
------  ------------------------------------------------------  ----------
   0    [####                                    ]  10.0%       18.00 OMB
  10    [####====                                ]  19.0%       16.20 OMB
  20    [####=======                             ]  27.1%       14.59 OMB
  50    [####===============                     ]  46.8%       10.64 OMB
  55.9  [####================                    ]  50.0%       10.00 OMB  <- 50% cap
  65.9  [####==================                  ]  55.0%        9.00 OMB  <- Mining half-life
 100    [####=======================             ]  68.5%        6.29 OMB
 150    [####=============================       ]  81.4%        3.72 OMB
 200    [####================================    ]  89.0%        2.20 OMB
 300    [####==================================  ]  96.2%        0.77 OMB
 500    [####====================================]  99.5%        0.09 OMB
```

### Emission Schedule Table (Illustrative `A_1 = 100M OMB`, 525,600 Blocks/Year)

> **Note:** The `100,000,000 OMB` Block 1 legacy claim total below is an illustrative placeholder. Final figures update once the legacy claim window closes and `A_1` is finalized. Values are rounded to 4 decimal places for reward (Block 2 exact reward is `17.999999600 OMB`) and nearest whole OMB for supply.

| Year | Block Height | Block Reward (OMB) | Mined Supply (OMB) | Total Supply incl. Block 1 (OMB) | % of 1B Cap | Remaining Supply (OMB) |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **0** *(Block 1->2)* | 1 | 18.0000 | 0 | 100,000,000 | 10.00% | 900,000,000 |
| **1** | 525,601 | 17.8118 | 9,411,248 | 109,411,248 | 10.94% | 890,588,752 |
| **2** | 1,051,201 | 17.6255 | 18,724,083 | 118,724,083 | 11.87% | 881,275,917 |
| **5** | 2,628,001 | 17.0784 | 46,082,348 | 146,082,348 | 14.61% | 853,917,652 |
| **10** | 5,256,001 | 16.2039 | 89,805,159 | 189,805,159 | 18.98% | 810,194,841 |
| **20** | 10,512,001 | 14.5870 | 170,649,244 | 270,649,244 | 27.06% | 729,350,756 |
| **30** | 15,768,001 | 13.1315 | 243,426,422 | 343,426,422 | 34.34% | 656,573,578 |
| **50** | 26,280,001 | 10.6416 | 367,919,516 | 467,919,516 | 46.79% | 532,080,484 |
| **55.92** *(50% cap)* | 29,389,334 | 10.0000 | 400,000,000 | 500,000,000 | 50.00% | 500,000,000 |
| **65.94** *(half-life)* | 34,657,360 | 9.0000 | 450,000,000 | 550,000,000 | 55.00% | 450,000,000 |
| **100** | 52,560,001 | 6.2913 | 585,433,732 | 685,433,732 | 68.54% | 314,566,268 |
| **150** | 78,840,001 | 3.7194 | 714,028,253 | 814,028,253 | 81.40% | 185,971,747 |
| **200** | 105,120,001 | 2.1989 | 790,053,403 | 890,053,403 | 89.01% | 109,946,597 |
| **300** | 157,680,001 | 0.7686 | 861,571,677 | 961,571,677 | 96.16% | 38,428,323 |
| **500** | 262,800,001 | 0.0939 | 895,305,485 | 995,305,485 | 99.53% | 4,694,515 |

---

## Legacy 1.x Migration & Data Safety

* **Non-Destructive Legacy Protection:** `ombred` refuses to open legacy Ombre `1.x` LMDB databases (`data.mdb`) and `ombre-wallet-cli` refuses legacy `1.x` `.keys` wallet files **without modifying or corrupting them**. Even so, back up legacy directories or launch `ombred` with `--data-dir /path/to/ombre-v2`.
* **Deterministic Block 1 Claims (`utils/ombre/legacy.py` and `utils/ombre/block1.py`, Python 3.15+ standard library only):**
  * **Paid to the same keys:** Each claim is paid to the Ombre `v2.0.0` address that shares the legacy address's keys. Print the corresponding Ombre address with:
    ```bash
    python3.15 utils/ombre/legacy.py address <legacy address>
    ```
  * **Spendable from Block 61:** Claim outputs unlock after the standard 60-block coinbase lock window and can be spent starting at Block 61.
  * **Public manifest and amounts:** The published claims manifest lists every claiming address alongside its amount, and Block 1 outputs display claim amounts publicly on-chain.
  * **Independent manifest verification:** Anyone can rebuild Block 1's claims transaction from the published manifest and compare the resulting hash against `BLOCK1_CLAIMS_TX_HASH` in `src/cryptonote_config.h`. On mainnet the transaction also takes a 32-byte launch secret, so that nobody can build Block 1, and mine on it ahead of the launch, from the public manifest. The secret is published with Block 1 at launch; from then on:
    ```bash
    python3.15 utils/ombre/block1.py hash --network <mainnet|testnet|stagenet> --manifest <manifest.txt> --secret <launch-secret.txt>
    ```
    Before the launch, check your address and amount in the manifest. Testnet's synthetic test claims have no secret: leave out `--secret`.
  * **Offline seed and private-key safety:** Always run `legacy.py seed` **offline** and keep its output private—for legacy 14-word seeds (which have no native mnemonic counterpart in `ombre-wallet-cli`), `legacy.py seed` prints your raw private spend and view keys for `--generate-from-keys`. Never type or paste a wallet seed into any website.

---

## Building from Source

Clone the repository (`external/` is tracked directly in the repository; there are no Git submodules):

```bash
git clone https://git.code.sf.net/p/ombre/code ombre
cd ombre
```

The published programs come from [`release.yml`](.github/workflows/release.yml), which runs on GitHub's machines: static ones with `musl` for Linux, cross-compiled ones with MinGW-w64 and `contrib/depends` for Windows, and ones with Homebrew's libraries for macOS. On Windows, files and folders with letters like `é` in their names need Windows 10 version 1903 or newer.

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

*(For portable `x86_64` binaries that run on older CPUs, replace `-DARCH=native` with `-DARCH=x86-64`. For universal zero-`glibc` static Linux releases targeting broad distro compatibility across Debian 10–13, Ubuntu 18.04–26.04, RHEL/Rocky 8–10, Fedora, Arch, openSUSE, and Alpine, build with the self-contained Bootlin `musl` toolchain and `contrib/depends` using `-DSTACK_TRACE=OFF`, `-DUSE_READLINE=OFF`, `-DSTATIC=ON`, `-DCMAKE_EXE_LINKER_FLAGS="-no-pie -static"`, `-DCMAKE_EXE_LINKER_FLAGS_RELEASE="-no-pie -static"`, `-DCMAKE_LINK_SEARCH_START_STATIC=ON`, and `-DCMAKE_LINK_SEARCH_END_STATIC=ON`.)*

### Windows (64-bit via MSYS2 MINGW64 — Untested on `v2.0.0`)

Install [MSYS2](https://www.msys2.org/) to `C:\msys64`, open **MSYS2 MINGW64**, update with `pacman -Syu`, then run:

```bash
pacman -S --needed git make \
  mingw-w64-x86_64-toolchain mingw-w64-x86_64-cmake \
  mingw-w64-x86_64-boost mingw-w64-x86_64-openssl \
  mingw-w64-x86_64-zeromq mingw-w64-x86_64-libsodium \
  mingw-w64-x86_64-unbound mingw-w64-x86_64-ccache

make USE_SINGLE_BUILDDIR=1 release-static-win64
```

### macOS (Intel `x86_64` & Apple Silicon `arm64` — Untested on `v2.0.0`)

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

*(On macOS with Homebrew's OpenSSL 4 `unbound` formula, build `unbound` against `openssl@3` if CMake reports OpenSSL header or linker conflicts.)*

All 15 compiled binaries appear in `build/release/bin/`: `ombred`, `ombre-wallet-cli`, `ombre-wallet-rpc`, `ombre-checkpoint-signer` (for the [five checkpoint signers](docs/CHECKPOINT_SIGNER.md) only), `ombre-gen-ssl-cert`, `ombre-gen-trusted-multisig`, and the 9 `ombre-blockchain-*` utilities.

---

## Running a Node, Wallet, and Solo Mining

*(Mainnet commands below apply once mainnet launches; see the status note at the top of this file. For testnet see [docs/TESTNET.md](docs/TESTNET.md).)*

### Hardware & Operational Requirements

* **System clock:** Keep NTP active (`systemd-timesyncd` or `chrony`). Ombre enforces a strict **10-minute future-timestamp limit**.
* **Non-mining full node:** 64-bit CPU, **1 GB+ RAM** (uses 256 MiB RandomX light cache), SSD recommended. Pass `--prune-blockchain` to reduce disk footprint by roughly two-thirds, but not on a seed node: a new node cannot get the whole chain from pruned nodes alone.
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

Optional on Linux (typically 15–30% faster RandomX hashing):

```bash
sudo sysctl -w vm.nr_hugepages=1280
```

Launch `ombred` with your **primary** Ombre address (`2...`) and `N = min(physical_cores, floor(L3_cache_MiB / 2))`:

```bash
OMBRE_RANDOMX_FULL_MEM=1 ./build/release/bin/ombred \
  --start-mining <YOUR_PRIMARY_OMBRE_ADDRESS> \
  --mining-threads 4
```

Inside the interactive daemon console, use `status`, `mining_status`, `show_hr`, `stop_mining`, and `exit` (shut down cleanly rather than killing LMDB with `kill -9`). A sample configuration file ships in `utils/conf/ombred.conf` and a systemd unit in `utils/systemd/ombred.service`.

---

## Environment Variables & Ports

| Variable | Description |
| :--- | :--- |
| `OMBRE_RANDOMX_FULL_MEM=1` | Allocates the 2,080 MiB RandomX fast dataset for verification/sync (use only on 4 GB+ RAM systems). |
| `OMBRE_LOGS="*:INFO"` | Configures logging categories and verbosity (replaces `MONERO_LOGS`). |
| `OMBRE_USE_SOFTWARE_AES=1` | Forces software AES on CPUs or VMs without hardware AES-NI. |
| `DNS_PUBLIC=tcp://9.9.9.9` | Routes DNSSEC lookups over TCP if a local router strips DNSSEC responses. |

Default mainnet ports in `src/cryptonote_config.h` are `19743` (P2P), `19744` (unrestricted RPC), and `19745` (ZMQ RPC). Keep unrestricted RPC (`19744`) bound to `127.0.0.1`. If exposing a public wallet node, bind a separate restricted RPC port (for example, `--rpc-restricted-bind-ip 0.0.0.0 --rpc-restricted-bind-port 19749 --confirm-external-bind`).

---

## Testing & Verification Suite

Ombre includes both upstream Monero tests and an isolated Ombre regression suite (`tests/ombre/run-tests.py`, requiring **Python 3.15+**). Functional RPC tests require at least **4.5 GB** available RAM, and both the functional tests and the 3.11 check require the Python 3.15 packages `requests`, `psutil`, `monotonic`, `pyzmq`, and `deepdiff`:

```bash
cmake -S . -B build/tests -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTS=ON
cmake --build build/tests -j4 --target \
  unit_tests test_notifier core_tests make_test_signature cpu_power_test \
  hash-tests hash-target-tests cncrypto-tests cnv4-jit-tests \
  difficulty-tests block_weight monero-wallet-crypto-bench

python3.15 tests/ombre/run-tests.py unit
python3.15 tests/ombre/run-tests.py ctest
python3.15 tests/ombre/run-tests.py checks
```

Phase 3 test gate at `a4f26f6fe` (excluding network-dependent DNS tests): **1,270 unit tests**, **18 CTest suites**, **175 core tests**, **19 functional RPC tests**, and **21 custom Ombre regression scripts (297 checks)** passed.

---

## Ecosystem & Companion Tools

Companion projects for Ombre "Phoenix" `v2.0.0`. Like Ombre itself they are in development, each in a repository of its own on SourceForge:
* **[xmrig](https://sourceforge.net/p/ombre/xmrig/)** — XMRig for Ombre only, with an explicit light mode for low-RAM machines
* **[p2pool](https://sourceforge.net/p/ombre/p2pool/)** — P2Pool `v4.18.1` for Ombre: decentralized pool mining
* **[explorer](https://sourceforge.net/p/ombre/explorer/)** — Privacy-preserving block explorer
* **[web-wallet](https://sourceforge.net/p/ombre/web-wallet/)**, **[desktop-wallet](https://sourceforge.net/p/ombre/desktop-wallet/)**, and **[android-wallet](https://sourceforge.net/p/ombre/android-wallet/)** — Non-custodial wallets for the browser, for Linux, Windows, and macOS, and for Android
* **[exchange](https://sourceforge.net/p/ombre/exchange/)** — Peer-to-peer atomic swaps
* **Website** — [ombre.cash](https://ombre.cash)

---

## Security & License

* **Security:** Never expose unrestricted `ombred` or `ombre-wallet-rpc` ports to the public internet. Verify release archive SHA-256 checksums before running prebuilt binaries.
* **License:** Released under the **3-Clause BSD License** (see [LICENSE](LICENSE)).
