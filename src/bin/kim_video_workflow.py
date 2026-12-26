"""Shared create-only video derivative workflow.

Operation modules supply inspection, planning and rendering.
This module owns the common admission, scheduling, reviewed
publication and batch completion lifecycle.
"""

from kim_settings_file import execution_trace_origin
_kimng_gui_trace_started = execution_trace_origin()


import os
from pathlib import Path
import sys

from kim_destination import (
    PostPublicationDurabilityError,
    logical_absolute,
    publish_reviewed_derivative,
    verify_entry,
)
from kim_process import (
    ProcessCancelled,
    checkpoint,
    identity,
    inspection_context,
    private_stage_workspace,
)


def parse_video_launcher_arguments(
    parser, arguments, *, dependencies=("ffmpeg", "ffprobe")
):
    """Parse common sources, qualify dependencies and initialize video Qt app."""
    parser.add_argument("sources", nargs="+")
    args = parser.parse_args(arguments)

    from kim_diagnostics import has_display, require_action_dependencies

    if dependencies:
        require_action_dependencies(dependencies)

    graphical = has_display()
    if not graphical:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    if _kimng_gui_trace_started is not None:
        from kim_trace_qt import install_gui_trace
        install_gui_trace(app, _kimng_gui_trace_started)
    return args, graphical, app


def selected_sources(paths):
    """Bind independent regular sources without discarding aliases."""
    sources = []
    seen = set()

    for raw in paths:
        checkpoint()
        source = logical_absolute(raw)
        stamp = identity(source)
        key = tuple(stamp[:2])

        if key in seen:
            raise ValueError("Repeated source identity: " + source)

        seen.add(key)
        sources.append({
            "source": source,
            "identity": stamp,
            "atime_ns": os.lstat(source).st_atime_ns,
        })

    if not sources:
        raise ValueError("Select at least one video.")

    return sources


def check_source(record):
    source = record["source"]

    if identity(source) != record["identity"]:
        raise ValueError("Video changed since inspection: " + source)

    if os.lstat(source).st_atime_ns != record["atime_ns"]:
        raise ValueError("Video access time changed: " + source)


def inspect_sources(
    sources, probe, observations=None, progress=None,
):
    """Inspect sources with bounded admission and identity-bound reuse."""
    from kim_process import (
        ordered_inspections,
        inspection_worker_count,
    )

    observations = observations or {}

    def inspect(record):
        checkpoint()
        entry = dict(record)

        try:
            check_source(entry)
            cached = observations.get(entry["source"])

            if (
                cached is not None
                and cached["identity"] == entry["identity"]
            ):
                info = cached
            else:
                info = probe(entry["source"])

            check_source(entry)

            if info["identity"] != entry["identity"]:
                raise ValueError(
                    "Video changed during inspection."
                )

            entry["info"] = info

        except ProcessCancelled:
            raise

        except Exception as exc:
            checkpoint()
            entry["error"] = str(exc)

        return entry

    results = []

    with ordered_inspections(
        inspect,
        sources,
        workers=inspection_worker_count(len(sources)),
    ) as inspected:
        for entry in inspected:
            results.append(entry)

            if progress is not None:
                progress(
                    len(results),
                    entry["source"],
                )

    return results


def inspect_video_batch(
    sources, probe, observations, graphical,
):
    """Run potentially expensive inspection away from the GUI thread."""
    if not graphical:
        return inspect_sources(sources, probe, observations)

    from PySide6.QtCore import QThread, Signal
    from kim_job import (
        create_job_progress_dialog,
        run_progress_worker,
    )

    class InspectionWorker(QThread):
        progressed = Signal(int, str)

        def run(self):
            self.result = None
            self.error = None

            try:
                with inspection_context(
                    cancelled=self.isInterruptionRequested
                ):
                    self.result = inspect_sources(
                        sources,
                        probe,
                        observations,
                        self.progressed.emit,
                    )
            except Exception as exc:
                self.error = exc

    worker = InspectionWorker()

    dialog = create_job_progress_dialog(
        "Inspecting selected videos",
        "Cancel",
        0,
        max(1, len(sources)),
    )

    def update(index, source):
        dialog.setLabelText(
            f"Video {index} of {len(sources)}: "
            + Path(source).name
        )
        dialog.setStatusText("Inspecting video streams")
        dialog.setValue(index)

    worker.progressed.connect(update)

    run_progress_worker(dialog, worker)

    if worker.isInterruptionRequested():
        raise ProcessCancelled("Video inspection cancelled")

    if worker.error is not None:
        raise worker.error

    if worker.result is None:
        raise ValueError("Video inspection returned no result.")

    return worker.result


def execute_reviewed_entry(
    entry, config, cancelled, progress, render,
):
    """Render privately and publish the exact reviewed derivative."""
    target = Path(entry["target"])
    published = False
    warnings = []

    def revalidate():
        check_source(entry)
        verify_entry(entry)
        checkpoint()

    with inspection_context(cancelled=cancelled):
        revalidate()

        try:
            with private_stage_workspace(
                target.parent.resolve(strict=True),
                report_cleanup=True,
            ) as workspace:
                output = Path(workspace) / (
                    "output." + entry["format"]
                )

                render(
                    entry, config, output,
                    cancelled, progress,
                )

                checkpoint()
                revalidate()
                progress("Publishing approved output")

                try:
                    publish_reviewed_derivative(
                        entry,
                        output,
                        revalidate=revalidate,
                    )
                except PostPublicationDurabilityError as exc:
                    warnings.append(str(exc))

                published = True

        except Exception as exc:
            if not published:
                raise

            warnings.append(
                "Output saved, but staging cleanup failed: "
                + str(exc)
            )

    return warnings


def run_batch(
    entries, config, graphical, *, action, render,
):
    """Use shared progress, process cancellation and completion reporting."""
    from kim_job import (
        build_batch_result,
        published_batch_outputs,
        present_batch_completion,
    )

    ready = [
        entry for entry in entries
        if entry["status"] == "change"
    ]


    def execute(cancelled, notify):
        results = []

        for index, entry in enumerate(ready):
            if cancelled():
                break

            result = {
                "source": entry["source"],
                "target": entry["target"],
                "ok": False,
            }

            try:
                warnings = execute_reviewed_entry(
                    entry, config, cancelled,
                    lambda message: notify(
                        index, entry["source"], message, None
                    ),
                    render,
                )

                result["ok"] = True

                if warnings:
                    result["warning"] = "\n".join(warnings)

            except ProcessCancelled as exc:
                result.update(
                    cancelled=True, error=str(exc)
                )

            except Exception as exc:
                if cancelled():
                    result["cancelled"] = True

                result["error"] = str(exc)

            results.append(result)

            notify(
                index + 1, entry["source"],
                "Saved" if result["ok"] else result["error"],
                dict(result),
            )

            if result.get("cancelled"):
                break

        return results, cancelled()

    active = None

    if graphical:
        from PySide6.QtCore import QThread, Signal
        from kim_job import (
            create_job_progress_dialog,
            run_progress_worker,
        )

        class VideoWorker(QThread):
            progressed = Signal(int, str, str, object)

            def run(self):
                self.outcome = execute(
                    self.isInterruptionRequested,
                    self.progressed.emit,
                )

        worker = VideoWorker()

        dialog = create_job_progress_dialog(
            action,
            "Cancel", 0, max(1, len(ready))
        )

        import re

        total = len(ready)

        dialog.setWindowTitle("KIMng - " + action)

        dialog.configureItemProgress(
            total,
            determinate=False,
        )

        accounting = {
            "completed": 0,
            "succeeded": 0,
            "failed": 0,
            "cancelled": 0,
        }

        skipped_count = sum(
            entry["status"] == "skip"
            for entry in entries
        )

        current_index = None
        encoding_context = ""

        def update(index, source, message, result):
            nonlocal current_index, encoding_context

            if dialog.cancelling:
                return

            if result is not None:
                accounting["completed"] += 1

                if result.get("ok"):
                    accounting["succeeded"] += 1
                elif result.get("cancelled"):
                    accounting["cancelled"] += 1
                else:
                    accounting["failed"] += 1

                dialog.setVideoBatchAccounting(
                    accounting["completed"],
                    accounting["succeeded"],
                    accounting["failed"],
                    accounting["cancelled"],
                    skipped_count,
                )

                dialog.setCurrentItemProgress(
                    100 if result.get("ok") else 0
                )

                dialog.setStatusText(message)

                return

            if index != current_index:
                current_index = index
                encoding_context = ""

                dialog.setCurrentItemProgress(None)

            dialog.setLabelText(
                f"Video {index + 1} of {total}: "
                + Path(source).name
            )

            dialog.label.setToolTip(source)

            match = re.fullmatch(
                r"Encoding: ([0-9]{1,3})%",
                message,
            )

            if match:
                percent = int(match.group(1))

                dialog.setCurrentItemProgress(percent)

                stage = (
                    encoding_context
                    or "Encoding video derivative"
                )

                dialog.setStatusText(
                    stage + f" ({percent}%)"
                )
            else:
                # FFmpeg percentages refer to encoding
                # only. Validation and publication have
                # no reliable duration-based percentage.
                if message.startswith((
                    "Encoding",
                    "Copying",
                    "Generating palette",
                )):
                    encoding_context = message

                dialog.setCurrentItemProgress(None)
                dialog.setStatusText(message)

        worker.progressed.connect(update)

        run_progress_worker(dialog, worker)

        results, stopped = worker.outcome
        active = dialog.completion_active

    else:
        results, stopped = execute(
            lambda: False,
            lambda index, source, message, result: print(
                f"{index}/{len(ready)} {Path(source).name}: "
                + message,
                file=sys.stderr,
            ),
        )

    skipped = [
        entry for entry in entries
        if entry["status"] == "skip"
    ]

    report = build_batch_result(
        action,
        [
            entry for entry in entries
            if entry["status"] != "skip"
        ],
        [entry["source"] for entry in ready],
        results,
        stopped=stopped,
    )

    report["skipped"] += len(skipped)

    report["groups"]["skipped"].extend(
        entry["source"] + "\n"
        + entry.get("detail", "No change required.")
        for entry in skipped
    )

    outputs = published_batch_outputs(entries, results)

    present_batch_completion(
        report,
        outputs=outputs,
        graphical=graphical,
        active=active,
    )

    if stopped:
        return 130

    return 1 if (
        report["failed"]
        or report["cancelled"]
        or report["unprocessed"]
        or report["excluded"]
    ) else 0

def video_main(invoke, title, *, always_stderr=False):
    """Report invocation failures consistently without masking cancellation."""
    os.environ.pop("KIM_PSD_CACHE", None)

    try:
        return invoke()
    except ProcessCancelled:
        return 130
    except Exception as exc:
        from kim_diagnostics import has_display, show_action_error

        graphical = has_display()

        if always_stderr:
            print("KIMng:", exc, file=sys.stderr)
            if graphical:
                show_action_error(title, str(exc))
        elif graphical:
            show_action_error(title, str(exc))
        else:
            print(str(exc), file=sys.stderr)

        return 1
