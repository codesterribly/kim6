#!/usr/bin/env python3
"""Launch the requested metadata application in one interpreter."""

import importlib
import os
import sys
import traceback

from kim_diagnostics import (
    report_startup_failure,
    require_action_dependencies,
)


APPLICATIONS = {
    "journey": (
        "Image journey map",
        "kim_journey_dialog",
        ("--",),
    ),
    "statistics": (
        "Image statistics",
        "kim_statistics_dialog",
        ("--",),
    ),
    "browser": (
        "View metadata",
        "kim_metadata_browser",
        (),
    ),
    "compare": (
        "Compare metadata",
        "kim_metadata_browser",
        ("--compare", "--"),
    ),
    "editor": (
        "Edit metadata",
        "kim_metadata_editor",
        ("--",),
    ),
}


def main(argv=None):
    from kim_selection import expand_selection_arguments

    arguments = list(
        sys.argv[1:] if argv is None else argv
    )

    os.environ.pop("KIM_PSD_CACHE", None)

    try:
        arguments = expand_selection_arguments(arguments)
    except (OSError, ValueError) as exc:
        report_startup_failure("KIMng", str(exc))
        return 1

    if not arguments or arguments[0] not in APPLICATIONS:
        report_startup_failure(
            "KIMng",
            "Specify browser, compare, editor, statistics or journey.",
        )
        return 1

    mode = arguments[0]
    paths = arguments[1:]

    if paths[:1] == ["--"]:
        paths = paths[1:]

    label, module_name, prefix = APPLICATIONS[mode]
    title = "KIMng - " + label

    if not paths:
        report_startup_failure(
            title,
            "Select exactly two images to compare their metadata."
            if mode == "compare"
            else "Select at least one image.",
        )
        return 1

    try:
        require_action_dependencies(("exiftool",))

        application = importlib.import_module(module_name)

        status = application.main(
            [*prefix, *paths]
        )

        return 0 if status is None else int(status)

    except KeyboardInterrupt:
        return 130

    except ImportError as exc:
        module = getattr(exc, "name", "") or ""

        if module == "PySide6" or module.startswith("PySide6."):
            message = (
                "Python 3 with PySide6 is required. "
                "Install PySide6 for the python3 on PATH, "
                "then try again."
            )

        elif module.startswith("kim_"):
            message = (
                "An installed metadata component is missing "
                "or could not be imported. Reinstall KIMng."
            )

        else:
            message = (
                "A required application component could not "
                "be imported. Check the installation."
            )

        traceback.print_exc()

        report_startup_failure(
            title,
            f"{message}\n\n{exc}",
        )

        return 1

    except Exception as exc:
        traceback.print_exc()

        report_startup_failure(
            title,
            f"Could not open the metadata application.\n\n{exc}",
        )

        return 1


if __name__ == "__main__":
    raise SystemExit(main())
