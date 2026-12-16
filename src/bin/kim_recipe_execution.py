"""Shared Qt lifecycle for approved Recipe-engine execution."""

import copy
from contextlib import ExitStack

from PySide6.QtCore import QThread, Signal

from kim_recipe_core import RecipeError, execute


class RecipeWorker(QThread):
    """Execute approved outputs using explicit operation policies."""

    item_started = Signal(str, int)
    item_finished = Signal(dict, int)
    stage_changed = Signal(str)

    def __init__(
        self, recipe, files, chosen=None, parent=None,
        omit_overlay_metadata=False,
        auto_metadata_fallback=False,
        approved_plan=None,
        *,
        standalone_crop=False,
    ):
        super().__init__(parent)
        self.recipe = copy.deepcopy(recipe)
        self.files = list(files)
        self.chosen = chosen
        self.approved_plan = approved_plan
        self.omit_overlay_metadata = bool(omit_overlay_metadata)
        self.auto_metadata_fallback = bool(auto_metadata_fallback)
        self.standalone_crop = bool(standalone_crop)
        self.results = []
        self.error = "" if self.standalone_crop else None
        self.cancelled = False

    def run(self):
        indexed_results = {}

        try:
            from kim_process import inspection_context

            if self.approved_plan is None:
                raise RecipeError(
                    "Missing approved publication plan; review again"
                )

            def completed(result, index, total):
                indexed_results[index] = result
                self.results.append(result)
                self.item_finished.emit(result, index)

            with ExitStack() as contexts:
                if self.standalone_crop:
                    from kim_recipe_image import (
                        standalone_crop_metadata_fallback,
                    )

                    contexts.enter_context(
                        inspection_context(
                            progress=self.stage_changed.emit,
                            cancelled=self.isInterruptionRequested,
                        )
                    )
                    contexts.enter_context(
                        standalone_crop_metadata_fallback()
                    )
                else:
                    from kim_image_ops import logo_inspections
                    from kim_recipe_image import (
                        standalone_overlay_metadata_policy,
                        automatic_watermark_metadata_fallback,
                    )

                    contexts.enter_context(
                        standalone_overlay_metadata_policy(
                            self.omit_overlay_metadata
                        )
                    )
                    contexts.enter_context(
                        automatic_watermark_metadata_fallback(
                            self.auto_metadata_fallback
                        )
                    )
                    contexts.enter_context(logo_inspections())
                    contexts.enter_context(
                        inspection_context(
                            progress=self.stage_changed.emit,
                            cancelled=self.isInterruptionRequested,
                        )
                    )

                execute(
                    self.recipe,
                    self.files,
                    self.chosen,
                    progress=completed,
                    approved_plan=self.approved_plan,
                    started=self.item_started.emit,
                    stop_on_error=self.standalone_crop,
                )

            self.cancelled = (
                self.isInterruptionRequested()
                or any(
                    result.get("cancelled")
                    for result in self.results
                )
            )

        except Exception as exc:
            self.cancelled = self.isInterruptionRequested()
            if not self.cancelled:
                self.error = str(exc)

        finally:
            # Completion signals retain their reviewed selection
            # index. Final reports retain reviewed selection order,
            # including partial results after cancellation or error.
            self.results = [
                result
                for _, result in sorted(indexed_results.items())
            ]
