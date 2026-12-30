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
* [ ] Mainnet's seed nodes in `src/p2p/net_node.inl` (`get_ip_seed_nodes`), and
      its first signer list in `src/checkpoints/signed_checkpoints.cpp`
      (`get_lists`). Testnet's are there, and `docs/TESTNET.md` describes them.
* [ ] The contract of a new signer list, on stagenet as on mainnet, comes from
      `ombre-checkpoint-signer create-contract` of commit 3.27 or later. That
      makes version 2, `src/checkpoint_signer/contract.teal`, and `status` says
      `program version 2`. For a list with bonds it takes `--bond` and all five
      signers as in the list: the contract holds who is exempt, and nobody can
      change that later. Testnet's contract `782320480` stays as it is.
* [ ] A signer list with bonds (`docs/SIGNED_CHECKPOINTS.md`): at least three
      signers are exempt. For each of the others, `ombre-wallet-cli` with a
      synchronized node says of his proof that it is good, holds the bond in
      total, and has nothing spent: `check_reserve_proof ADDRESS FILE
      ombre-signer-bond:1:NETWORK:LIST:KEY`. `ombred` starts with the list, which
      checks the rest. From the list's first height on, `get_checkpoint` says
      `counts` for all `signers`.
* [ ] Before the first list with bonds is out, Ombre Exchange goes by `counts`,
      too, and wants two of the three signatures from `exempt` signers. The number
      of signatures alone is not enough.

## 2. Full Test Suite Gate (All Suites Passing)

* [ ] Build all test binaries from a clean directory with `-DBUILD_TESTS=ON`.
* [ ] Run and record clean passes across all suites using **Python 3.15+**
      (install `requests`, `psutil`, `monotonic`, `pyzmq`, and `deepdiff` for
      functional RPC tests and the 3.11 check):
  * `python3.15 tests/ombre/run-tests.py unit` (unit tests)
  * `python3.15 tests/ombre/run-tests.py ctest` (CTest suites)
  * `python3.15 tests/ombre/run-tests.py checks` (custom Ombre regression checks)
  * `python3.15 tests/ombre/run-tests.py core` (`core_tests`)
  * `python3.15 tests/ombre/run-tests.py functional` (upstream's RPC tests, on a
    host with 4.5 GB+ of free RAM)
* [ ] Verify `utils/ombre/legacy.py` and `utils/ombre/block1.py` deterministic
      outputs match expected test vectors on Python 3.15+.
* [ ] Perform multi-node local network smoke test (mining, sync, transaction
      relay, wallet send/receive, clean shutdown) across at least two machines.

## 3. Trial Build

`.github/workflows/release.yml` builds the release binaries on GitHub's
machines. Started by hand it does the same as for a tag, but publishes nothing.

* [ ] GitHub has the release commit, and it is the one on SourceForge. Both
      commands print the same hash:

```bash
git ls-remote https://git.code.sf.net/p/ombre/code main
git ls-remote https://github.com/ombre-project/ombre.git main
```

* [ ] On GitHub: **Actions** -> **Release Binaries** -> **Run workflow**, with
      the target `all` and the version, such as `v2.0.0-p2`.
* [ ] All jobs are green. `windows-x86_64 programs on Windows` starts the
      Windows programs on a real Windows, in a folder with letters like `é` in
      its name (`tests/ombre/windows-check.py`).
* [ ] If the log of `macos-arm64` warns that a program links dynamically to
      Homebrew, name those libraries in the release notes: it does not start
      without them.

## 4. Git Tagging

* [ ] Confirm `git status` is clean on the release commit.
* [ ] Choose the name: `v2.0.0` for a release, `v2.0.0-p2` or `v2.0.0-rc1` for a
      pre-release. The programs take theirs from the tag
      (`cmake/GitVersion.cmake`): `v2.0.0-release`, `v2.0.0-p2`, `v2.0.0-rc1`.
* [ ] Create a GPG-signed annotated tag, and push it:

```bash
git tag -s v2.0.0-p2 -m "Ombre Phoenix v2.0.0-p2"
git push origin main v2.0.0-p2
```

## 5. Release Binaries

The tag starts the workflow again. It makes a draft release on GitHub with these
archives, their checksums in `SHA256SUMS`, and an attestation of where they were
built:

```text
ombre-linux-x86_64-v2.0.0-p2.tar.xz      static, with musl
ombre-linux-arm64-v2.0.0-p2.tar.xz       static, with musl
ombre-windows-x86_64-v2.0.0-p2.zip       static, with MinGW-w64
ombre-macos-arm64-v2.0.0-p2.tar.xz
```

* [ ] Download the files of the draft, and run `sha256sum -c SHA256SUMS`.
* [ ] `./ombred --version` from the Linux archive says the name of the tag. Only
      the Linux archives hold `ombre-checkpoint-signer`, too.
* [ ] Publish the draft.

## 6. GPG Signature and SourceForge FRS Upload

* [ ] Put the same files into a folder with the name of the version, without the
      `v`, and sign the checksums there:

```bash
cd 2.0.0-p2
gpg --armor --detach-sign SHA256SUMS
gpg --verify SHA256SUMS.asc SHA256SUMS
```

* [ ] Add concise release notes as `README.rst` (under 64 KB).
* [ ] Upload the folder with `rsync` over SSH to `/home/frs/project/ombre/`
      (never overwrite an already-published filename).
* [ ] In SourceForge File Manager (`i` icon):
  * Set **Default download for** -> **Linux** (the `linux-x86_64` archive),
    **Windows**, and **Mac**.
  * Check **Exclude stats** on `SHA256SUMS`, `SHA256SUMS.asc`, and `README.rst`.

## 7. Post-Release Verification

* [ ] Download each published archive from SourceForge's public mirror URL into
      a clean temporary directory and verify `sha256sum -c SHA256SUMS` and
      `gpg --verify SHA256SUMS.asc SHA256SUMS`.
* [ ] Test `/files/latest/download` OS routing with `curl -sI -A ...`.
* [ ] Publish release notes and checksums on `ombre.cash`.
* [ ] Update what downloads these archives by version and checksum, such as
      `tests/ombre_release.py` of the desktop wallet.
