# KIMng translations (`po/`)

This directory holds the gettext template (`kimng.pot`), locale list (`LINGUAS`), and initial translation catalogs (`*.po`).

## Current status

All eight initial catalogs listed in `LINGUAS` (`es`, `fr`, `de`, `pt_BR`, `zh_CN`, `ja`, `it`, `ko`) are **untranslated templates** (`0 translated, 222 untranslated`). They do **not** yet provide localized UI text; KIMng falls back to English at runtime until human-reviewed translations are added.

## Maintenance workflow

1. Extract active strings from Bash, Python (`tr`, `trn`, `trc`, `trnc`, `N_`), and `.desktop.in` sources:
   ```bash
   python3 -B tools/extract_messages.py
   python3 -B tools/extract_messages.py --check
   ```
2. Update an existing catalog against `po/kimng.pot`:
   ```bash
   msgmerge --update po/<locale>.po po/kimng.pot
   ```
3. Validate a catalog before committing:
   ```bash
   msgfmt --check --statistics --output-file=/dev/null po/<locale>.po
   ```

## Installation and runtime lookup

- `install.sh` compiles every catalog listed in `po/LINGUAS` with `msgfmt --check` into `<runtime>/locale/<locale>/LC_MESSAGES/kimng.mo`. If `msgfmt` is unavailable during installation, compilation is skipped with a warning and English fallback remains active.
- `src/bin/kim_translation.py` checks `TEXTDOMAINDIR` first, then `<runtime>/locale`, and respects `LANGUAGE`, `LC_ALL`, `LC_MESSAGES`, and `LANG` overrides with `C`/`POSIX` English fallback.

## Remaining dependencies

- `uninstall.sh` removes owned runtime files and empty directories; compiled `locale/<locale>/LC_MESSAGES/kimng.mo` files are not yet listed in `tools/install_inventory.sh` (they are compiled at install time rather than committed to Git). Removing them automatically during uninstall requires updating `uninstall.sh` or recording generated locale paths in `.kimng-manifest`.
- Desktop menu `.desktop.in` localization still requires `intltool-merge` / translated strings when human translations are supplied.
