"""Background scan worker for Check Image Health.

Extracted from kim_extensions_dialog.run_selection() with explicit
dependencies so worker cancellation, caching, and source-protection
behavior can be inspected and tested independently.
"""

from __future__ import annotations

import os
from queue import Full, Queue
import sqlite3
from threading import Event
from time import monotonic

from PySide6.QtCore import QThread, Signal

from kim_annotations import identity
from kim_health_inspection import FORMATS
from kim_health_policy import PROFILE_KEY, profile_health_rows
from kim_health_sidecars import SidecarInventory
from kim_process import (
    ProcessCancelled,
    checkpoint,
    inspection_context,
    inspection_worker_count,
    open_inspection_fd,
    ordered_inspections,
    source_token,
)

IMAGE_SUFFIXES = {ext for _, extensions in FORMATS.values() for ext in extensions}


class HealthScanWorker(QThread):
    """Inspect selected image sources off the GUI thread into a bounded queue."""

    discovered = Signal(int)

    def __init__(
        self,
        parent,
        mode,
        observations=None,
        *,
        inputs,
        required_checks,
        additional_checks,
        selected_sources_fn,
        inspect_integrity_fn,
        inspect_decoding_fn,
        inspect_sidecars_fn,
    ):
        super().__init__(parent)
        self.mode = mode
        required = frozenset(required_checks[mode])
        self.required = required - {PROFILE_KEY}
        self._inputs = inputs
        self._additional_checks = additional_checks
        self._selected_sources = selected_sources_fn
        self._inspect_integrity = inspect_integrity_fn
        self._inspect_decoding = inspect_decoding_fn
        self._inspect_sidecars = inspect_sidecars_fn
        self.profile_check = None
        self.profile_name = ""

        if mode == "custom" and PROFILE_KEY in required:
            from kim_metadata_profiles import CompiledProfile

            self.profile_check = CompiledProfile(parent.health_profile)
            self.profile_name = parent.health_profile_name

        self.observations = observations or {}
        self.sidecar_inventory = SidecarInventory(IMAGE_SUFFIXES)
        self.results = Queue(maxsize=256)
        self.total = None
        self.error = ""
        self.complete = False
        self.health_cache = None
        self.cache_validator = ""
        self.cache_enabled = False
        self.fresh = False
        self.fresh_paths = frozenset()
        self._cancelled = Event()

    def is_cancelled(self):
        return self._cancelled.is_set() or self.isInterruptionRequested()

    def cancel(self):
        self._cancelled.set()
        self.requestInterruption()

    def inspect(self, candidate):
        path, folder = candidate
        checkpoint()

        processing_started = monotonic()
        costs = {}

        from kim_health_cache import cache_key

        fresh = self.fresh or path in self.fresh_paths
        observation = None if fresh else self.observations.get(path)

        persistent_key = None
        persistent_identity = None
        cache_hit = False
        compatible = False

        caching = (
            self.health_cache is not None
            and "integrity" in self.required
        )

        # A saved observation never substitutes for protected
        # source admission. The descriptor establishes both
        # identity and current protected-read eligibility.
        if observation is not None or caching:
            try:
                fd = open_inspection_fd(path)

                try:
                    info = os.fstat(fd)
                    current = source_token(info)
                    stamp = ":".join(map(str, identity(info)))

                    if source_token(os.lstat(path)) != current:
                        raise OSError(
                            "Source changed during inspection admission"
                        )
                finally:
                    os.close(fd)

                if caching:
                    persistent_identity = current
                    persistent_key = cache_key(
                        path,
                        current,
                        self.cache_validator,
                        self.required,
                    )

                    if observation is None and not fresh:
                        cached = self.health_cache.get(persistent_key)

                        if (
                            cached is not None
                            and cached.get("stamp") == stamp
                            and cached.get("structural_observed")
                        ):
                            observation = cached
                            observation.update(path=path, additional_checks={})
                            cache_hit = True

                if observation is not None:
                    if observation.get("stamp") != stamp:
                        observation = None
                        cache_hit = False
                    else:
                        compatible = bool(
                            observation.get("structural_observed")
                        )

            except (OSError, ValueError):
                observation = None
                persistent_key = None
                cache_hit = False

        if compatible:
            row = observation if cache_hit else observation.copy()
        else:
            row = self._inspect_integrity(
                path,
                extensions_only="integrity" not in self.required,
                observation=observation,
                validate_metadata="metadata" in self.required,
            )

        costs["preliminary"] = monotonic() - processing_started

        required = self.required

        if (
            "decoding" in required
            and row.get("decode_status", "unchecked") == "unchecked"
        ):
            started = monotonic()
            row = self._inspect_decoding(row)
            costs["decoding"] = monotonic() - started

        if (
            self.health_cache is not None
            and persistent_key is not None
            and not cache_hit
        ):
            from kim_health_cache import identity_for_cache

            try:
                current = identity_for_cache(path)
                if current == persistent_identity:
                    self.health_cache.put(persistent_key, row)
            except (OSError, ValueError):
                pass

        row["persistent_cache_hit"] = (
            cache_hit
            or (
                compatible
                and bool(row.get("persistent_cache_hit"))
            )
        )

        results = dict(row.get("additional_checks", {}))

        for key, inspector in self._additional_checks.items():
            if key in required and key not in results:
                checkpoint()
                started = monotonic()
                results[key] = inspector(row)
                costs[key] = monotonic() - started

        if "sidecars" in required:
            checkpoint()
            started = monotonic()
            results["sidecars"] = self._inspect_sidecars(
                row["path"],
                self.sidecar_inventory,
                embedded=row.get("embedded_scalar_xmp"),
            )
            costs["sidecars"] = monotonic() - started

        row.pop("_metadata_response", None)
        results.pop(PROFILE_KEY, None)
        row["additional_checks"] = results
        row["processing_costs"] = costs
        row["processing_seconds"] = monotonic() - processing_started

        # Preserve independent extension observations. A structural
        # diagnostic must not be mistaken for a format-read failure.
        row.setdefault("extension_detail", "")

        if (
            folder
            and not row.get("stamp")
            and row.get("extension") not in IMAGE_SUFFIXES
        ):
            return None

        return row

    def run(self):
        try:
            with inspection_context(
                cancelled=self.is_cancelled
            ):
                checkpoint()
                if self.cache_enabled:
                    from kim_health_cache import (
                        HealthCache,
                        validator_fingerprint,
                    )

                    try:
                        self.cache_validator = validator_fingerprint()
                        self.health_cache = HealthCache().open()
                    except (OSError, ValueError, sqlite3.Error):
                        self.health_cache = None

                candidates = []

                for candidate in self._selected_sources(self._inputs):
                    checkpoint()
                    candidates.append(candidate)

                self.total = len(candidates)
                self.discovered.emit(self.total)

                workers = inspection_worker_count(len(candidates), ceiling=16)

                with ordered_inspections(
                    self.inspect,
                    candidates,
                    workers=workers,
                    completion_order=True,
                ) as results:
                    if self.profile_check is not None:
                        results = profile_health_rows(
                            results,
                            self.profile_check,
                            self.profile_name,
                        )

                    for row in results:
                        checkpoint()

                        while True:
                            checkpoint()
                            try:
                                self.results.put(row, timeout=0.05)
                                break
                            except Full:
                                continue

                checkpoint()
                self.complete = True

        except ProcessCancelled:
            pass

        except Exception as exc:
            self.error = str(exc)

        finally:
            if self.health_cache is not None:
                self.health_cache.close()
                self.health_cache = None
