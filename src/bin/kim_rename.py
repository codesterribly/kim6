#!/usr/bin/env python3
"""Own Rename selection, settings, approval and verified filename execution."""

from kim_settings_file import execution_trace_origin
_kimng_gui_trace_started = execution_trace_origin()

import argparse
import os
import sys
from pathlib import Path


def parse_arguments(argv):
    parser = argparse.ArgumentParser(prog="kim_all rename")
    parser.add_argument("mode", choices=(
        "interactive", "sequential", "exifdate", "lowercase", "uppercase",
        "spacestodash", "spacestounderscore", "underscorestospace", "dashestospace",
        "addprefix", "addsuffix", "overwrite",
    ))
    parser.add_argument("--parameters", nargs=4, metavar=("VALUE", "REPLACEMENT", "START", "WIDTH"))
    parser.add_argument("--output-dir")
    parser.add_argument("files", nargs="*")
    argv = list(argv)
    boundary = argv.index("--") if "--" in argv else len(argv)
    options = argv[:boundary]
    parameters = None
    if "--parameters" in options:
        index = options.index("--parameters")
        parameters = options[index + 1:index + 5]
        if len(parameters) != 4:
            parser.error("--parameters requires exactly four values.")
        del options[index:index + 5]
        if "--parameters" in options:
            parser.error("--parameters may be supplied once.")
    args = parser.parse_intermixed_args(options)
    if parameters is not None:
        args.parameters = parameters
    args.files.extend(argv[boundary + 1:])
    if not args.files:
        parser.error("Select one or more image files.")
    return args


def preset_config(args):
    from PySide6.QtWidgets import QInputDialog
    from kim_filename import DATE_FORMATS

    title = "Rename images"
    value, replacement, start, width = args.parameters or ("", "", "1", "3")

    def text(label, initial=""):
        answer, accepted = QInputDialog.getText(None, title, label, text=initial)
        return answer if accepted else None

    if args.parameters is None:
        if args.mode in ("addprefix", "addsuffix", "overwrite"):
            value = text({"addprefix": "Prefix to add", "addsuffix": "Suffix to add",
                          "overwrite": "Text to replace"}[args.mode])
            if value is None:
                return None
            if args.mode == "overwrite":
                replacement = text("Replacement text")
                if replacement is None:
                    return None
        elif args.mode == "sequential":
            for field, initial in (("Filename base", "image_"), ("Starting number", "1"),
                                   ("Minimum number width (1–18)", "3")):
                answer = text(field, initial)
                if answer is None:
                    return None
                if field == "Filename base":
                    value = answer
                elif field == "Starting number":
                    start = answer
                else:
                    width = answer
        elif args.mode == "exifdate":
            labels = ("YYYYMMDD_HHMMSS", "YYYY-MM-DD_HH-MM-SS",
                      "YYYY-DD-MM_HH-MM-SS", "IMG-YYYYMMDD_HHMMSS")
            label, accepted = QInputDialog.getItem(None, title, "Embedded date format", labels, editable=False)
            if not accepted:
                return None
            value = tuple(DATE_FORMATS)[labels.index(label)]

    directory = args.output_dir
    if directory:
        directory = str(Path(directory).resolve(strict=True))
        if not Path(directory).is_dir() or not os.access(directory, os.W_OK | os.X_OK):
            raise ValueError("Rename destination is unavailable.")
    if args.mode == "sequential":
        if (not start.isascii() or not start.isdecimal() or len(start.lstrip("0")) > 18
                or not width.isascii() or not width.isdecimal() or len(width.lstrip("0")) > 2
                or not 1 <= int(width.lstrip("0") or "0") <= 18):
            raise ValueError("Invalid sequence parameters.")
    else:
        start, width = "1", "3"
    start = start.lstrip("0") or "0"
    width = width.lstrip("0") or "0"
    if any(character in item for character in "\r\n" for item in (value, replacement)):
        raise ValueError("Rename settings cannot contain line breaks.")
    if args.mode == "overwrite" and not value:
        raise ValueError("Enter the text to replace.")
    if args.mode == "exifdate":
        value = value or "compact"
        if value not in DATE_FORMATS:
            raise ValueError("Choose a supported embedded date format.")
    return dict(method=args.mode, value=value, replacement=replacement,
                start=int(start), padding=int(width), directory=directory or "")


def run(args):
    from PySide6.QtWidgets import QDialog, QInputDialog, QMessageBox
    from kim_filename_execution import run_interactive_copies
    from kim_preview import absolute, identity, qt_classes, verify_plan
    from kim_recipe_image import literal_settings

    from kim_selection import selected_images
    args.files = selected_images(args.files)
    if not args.files:
        return 0
    sources = [absolute(path) for path in args.files]
    identities = {tuple(identity(path)[:2]) for path in sources}
    if len(identities) != len(sources):
        raise ValueError("The same source was selected more than once.")
    excluded = ()
    if args.mode == "interactive":
        from kim_action_dialog import ActionDialog

        if args.parameters is not None or args.output_dir is not None:
            raise ValueError("Choose interactive Rename settings in the dialog.")
        dialog = ActionDialog("rename", sources, policy="create")
        if dialog.exec() != QDialog.Accepted:
            return 130
        plan = dialog.rename_approved
    else:
        config = preset_config(args)
        if config is None:
            return 130
        policy = "create"
        if literal_settings({"KIM_POLICY": "prompt"})["KIM_POLICY"] != "create":
            choices = ("Create renamed copies", "Rename selected originals")
            choice, accepted = QInputDialog.getItem(
                None, "Rename images", "Save renamed images", choices, editable=False
            )
            if not accepted:
                return 130
            if choice == choices[1]:
                policy = "overwrite"

        if policy == "create" and args.output_dir is None:
            from kim_destination import initial_derivative_destination

            config["directory"] = initial_derivative_destination()

        dialog = qt_classes()[2](dict(
            operation="rename", policy=policy, files=sources, config=config, seeds=None
        ))
        if dialog.exec() != QDialog.Accepted:
            return 130
        plan = dialog.plan
        excluded = dialog.excluded_entries
        if policy == "overwrite" and QMessageBox.warning(
            dialog, "Confirm renaming originals",
            "Rename the selected originals? Their previous filenames will no longer exist.",
            QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel,
        ) != QMessageBox.Yes:
            return 130

    verify_plan(plan)
    result = run_interactive_copies(plan, original_rename_authorized=(dialog.policy if args.mode == "interactive" else policy) == "overwrite")
    if excluded:
        QMessageBox.information(
            dialog, "KIMng - Rename images",
            f"Excluded {len(excluded)} image(s) without a usable embedded date.",
        )
    return result or int(bool(excluded))


def main(argv=None):
    from PySide6.QtWidgets import QApplication, QMessageBox

    args = parse_arguments(sys.argv[1:] if argv is None else argv)
    app = QApplication.instance() or QApplication(sys.argv[:1])
    if _kimng_gui_trace_started is not None:
        from kim_trace_qt import install_gui_trace
        install_gui_trace(app, _kimng_gui_trace_started)
    try:
        return run(args)
    except (OSError, ValueError) as exc:
        QMessageBox.critical(None, "KIMng - Rename images", str(exc))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
