#!/usr/bin/env python3
"""Render and validate KIMng's complete static menu inventory."""
import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

sys.path.insert(0, str(ROOT / "src/bin"))

from kim_desktop_exec import exec_argument


DIRECT_MODULES = {
    "kim_recipe_core.py",
    "kim_compress.py",
    "kim_convert.py",
    "kim_resize.py",
    "kim_transform.py",
    "kim_metadata_workflow.py",
    "kim_rename.py",
    "kim_date_dialog.py",
}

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


def render(source, runtime):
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
            " location-apply -- %F" in cmd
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

        lines.extend(
            key + "=" + value
            for key, value in fields.items()
        )

    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(
        description=__doc__
    )

    parser.add_argument("--runtime", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("names", nargs="+")

    args = parser.parse_args()

    runtime = Path(args.runtime)
    output = Path(args.output)

    if len(args.names) != 12:
        parser.error("Expected twelve static menus")

    if args.names != sorted(set(args.names)):
        parser.error(
            "Inventory must be sorted and unique"
        )

    rendered = {}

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
                source, runtime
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
