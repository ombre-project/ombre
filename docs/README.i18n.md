# Internationalization (i18n) for Ombre Wallet CLI

`ombre-wallet-cli` and related Ombre wallet utilities support Qt `.ts`
translation files compiled into a C header at build time (no Qt runtime
libraries are linked into the final binaries). `ombred` is not translated.

> **Current status:** `translations/` does not yet ship any `.ts` translation
> files. Contributors adding a new language should create
> `translations/ombre_<lang>.ts` (for example, `translations/ombre_fa.ts`).

## Prerequisites

Install Qt translation utilities (`lupdate` and `lrelease`) on Debian/Ubuntu:

```bash
sudo apt install -y qttools5-dev-tools
```

## Creating or Updating a Translation File

Extract `tr(...)` / `QT_TRANSLATE_NOOP(...)` strings from `src/` into a
language file named `translations/ombre_<lang>.ts`:

```bash
lupdate src/ -ts translations/ombre_<lang>.ts
```

## Editing Translations

* Open `translations/ombre_<lang>.ts` in **Qt Linguist** or a UTF-8 text
  editor and fill in `<translation>` entries.
* Preserve format placeholders (`%1`, `%2`, `%s`, `%u`) and keep Ombre
  terminology (`Ombre`, `OMB`, `ombre-wallet-cli`) intact.

## Compiling Translations into Ombre Wallet Binaries

When `lrelease` is detected by CMake and one or more `translations/ombre_*.ts`
files exist, the build compiles them into `.qm` files and embeds them via
`translations/generate_translations_header.c`.

After compiling a language file, test that locale at runtime:

```bash
LANG=<locale>.UTF-8 ./build/release/bin/ombre-wallet-cli --help
```

*(Note: Static `musl` release builds built via `contrib/depends` compile with
or without `lrelease` depending on host tools installed. Keep `translations/`
changes separate from consensus commits.)*
