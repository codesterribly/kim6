# KIMng translations (`po/`)

This directory holds the gettext template (`kimng.pot`), locale list (`LINGUAS`), and initial translation catalogs (`*.po`).

## Current status

All eight initial catalogs listed in `LINGUAS` (`es`, `fr`, `de`, `pt_BR`, `zh_CN`, `ja`, `it`, `ko`) are merged against the current `kimng.pot` template (**1,978** active messages; `0 translated` per catalog; `es.po` preserves `1052 fuzzy` + `926 untranslated`, the other seven have `1978 untranslated`). They do **not** yet provide localized UI text; KIMng falls back to English at runtime until human-reviewed translations are added.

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

- `uninstall.sh` already removes recorded `locale/<locale>/LC_MESSAGES/kimng.mo` files matching `^locale/[A-Za-z0-9_@.-]+/LC_MESSAGES/kimng\.mo$` and prunes empty parent directories.
- `tools/render_desktop_menus.py` automatically emits localized `Name[<locale>]=` and `X-KDE-Submenu[<locale>]=` lines from non-fuzzy, non-empty `po/<locale>.po` translations without altering `Exec`, action identifiers, MIME declarations, or menu nesting. When catalogs have zero translated entries, rendered `.desktop` output is identical to the English templates.
