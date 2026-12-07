# Internationalization (i18n) for Ombre CLI

`ombred`, `ombre-wallet-cli`, and related Ombre CLI utilities use Qt `.ts`
translation files compiled into a C header at build time (no Qt runtime
libraries are linked into the final binaries).

## Prerequisites

Install Qt translation utilities (`lupdate` and `lrelease`) on Debian/Ubuntu:

```bash
sudo apt install -y qttools5-dev-tools
```

## Updating Source Translation Strings

To extract new or modified `tr(...)` / `QT_TRANSLATE_NOOP(...)` strings from
the C++ source tree into the `.ts` files under `translations/`:

```bash
# Confirm the .ts naming in translations/ before running
ls translations/
lupdate src/ -ts translations/*.ts
```

## Editing Translations

* Open any `translations/<lang>.ts` file in **Qt Linguist** or a UTF-8 text
  editor and fill in `<translation>` entries.
* Preserve format placeholders (`%1`, `%2`, `%s`, `%u`) and keep Ombre
  terminology (`Ombre`, `OMB`, `ombred`, `ombre-wallet-cli`) intact.

## Compiling Translations into Ombre Binaries

When `lrelease` is detected by CMake, the build automatically compiles
`translations/*.ts` into `.qm` files and embeds them via
`translations/generate_translations_header.c`.

To build and test a specific locale at runtime:

```bash
LANG=fa_IR.UTF-8 ./build/release/bin/ombre-wallet-cli --help
```

*(Note: Static `musl` release builds built via `contrib/depends` compile with
or without `lrelease` depending on host tools installed. Keep `translations/`
changes separate from consensus commits.)*



