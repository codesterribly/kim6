#!/usr/bin/env python3
"""Render and validate KIMng's complete static menu inventory."""
import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

sys.path.insert(0, str(ROOT / "src/bin"))

from kim_desktop_exec import DIRECT_MODULES, exec_argument

DISPATCH_BEGIN = "# BEGIN GENERATED ACTION DISPATCH"
DISPATCH_END = "# END GENERATED ACTION DISPATCH"

# Built-in dispatcher routes handled directly by kim_all's fixed shell wrapper.
BUILTIN_DISPATCH_ROUTES = frozenset({
    "about",
    "actions",
    "capabilities",
    "config",
    "doctor",
    "help",
    "inspect",
    "license",
    "manual",
    "plan",
    "settings",
    "trace",
    "version",
})

# Argument-passing conventions for Python entry points declared in
# kim_cli._ACTION_SPECS. Every non-builtin route ID and entry point comes
# exclusively from _ACTION_SPECS.
_PASS_CMD_MODULES = frozenset({
    "kim_composition.py",
    "kim_date_dialog.py",
    "kim_image_ops_dialog.py",
    "kim_metadata_workflow.py",
})
_PY_NO_BYTECODE_ACTIONS = frozenset({
    "icons",
    "metadata-compare",
    "metadata-edit",
    "metadata-view",
})
_ACTION_FIXED_ARGS = {
    "checkextensions": "--extensions",
    "inspectintegrity": "--integrity",
    "metadata-compare": "compare",
    "metadata-edit": "editor",
    "metadata-view": "browser",
}


def _load_action_specs():
    """Return authoritative {id: entry_point} mapping from kim_cli._ACTION_SPECS."""
    import kim_cli

    specs = {}
    for spec in kim_cli._ACTION_SPECS:
        action_id, entry_point = spec[0], spec[4]
        if action_id in specs:
            raise ValueError(f"Duplicate action spec ID: {action_id}")
        specs[action_id] = entry_point
    return specs


def render_dispatch_cases():
    """Render pure-Bash case arms from kim_cli._ACTION_SPECS (zero runtime overhead)."""
    specs = _load_action_specs()
    grouped = {}
    standalone = []

    for action_id in sorted(specs):
        if action_id in BUILTIN_DISPATCH_ROUTES:
            continue
        entry_point = specs[action_id]
        if not entry_point.endswith(".py"):
            raise ValueError(
                f"Non-Python action {action_id!r} ({entry_point!r}) must be in BUILTIN_DISPATCH_ROUTES"
            )
        if action_id == "icons":
            standalone.append((
                action_id,
                f'    icons)\n'
                f'      if [ "${{1:-}}" = -- ]; then shift; fi\n'
                f'      exec python3 -B "$DISPATCHER_DIR/{entry_point}" -- "$@"\n'
                f'      ;;',
            ))
            continue
        py_flags = "-B " if action_id in _PY_NO_BYTECODE_ACTIONS else ""
        if action_id in _ACTION_FIXED_ARGS:
            arg = _ACTION_FIXED_ARGS[action_id]
            grouped.setdefault(
                (entry_point, py_flags, arg), []
            ).append(action_id)
        elif entry_point in _PASS_CMD_MODULES:
            grouped.setdefault(
                (entry_point, py_flags, '"$cmd"'), []
            ).append(action_id)
        elif action_id.startswith("location-") and entry_point == "kim_location_dialog.py":
            grouped.setdefault(
                (entry_point, py_flags, '"${cmd#location-}"'), []
            ).append(action_id)
        else:
            grouped.setdefault(
                (entry_point, py_flags, ""), []
            ).append(action_id)

    lines = [
        f"    {DISPATCH_BEGIN}",
        "    # Generated from kim_cli._ACTION_SPECS by tools/render_desktop_menus.py.",
        "    # Do not edit manually; run --sync-dispatch after changing _ACTION_SPECS.",
    ]
    for (entry_point, py_flags, arg), action_ids in sorted(
        grouped.items(), key=lambda item: item[1][0]
    ):
        label = "|".join(action_ids) + ")"
        arg_part = f" {arg}" if arg else ""
        lines.append(
            f'    {label:<18} exec python3 {py_flags}"$DISPATCHER_DIR/{entry_point}"{arg_part} "$@"'
            f" ;;"
        )
    for _, block in standalone:
        lines.append(block)
    lines.append(f"    {DISPATCH_END}")
    return "\n".join(lines)


def _replace_dispatch_block(text, generated):
    if DISPATCH_BEGIN not in text or DISPATCH_END not in text:
        raise ValueError("Missing generated dispatch markers in src/bin/kim_all")
    pattern = re.compile(
        r"^[ \t]*" + re.escape(DISPATCH_BEGIN) + r".*?^[ \t]*" + re.escape(DISPATCH_END) + r"$",
        re.M | re.S,
    )
    updated, count = pattern.subn(lambda _: generated, text)
    if count != 1:
        raise ValueError(f"Expected exactly 1 dispatch marker block, found {count}")
    return updated


def validate_dispatch_block(dispatcher_path=None):
    """Validate that kim_all's generated dispatch block matches kim_cli._ACTION_SPECS."""
    path = Path(dispatcher_path) if dispatcher_path else (ROOT / "src/bin/kim_all")
    text = path.read_text(encoding="utf-8")
    generated = render_dispatch_cases()
    if _replace_dispatch_block(text, generated) != text:
        raise ValueError(
            f"{path}: generated action dispatch block is out of date with kim_cli._ACTION_SPECS; "
            "run tools/render_desktop_menus.py --sync-dispatch"
        )
    return _load_action_specs()



REQUIRED_FIELDS = {
    "Type",
    "Name",
    "Icon",
    "X-KDE-ServiceTypes",
    "X-KDE-Protocol",
    "X-KDE-Submenu",
    "X-KIMng-Managed",
    "MimeType",
    "Actions",
}


def load_desktop_translations(po_dir=None):
    """Load non-fuzzy, non-empty translations keyed by locale for desktop keys.

    Reads compiled catalogs via msgfmt if available or returns an empty mapping.
    Never alters Exec commands, action identifiers, MIME types, or nesting.
    """
    import gettext
    import os
    import shutil
    import subprocess
    import tempfile

    base = Path(po_dir) if po_dir is not None else (ROOT / "po")
    linguas = base / "LINGUAS"
    msgfmt = shutil.which("msgfmt")
    if not linguas.is_file() or not msgfmt:
        return {}

    translations = {}
    locales = [line.strip() for line in linguas.read_text(encoding="utf-8").splitlines() if line.strip() and not line.strip().startswith("#")]
    with tempfile.TemporaryDirectory(prefix="kimng-desktop-mo-") as tmp:
        for locale in locales:
            po_path = base / f"{locale}.po"
            if not po_path.is_file():
                continue
            mo_path = Path(tmp) / f"{locale}.mo"
            proc = subprocess.run(
                [msgfmt, "--output-file=" + str(mo_path), str(po_path)],
                capture_output=True,
            )
            if proc.returncode or not mo_path.is_file():
                continue
            with mo_path.open("rb") as stream:
                catalog = gettext.GNUTranslations(stream)
            # Only expose genuine non-empty translations.
            entries = {
                k: v for k, v in catalog._catalog.items()
                if isinstance(k, str) and k and isinstance(v, str) and v
            }
            if entries:
                translations[locale] = entries
    return translations


def render(source, runtime, action_specs=None, translations=None):
    groups = {}
    section = None

    for raw in source.read_text(
        encoding="utf-8"
    ).splitlines():
        if not raw.strip():
            continue

        if raw.startswith("[") and raw.endswith("]"):
            section = raw[1:-1]

            if section in groups:
                raise ValueError(
                    f"Duplicate section: {section}"
                )

            groups[section] = {}
            continue

        if section is None or "=" not in raw:
            raise ValueError(
                f"Invalid template line: {raw}"
            )

        key, value = raw.split("=", 1)

        if key.startswith("_"):
            key = key[1:]

        if key in groups[section]:
            raise ValueError(
                f"Duplicate field: {key}"
            )

        groups[section][key] = value

    entry = groups["Desktop Entry"]

    missing = REQUIRED_FIELDS - entry.keys()

    if missing:
        raise ValueError(
            f"Missing fields: {sorted(missing)}"
        )

    if entry["Type"] != "Service":
        raise ValueError("Invalid service type")

    if entry["X-KIMng-Managed"] != "true":
        raise ValueError("Missing ownership declaration")

    if entry["X-KDE-Protocol"] != "file":
        raise ValueError("Unexpected protocol")

    if entry["X-KDE-ServiceTypes"] != (
        "KonqPopupMenu/Plugin"
    ):
        raise ValueError("Invalid service classification")

    order = entry["Actions"].split(";")

    if order[-1] != "":
        raise ValueError(
            "Actions must end with a semicolon"
        )

    order.pop()

    if not order or order[0] == "_SEPARATOR_":
        raise ValueError("Invalid initial separator")

    if order[-1] == "_SEPARATOR_":
        raise ValueError("Invalid final separator")

    if any(
        a == b == "_SEPARATOR_"
        for a, b in zip(order, order[1:])
    ):
        raise ValueError("Adjacent separators")

    actions = [
        name for name in order
        if name != "_SEPARATOR_"
    ]

    if len(actions) != len(set(actions)):
        raise ValueError("Duplicate action identifier")

    numbers = []

    for name in actions:
        match = re.fullmatch(
            r"(\d{3})[A-Za-z][A-Za-z0-9]*",
            name,
        )

        if not match:
            raise ValueError(
                f"Invalid action identifier: {name}"
            )

        numbers.append(int(match.group(1)))

    if numbers != sorted(set(numbers)):
        raise ValueError("Incorrect numeric action order")

    expected = [
        "Desktop Action " + name
        for name in actions
    ]

    actual = [
        name for name in groups
        if name != "Desktop Entry"
        and name != "Desktop Action _SEPARATOR_"
    ]

    if actual != expected:
        raise ValueError(
            "Action declarations and physical sections differ"
        )

    separator = "Desktop Action _SEPARATOR_"

    if (separator in groups) != (
        "_SEPARATOR_" in order
    ):
        raise ValueError("Invalid separator declaration")

    if separator in groups and groups[separator] != {
        "Name": "Separator"
    }:
        raise ValueError("Invalid separator section")

    for name in actual:
        fields = groups[name]

        if not {"Name", "Icon", "Exec"} <= fields.keys():
            raise ValueError(
                f"Incomplete action: {name}"
            )

        command = fields["Exec"]

        if command.startswith("kim_all "):
            route = command.removeprefix("kim_all ").split()[0]
            if action_specs is not None and route not in action_specs:
                raise ValueError(
                    f"Unknown kim_all action route: {route}"
                )
            command = (
                exec_argument(
                    str(runtime / "bin/kim_all")
                )
                + " "
                + command.removeprefix("kim_all ")
            )

        elif command.startswith("python3 "):
            match = re.fullmatch(
                r"python3 ([A-Za-z0-9_]+\.py) (.+)",
                command,
            )

            if not match:
                raise ValueError(
                    f"Invalid Python action: {command}"
                )

            module, arguments = match.groups()

            if module not in DIRECT_MODULES:
                raise ValueError(
                    f"Unapproved Python module: {module}"
                )

            command = (
                "python3 "
                + exec_argument(
                    str(runtime / "bin" / module)
                )
                + " "
                + arguments
            )

        else:
            raise ValueError(
                f"Unapproved executable: {command}"
            )

        if not command.endswith(" -- %F"):
            raise ValueError(
                f"Invalid selection contract: {command}"
            )

        fields["Exec"] = command

    if source.name == "kim_locationgps.desktop.in":
        commands = [
            groups[name]["Exec"]
            for name in actual
        ]

        if sum(
            " apply -- %F" in cmd
            for cmd in commands
        ) != 1:
            raise ValueError(
                "Expected exactly one Apply GPS action"
            )

        if any(
            " location-copy " in cmd
            for cmd in commands
        ):
            raise ValueError(
                "Unexpected retired GPS Copy action"
            )

    lines = []

    for name, fields in groups.items():
        if lines:
            lines.append("")

        lines.append("[" + name + "]")

        for key, value in fields.items():
            lines.append(key + "=" + value)
            if translations and key in ("Name", "X-KDE-Submenu"):
                for locale in sorted(translations):
                    localized = translations[locale].get(value)
                    if localized and localized != value:
                        lines.append(f"{key}[{locale}]={localized}")

    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(
        description=__doc__
    )

    parser.add_argument("--runtime")
    parser.add_argument("--output")
    parser.add_argument("--check-dispatch", action="store_true")
    parser.add_argument("--sync-dispatch", action="store_true")
    parser.add_argument("names", nargs="*")

    args = parser.parse_args()

    if args.sync_dispatch:
        dispatcher = ROOT / "src/bin/kim_all"
        original = dispatcher.read_text(encoding="utf-8")
        updated = _replace_dispatch_block(original, render_dispatch_cases())
        if updated != original:
            dispatcher.write_text(updated, encoding="utf-8", newline="\n")
        print(f"Synchronized action dispatch in {dispatcher}")
        if not args.check_dispatch and not args.names:
            return

    if args.check_dispatch:
        try:
            action_specs = validate_dispatch_block()
        except (OSError, UnicodeError, ValueError) as exc:
            parser.error(str(exc))
        print(f"Validated action dispatch for {len(action_specs)} actions")
        if not args.names:
            return

    if not args.runtime or not args.output:
        parser.error("--runtime and --output are required when rendering menus")

    try:
        action_specs = validate_dispatch_block()
    except (OSError, UnicodeError, ValueError) as exc:
        parser.error(str(exc))

    runtime = Path(args.runtime)
    output = Path(args.output)

    if len(args.names) != 12:
        parser.error("Expected twelve static menus")

    if args.names != sorted(set(args.names)):
        parser.error(
            "Inventory must be sorted and unique"
        )

    rendered = {}
    desktop_translations = load_desktop_translations()

    for name in args.names:
        if not re.fullmatch(
            r"kim_[a-z0-9_]+\.desktop", name
        ):
            parser.error(
                f"Invalid inventory filename: {name}"
            )

        source = ROOT / "src" / (name + ".in")

        if source.is_symlink() or not source.is_file():
            parser.error(
                f"Unsafe or missing template: {source}"
            )

        try:
            rendered[name] = render(
                source, runtime, action_specs=action_specs,
                translations=desktop_translations,
            )
        except (
            OSError, UnicodeError, KeyError, ValueError
        ) as exc:
            parser.error(f"{name}: {exc}")

    # Nothing is staged until the complete inventory
    # has rendered and validated successfully.

    for name, content in rendered.items():
        path = output / name

        with path.open(
            "x", encoding="utf-8", newline="\n"
        ) as stream:
            stream.write(content)

    print(
        f"Rendered and validated {len(rendered)} static menus"
    )


if __name__ == "__main__":
    main()
