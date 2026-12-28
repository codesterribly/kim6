# KIMng development backlog

Last reconciled: December 27, 2026

## Authority and scope

This is the sole active development backlog. It contains only current and future actionable work, unresolved blockers, pending native acceptance, and deferred features awaiting explicit approval. Completed work, resolved test failures, and historical checkpoints live in Git history and `docs/KIMNG_ARCHITECTURE.md`.

The complete local working tree is authoritative. Preserve source identity and filesystem attributes, mandatory Review Changes, exact approved outputs, collision protection, approved preservation disclosures, cancellation, and create-only publication safety.

Native acceptance is performed in the designated local KDE Plasma 6 and Dolphin environment. Backlog inclusion does not authorize implementation, commits, or pushes.

---

## 1. Open blockers and pending native acceptance

### Camera compatibility and GPS privacy

- **DJI GPS Remove (C07/C09)**: **Blocked.** Fails closed on ExifTool MakerNotes offset warnings during `-GPS:all=` writes. Do not enable until metadata-only removal preserves MPF alignment and container validity without weakening verification.
- **DJI GPS Reduce native confirmation (C07/C09)**: Automated qualification passes against genuine camera fixtures (`XMP-drone-dji` precise coordinates removed, telemetry and MPF intact, originals untouched). Interactive Dolphin confirmation remains pending.
- **C07 remaining DJI Osmo Action 6 qualification**: Representative D-Log M footage, 10-bit color handling, and broader proprietary telemetry preservation.
- **C08 remaining Samsung descriptive SEF qualification**: Explicit signed Content Credentials policy qualification and exact GPS rational representation preservation.
- **C09 remaining dependent-thumbnail MPF qualification**: Rotate, Flip, Flop, custom-angle Rotate, and Crop preservation on qualified dependent-thumbnail containers.

### CLI tracing native qualification (CLI-01)

- **Instrumentation status**: All 7 workflow entry points (`kim_convert.py`, `kim_compress.py`, `kim_resize.py`, `kim_composition.py`, `kim_date_dialog.py`, `kim_location_dialog.py`, and `kim_video_dialog.py` for Video Contact Sheet) are wired with `execution_trace_origin()` and `install_gui_trace(...)`. Tracing schema 2 adds phase attribution (including `phase_scope` for Video Contact Sheet/Frames), caller attribution (skipping `kim_video_process`), direct-launch `/proc/self/stat` startup timing, concurrency-aware wall vs cumulative time, dialog lifetime vs idle/actionable waiting, and `>= 4` repeated subprocess bottleneck reporting.
- **Pending native re-check**: Re-run a 4-image Contact Sheet trace in Dolphin to confirm the `render_image_tile` consolidation reduces `magick` calls from `10` to `6`, and verify updated `report.txt` output across workflows. Do not optimize Convert, Compression, Resize, Dates/GPS, or Video Contact Sheet speculatively without new evidence.

### Derivative preservation and video (PRES01–03 / VIDEO-PRESERVATION)

- **PRES02**: Complete remaining compatible preservation classification, warning binding, and completion reporting where gaps are demonstrated (including Creation workflows).
- **PRES03**: Qualify remaining safe partial-preservation alternatives for specialized camera and geometry representations without rebuilding accepted paths.
- **VIDEO-PRESERVATION**: Representative DJI D-Log M footage, broader static/dynamic HDR mastering metadata qualification, and container-specific chroma-location differences.

---

## 2. Architecture, performance, and UI follow-ups

- **Icon/Recipe dependency boundary (ARCH-05C / ARCH-12)**: `src/bin/kim_icon_core.py` still imports `kim_recipe_image`. Remove the remaining foundational dependency without duplicating inspection logic.
- **Foundational planning boundaries (ARCH-07 / ARCH-05D)**: Continue separating remaining identity, path, destination, and validation helpers from GUI modules only where demonstrated benefits justify changes.
- **Transform dialog layout polish**: Visual grouping of the 8 action buttons inside `TransformBatchDialog` remains awkward. Current layout and menu entries are preserved until separately scheduled.
- **PY-BATCH-01**: Investigate concurrency expansion for specialized image representations only where measured benefit and independent safety are established.
- **PY-OBS-01 / PY-CACHE-01 / PY-WORKER-01**: Target only newly measured cross-stage observation or worker redundancies.
- **PY-SORT-01**: Natural filename sorting where missing.
- **KDE-001**: Large-selection Dolphin invocation latency profiling.

---

## 3. Unresolved test harness failures

Keep these separate from production changes unless a genuine production defect is proven. Do not weaken safety assertions or bypass mandatory review.

- `tests/test_gif_metadata_native.py`: Both `GIFDispatcherTests` time out after 10s (adding `use_headless_image_reviews()` alone did not resolve it; identify the blocking modal dialog in `stripmeta`).
- `tests/test_datesync.py`: 11 dispatcher timeouts under offscreen execution (missing headless Qt driver for `PhotoDateDialog`).
- `tests/test_rename.py`: 60 dispatcher timeouts under offscreen execution (missing headless Qt driver for `kim_rename.py`), plus 8 top-level `def test_*(self)` functions outside `RenameTests` that error under `pytest` collection.
- `tests/test_transform.py`: 5 top-level `def test_*(self)` functions outside `TransformTests` that error under `pytest` collection (they pass under `unittest`).
- `tests/test_inplace_authorization.py`: 5 historical assertions (render-count expectations and failed-publication assertion).
- Recipe/logo subprocess accounting and SVG rendering baseline failures remain tracked for isolated investigation.

---

## 4. Approved future functionality

- **CONVERT-ENCODERS**: Additional qualified encoder controls and output capabilities where installed backends support them.
- **CONVERT-XCF**: Full GIMP XCF input support.
- **F05**: Apple Live Photo processing.
- **F08**: Image Journey Map remaining geographic presentation and publishing qualification.
- **F09**: Metadata Profiles, Audit and Delivery Compliance — exact source-targeted assignments (e.g., `IFD0:Artist`), expanded qualified field coverage beyond the current six descriptive batch fields, and profile import/export.

---

## 5. Deferred features (require explicit approval)

| ID | Description | Status |
| :--- | :--- | :--- |
| CREATE-RAW | Qualified RAW image development in Creation | Deferred — requires explicit approval |
| CREATE-GALLERY-DOWNLOAD | Optional downloadable originals in HTML Gallery | Deferred — requires explicit approval |
| CREATE-03E | Extreme-scale PDF optimization | Deferred — lowest priority; requires explicit approval |
| F01 | Advanced metadata container qualification | Deferred — requires explicit approval |
| F02 | Extended batch metadata qualification | Deferred — requires explicit approval |
| F03 | RAW and XMP sidecar writing | Deferred — requires explicit approval |
| F04 | Safe overwrite originals | Deferred — requires explicit approval |
| CLI-07 | Operation explanation command (`explain`) | Deliberately removed; `kim_all --help` is authoritative |
