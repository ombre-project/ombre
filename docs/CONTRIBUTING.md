# Contributing to Ombre

Thank you for your interest in contributing to **Ombre ("Phoenix" `v2.0.0`)**.
Ombre is a clean, minimalist rebuild of the Ombre (`OMB`) cryptocurrency based
on **Monero `v0.18.5.4`**, prioritizing transparent engineering, consensus
correctness, and full test reproducibility.

## Repository & Workflow

* **Primary repository:** `https://git.code.sf.net/p/ombre/code`
* **License:** All contributions are submitted under the **3-Clause BSD License**
  (see `LICENSE`).
* **Keep changes focused:** Submit one logical change per commit or patch
  series. Separate refactoring, formatting, and consensus/functional edits into
  distinct commits.
* **No binary blobs:** Never commit compiled binaries, LMDB files, wallet keys,
  or `contrib/depends` build artifacts to Git.

## Coding Standards

Ombre follows the existing C++14/C++17 conventions inherited from Monero
`v0.18.5.4` and **Python 3.15+** for Ombre tooling:

* **C++:** Match the surrounding file's indentation, brace style, and naming.
  Avoid introducing heavy third-party dependencies or hidden build abstractions.
* **Python (`utils/ombre/`, `tests/ombre/`):** Target **Python 3.15+**. Keep
  `utils/ombre/` utilities strictly standard-library only; `tests/ombre/`
  functional tests and the 3.11 check may use `requests`, `psutil`, `monotonic`,
  `pyzmq`, and `deepdiff`.
* **Network & Brand Isolation:** Never introduce upstream Monero seed nodes,
  Monero checkpoints, Monero DNS Pulse/auto-update endpoints, `MONERO_*`
  environment variables, or hardware-wallet dependencies.
* **Atomic Units:** Ombre uses **9 decimal places** (`1 OMB = 10^9` atomic
  units) and a hard cap of `1,000,000,000 OMB` (`10^18` atomic units) with zero
  tail emission. Verify all monetary math uses 64-bit integer arithmetic without
  overflow.

## Consensus & Legacy Safety Rules

Any change touching `src/cryptonote_basic/`, `src/cryptonote_core/`,
`src/blockchain_db/`, `src/crypto/`, or `utils/ombre/` must preserve:

1. **Emission & Supply Cap:** `R(n) = floor((10^18 - A(n-1)) / 50,000,000)`,
   zero tail emission, 0% dev fee, 60-second block target.
2. **Proof of Work:** RandomX v1 with Ombre's `"OmbreRX1"` Argon2 salt.
3. **Hard Fork Baseline:** HF v16 active from Block 1; 10-minute (`600 s`)
   future-timestamp limit.
4. **Non-Destructive Legacy Rejection:** `ombred` and `ombre-wallet-cli` must
   never overwrite or corrupt legacy Ombre `1.x` LMDB or `.keys` files.

## Building & Testing Before Submitting

Verify your changes compile cleanly and pass both upstream and Ombre regression
suites using **Python 3.15+** (see `docs/COMPILING_DEBUGGING_TESTING.md`):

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

* Add targeted regression checks under `tests/ombre/` for any Ombre-specific
  bug fix or protocol rule.
* Functional RPC tests and the 3.11 check require at least **4.5 GB** available
  RAM and the Python 3.15 packages `requests`, `psutil`, `monotonic`, `pyzmq`,
  and `deepdiff`.

## Commit Messages

Write clear, imperative commit subjects (72 characters max) with a body
explaining **why** the change is needed and how it was verified:

```text
wallet: reject legacy 1.x keys files without modifying on-disk data

Checks the legacy header signature before opening the wallet container so
Ombre 1.x users cannot accidentally corrupt old .keys files when pointing
v2.0.0 at an existing wallet path.

Verified with python3.15 tests/ombre/run-tests.py checks.
```

## Documentation & Translations

* Update `README.md` and `docs/` whenever CLI flags, ports, build dependencies,
  or consensus constants change.
* For wallet CLI string translations, see `docs/README.i18n.md`.

## Security Vulnerability Reporting

Do **not** open public tickets or public mailing-list posts for unpatched
consensus, cryptographic, P2P denial-of-service, or wallet fund-loss
vulnerabilities. Report security issues privately to the Ombre maintainers at
`yoosofan@gmx.com`, including reproduction steps and affected commit
hashes.
