from PySide6.QtCore import Signal
#!/usr/bin/env python3
"""Parameter-only standalone retrofits; Bash retains policy and publication."""
from kim_dialog_buttons import style_button, style_button_box
import sys
from pathlib import Path
from PySide6.QtCore import QTimer, QThread, Qt, QSize
from PySide6.QtWidgets import (QApplication,QDialog,QVBoxLayout,QFormLayout,QLabel,
    QDialogButtonBox,QComboBox,QSpinBox,QLineEdit,QCheckBox,QPushButton,QFileDialog,QPlainTextEdit,
    QTableWidget,QTableWidgetItem,QHeaderView,QAbstractItemView,QHBoxLayout,QWidget,
    QGridLayout,QSizePolicy,QToolButton,QStyle)
from kim_ui import RotationInput, with_help
from kim_review_ui import review_buttons, review_title
from PySide6.QtGui import QPixmap, QTransform
from kim_recipe_image import copyright_settings
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QScrollArea,
    QDoubleSpinBox, QFrame, QButtonGroup, QRadioButton
)


from kim_preview import (
    cached_frame_inspection as resize_frame_inspection,
    cached_image_geometry as resize_cached_geometry,
    planning_timing as resize_timing,
)


from kim_review_ui import (
    style_skipped_values as style_resize_skipped,
    update_review_table_values,
    prepare_review_in_background,
)



def configure_resize_dimension_table(table, settings=False):
    """Keep Resize dimension presentation consistent across stages."""
    header = table.horizontalHeader()

    font = header.font()
    font.setBold(False)
    header.setFont(font)
    header.setHighlightSections(False)

    for column in range(table.columnCount()):
        item = table.horizontalHeaderItem(column)

        if item is not None:
            item_font = item.font()
            item_font.setBold(False)
            item.setFont(item_font)
            item.setTextAlignment(Qt.AlignCenter)

    centered_columns = (1, 2) if settings else (2, 3, 4)

    for row in range(table.rowCount()):
        for column in centered_columns:
            item = table.item(row, column)

            if item is not None:
                item.setTextAlignment(Qt.AlignCenter)

    if settings:
        table.setSelectionMode(
            QAbstractItemView.NoSelection
        )
        table.clearSelection()
        table.setCurrentItem(None)


def resize_status_summary(ready, skipped=0, blocked=0):
    """Display actionable and nonzero exceptional counts."""
    parts = [f"{ready} Ready"]

    if skipped:
        parts.append(f"{skipped} Skipped")

    if blocked:
        parts.append(f"{blocked} Blocked")

    return "; ".join(parts) + "."


def preliminary_png_header(path, expected):
    """Read preliminary PNG dimensions without starting an external tool.

    This is Settings inventory information, not a reviewed
    conversion or preservation approval.
    """
    import os
    import struct
    import zlib

    from kim_process import (
        checkpoint,
        open_inspection_fd,
        source_token,
        check_source,
    )

    expected = tuple(expected)

    checkpoint()
    check_source(Path(path), expected)

    with os.fdopen(
        open_inspection_fd(path), "rb"
    ) as stream:

        fd = stream.fileno()

        if source_token(os.fstat(fd)) != expected:
            raise ValueError(
                "Source changed before header inspection"
            )

        header = os.pread(fd, 33, 0)

        if header[:8] != bytes.fromhex(
            "89504e470d0a1a0a"
        ):
            return None

        if (
            len(header) != 33
            or header[8:12] != bytes.fromhex("0000000d")
            or header[12:16] != b"IHDR"
        ):
            return None

        expected_crc = int.from_bytes(
            header[29:33], "big"
        )

        if zlib.crc32(header[12:29]) != expected_crc:
            return None

        width, height = struct.unpack(
            ">II", header[16:24]
        )

        if not (
            0 < width <= 2147483647
            and 0 < height <= 2147483647
        ):
            return None

        valid_depths = {
            0: (1, 2, 4, 8, 16),
            2: (8, 16),
            3: (1, 2, 4, 8),
            4: (8, 16),
            6: (8, 16),
        }

        depth, color, compression, filtering, interlace = (
            header[24:29]
        )

        if (
            depth not in valid_depths.get(color, ())
            or compression != 0
            or filtering != 0
            or interlace not in (0, 1)
        ):
            return None

        if source_token(os.fstat(fd)) != expected:
            raise ValueError(
                "Source changed during header inspection"
            )

    checkpoint()
    check_source(Path(path), expected)

    return width, height, "PNG", None


class SourceHeaders(QThread):
    """Inspect individual sources without losing a mixed selection."""

    compression_progress = Signal(int, int, str, object, str)
    header_progress = Signal(int, int, str, object, str)

    def __init__(self, files, parent):
        super().__init__(parent)
        self.files = list(files)
        self.headers = {}
        self.stamps = {}
        self.problems = {}
        self.error = None
        self.tolerant = getattr(parent, 'kind', None) == 'compress'
        self.compression_inspection = (
            getattr(parent, 'kind', None) == 'compress'
        )

    def run(self):
        if self.compression_inspection:
            self.inspect_compression_sources()
            return
        import json
        import stat

        from kim_process import run_process, inspection_context
        from kim_recipe_image import capture_date
        from kim_image_encoding import canonical_file_type

        def stamp(item):
            return (
                item.st_dev,
                item.st_ino,
                item.st_size,
                item.st_mtime_ns,
                item.st_ctime_ns,
            )

        try:
            with inspection_context(
                cancelled=self.isInterruptionRequested
            ):
                total = len(self.files)
                for index, filename in enumerate(self.files, 1):
                    if self.isInterruptionRequested():
                        break

                    path = str(filename)

                    try:
                        info = Path(path).lstat()

                        if (
                            not stat.S_ISREG(info.st_mode)
                            or info.st_nlink != 1
                        ):
                            raise ValueError(
                                'Source must be an independent regular image'
                            )

                        if getattr(self.parent(), 'kind', None) == 'convert':
                            preliminary = preliminary_png_header(
                                path, stamp(info)
                            )

                            if preliminary is not None:
                                self.headers[path] = preliminary
                                self.stamps[path] = stamp(info)
                                if not self.isInterruptionRequested():
                                    self.header_progress.emit(
                                        index, total, path, preliminary, ''
                                    )
                                continue
                        result = run_process([
                            'exiftool',
                            '-json',
                            '-G1',
                            '-ImageWidth',
                            '-ImageHeight',
                            '-FileType',
                            '-DateTimeOriginal',
                            '-OffsetTimeOriginal',
                            path,
                        ], text=True)

                        if result.returncode:
                            raise ValueError(
                                'ExifTool could not inspect this image'
                            )

                        records = json.loads(result.stdout)

                        if (
                            not records
                            or not isinstance(records[0], dict)
                        ):
                            raise ValueError(
                                'ExifTool returned no usable image record'
                            )

                        record = records[0]

                        if any(
                            key.endswith(':Error')
                            for key in record
                        ):
                            raise ValueError(
                                'ExifTool reported a source error'
                            )

                        plain = {
                            key.split(':')[-1]: value
                            for key, value in record.items()
                        }

                        fmt = canonical_file_type(
                            plain.get('FileType')
                        )

                        if not fmt:
                            raise ValueError(
                                'Image format could not be identified'
                            )

                        # Compression needs format eligibility, not
                        # capture-date parsing. Invalid capture dates
                        # must not exclude otherwise valid photographs.
                        capture = None

                        if not self.tolerant:
                            raw = (
                                record.get(
                                    'ExifIFD:DateTimeOriginal'
                                )
                                or record.get(
                                    'XMP-exif:DateTimeOriginal'
                                )
                            )

                            try:
                                capture = capture_date({
                                    'DateTimeOriginal': raw,
                                    'OffsetTimeOriginal':
                                        record.get(
                                            'ExifIFD:OffsetTimeOriginal'
                                        ),
                                })
                            except ValueError:
                                capture = None

                        after = Path(path).lstat()

                        if stamp(info) != stamp(after):
                            raise ValueError(
                                'Source changed during inspection'
                            )

                        if getattr(self.parent(), 'kind', None) == 'resize':
                            cache_dir = getattr(self.parent(), 'cache_dir', None)
                            if (
                                cache_dir is None
                                and len(sys.argv) >= 3
                                and sys.argv[1] in ('resize', 'percent')
                                and Path(sys.argv[2]).name == 'options'
                            ):
                                cache_dir = Path(sys.argv[2]).parent
                            if cache_dir is not None:
                                try:
                                    resize_frame_inspection(
                                        path,
                                        cache_dir,
                                    )
                                except Exception:
                                    # Final review retains its existing
                                    # fail-closed inspection handling.
                                    pass

                        self.stamps[path] = stamp(after)

                        self.headers[path] = (
                            plain.get('ImageWidth'),
                            plain.get('ImageHeight'),
                            fmt,
                            capture,
                        )

                    except Exception as exc:
                        if not self.tolerant:
                            raise

                        self.problems[path] = str(exc)

                    if not self.isInterruptionRequested():
                        self.header_progress.emit(
                            index,
                            total,
                            path,
                            self.headers.get(path),
                            self.problems.get(path, ''),
                        )

        except Exception as exc:
            self.error = str(exc)

    def inspect_compression_sources(self):
        """Inspect formats independently without modifying sources."""
        import json
        import os
        import stat

        from kim_compress_core import (
            check_compression_eligibility,
            collect_valid_sources,
        )
        from kim_process import (
            run_process, inspection_context,
            open_inspection_fd, ProcessCancelled,
            source_token, check_source,
        )
        from kim_image_encoding import canonical_file_type

        self.headers = {}
        self.stamps = {}
        self.problems = {}
        self.error = None

        try:
            with inspection_context(
                cancelled=self.isInterruptionRequested
            ):
                validated = set(
                    collect_valid_sources(self.files)
                )

                for index, filename in enumerate(self.files, 1):
                    if self.isInterruptionRequested():
                        break

                    path = str(filename)
                    before = None

                    try:
                        if path not in validated:
                            self.headers[path] = (
                                None, None, 'PDF', None
                            )
                            continue

                        before = Path(path).lstat()

                        if (
                            not stat.S_ISREG(before.st_mode)
                            or before.st_nlink != 1
                        ):
                            raise ValueError(
                                'Not an independent regular file'
                            )

                        # Content-based JPEG recognition avoids
                        # launching ExifTool for every ordinary JPEG.
                        # All eligibility and identity checks still run.
                        fd = open_inspection_fd(path)
                        try:
                            if source_token(os.fstat(fd)) != source_token(before):
                                raise ValueError(
                                    'Source changed before inspection'
                                )
                            jpeg_signature = (
                                os.pread(fd, 3, 0) == bytes((255, 216, 255))
                            )
                        finally:
                            os.close(fd)

                        if jpeg_signature:
                            before_stamp = source_token(before)

                            self.headers[path] = (
                                None, None, 'JPEG', None
                            )

                            coder, width, height = (
                                check_compression_eligibility(
                                    Path(path),
                                    before_stamp,
                                    timeout=30,
                                )
                            )

                            if coder != 'JPEG':
                                raise ValueError(
                                    'Conflicting JPEG format identification'
                                )

                            after = Path(path).lstat()

                            if before_stamp != source_token(after):
                                raise ValueError(
                                    'Source changed during inspection'
                                )

                            self.headers[path] = (
                                width, height, coder, None
                            )
                            self.stamps[path] = source_token(after)

                            continue

                        before_stamp = source_token(before)

                        with os.fdopen(
                            open_inspection_fd(path), 'rb'
                        ) as stream:
                            if source_token(
                                os.fstat(stream.fileno())
                            ) != before_stamp:
                                raise ValueError(
                                    'Source changed before format inspection'
                                )

                            result = run_process(
                                [
                                    'exiftool',
                                    '-json',
                                    '-G1',
                                    '-FileType',
                                    '-',
                                ],
                                stdin=stream,
                                text=True,
                                timeout=30,
                            )

                            if source_token(
                                os.fstat(stream.fileno())
                            ) != before_stamp:
                                raise ValueError(
                                    'Source changed during format inspection'
                                )

                        check_source(Path(path), before_stamp)

                        if result.returncode:
                            raise ValueError(
                                'ExifTool could not read the file type'
                            )

                        records = json.loads(
                            result.stdout
                        )

                        if (
                            not records
                            or not isinstance(records[0], dict)
                        ):
                            raise ValueError(
                                'Missing image-format information'
                            )

                        record = records[0]

                        if any(
                            key.endswith(':Error')
                            for key in record
                        ):
                            raise ValueError(
                                'ExifTool reported an invalid source'
                            )

                        raw_type = next(
                            (
                                value
                                for key, value in record.items()
                                if key.split(':')[-1] == 'FileType'
                            ),
                            None,
                        )

                        fmt = canonical_file_type(
                            raw_type
                        )

                        is_apng = str(raw_type or '').strip().upper() == 'APNG'
                        if not fmt and not is_apng:
                            raise ValueError(
                                'Unrecognized image format'
                            )

                        before_stamp = source_token(before)

                        # Identified format does not authorize compression.
                        self.headers[path] = (
                            None,
                            None,
                            'APNG' if is_apng else fmt,
                            None,
                        )

                        if is_apng or fmt in ('JPEG', 'PNG', 'WEBP', 'AVIF'):
                            coder, width, height = check_compression_eligibility(
                                Path(path),
                                before_stamp,
                                timeout=30,
                            )
                        else:
                            coder, width, height = fmt, None, None

                        after = Path(path).lstat()

                        if before_stamp != source_token(after):
                            raise ValueError(
                                'Source changed during inspection'
                            )

                        self.headers[path] = (
                            width,
                            height,
                            coder,
                            None,
                        )

                        self.stamps[path] = source_token(after)

                    except ProcessCancelled:
                        return

                    except Exception as exc:
                        # One failed source does not erase results
                        # already collected for other images.
                        self.problems[path] = str(exc)

                        # Retain format information only if the inspected
                        # source still has the same identity.
                        try:
                            if (
                                before is None
                                or source_token(Path(path).lstat()) != source_token(before)
                            ):
                                self.headers.pop(path, None)
                        except OSError:
                            self.headers.pop(path, None)
                    finally:
                        if not self.isInterruptionRequested():
                            self.compression_progress.emit(
                                index,
                                len(self.files),
                                path,
                                self.headers.get(path),
                                self.problems.get(path, ''),
                            )

        except Exception as exc:
            self.error = str(exc)


class GeometryPlan(QThread):
    def __init__(self,files,headers,geometry,parent):
        super().__init__(parent); self.files,self.headers,self.geometry=files,headers,geometry; self.lines=[]; self.rows=[]; self.error=None

    def run(self):
        import time
        from kim_process import inspection_context

        started = time.monotonic()

        try:
            workspace = getattr(self.parent(), 'cache_dir', None)

            if (
                workspace is None
                and len(sys.argv) >= 3
                and sys.argv[1] in ("resize", "percent")
                and Path(sys.argv[2]).name == "options"
            ):
                workspace = Path(sys.argv[2]).parent

            with inspection_context(
                cancelled=self.isInterruptionRequested
            ):
                cache = {}

                def calculate(w, h):
                    key = (int(w), int(h))

                    if key not in cache:
                        cache[key] = resize_cached_geometry(
                            key[0], key[1],
                            self.geometry, workspace,
                        )

                    return cache[key]

                for path in self.files:
                    if self.isInterruptionRequested():
                        return

                    w, h, *_ = self.headers[str(path)]

                    if not w or not h:
                        raise ValueError(
                            "Cannot inspect image dimensions: "
                            + Path(path).name
                        )

                    if w * h > 100000000:
                        raise ValueError(
                            "Source dimensions exceed the "
                            "100 megapixel safety limit."
                        )

                    width, height = calculate(w, h)

                    self.rows.append((
                        str(path),
                        int(w), int(h),
                        int(width), int(height),
                    ))

                    self.lines.append(
                        f"{Path(path).name}: "
                        f"{w} × {h} → {width} × {height}"
                    )

                    if workspace is not None:
                        # Warm every decoded frame, not merely
                        # the ExifTool representative dimensions.
                        try:
                            _, frames = resize_frame_inspection(
                                path, workspace
                            )
                        except Exception:
                            # Review retains its fail-closed
                            # handling of invalid sources.
                            continue

                        for frame in frames:
                            if self.isInterruptionRequested():
                                return

                            fw, fh, orientation = frame.split()
                            fw, fh = int(fw), int(fh)

                            calculate(fw, fh)

                            # Explicit percentage workflows may
                            # orient the image before resizing.
                            if (
                                self.geometry.endswith("%")
                                and orientation in (
                                    "LeftTop", "RightTop",
                                    "RightBottom", "LeftBottom",
                                )
                            ):
                                calculate(fh, fw)

        except Exception as exc:
            self.error = str(exc)

        finally:
            resize_timing("settings geometry worker", started)



class ConvertSettingsInspection(QThread):
    """Protected source-format inspection for Convert Settings."""

    inspected = Signal(int, int, str, object, str)

    def __init__(self, files, parent=None):
        super().__init__(parent)
        self.files = tuple(files)
        self.headers = {}
        self.stamps = {}
        self.problems = {}
        self.error = None

    def run(self):
        from kim_image_encoding import inspect_protected_image
        from kim_process import (
            checkpoint,
            check_source,
            inspection_context,
            ProcessCancelled,
            source_token,
        )

        total = len(self.files)

        with inspection_context(
            cancelled=self.isInterruptionRequested
        ):
            for completed, filename in enumerate(
                self.files, 1
            ):
                path = str(filename)
                record = None
                problem = ""

                try:
                    checkpoint()

                    token = source_token(
                        Path(path).lstat()
                    )

                    records = inspect_protected_image(
                        Path(path),
                        token,
                        timeout=30,
                    )

                    coder, width, height = records[0]

                    check_source(Path(path), token)

                    record = (
                        width, height, coder, None
                    )

                    self.headers[path] = record
                    self.stamps[path] = token

                except ProcessCancelled:
                    return

                except Exception as exc:
                    # Settings inspection is advisory.
                    # Review performs specialized source qualification.
                    problem = str(exc)
                    self.problems[path] = problem

                self.inspected.emit(
                    completed,
                    total,
                    path,
                    record,
                    problem,
                )


class ActionDialog(QDialog):
    def __init__(self, kind, files=(), parent=None, policy='create', preset='custom',
                 resume_options=None, cache_dir=None):
        super().__init__(parent); self.policy=policy; self.kind=kind; self.files=list(files); self.values=[]; self.fields={}
        self.compression_preset=preset
        self._compression_resume_options=resume_options
        self.cache_dir = Path(cache_dir) if cache_dir else None
        if kind == 'compress' and not self.files:
            raise ValueError(
                'Compress received no selected files from Dolphin'
            )
        self.worker=None; self.headers={}; self.header_stamps={}; self.compress_eligible=[]; self.header_error=None; self.closing=False; self.geometry_cache={}
        self.setWindowTitle('KIMng - '+{'rotate':'Rotate','resize':'Resize images','percent':'Resize by percentage',
            'convert':'Convert format','compress':'Compress custom','copyright':'Set creator and copyright','strip':'Remove metadata','rename':'Rename images'}[kind])
        self.layout=QVBoxLayout(self)
        if kind=='compress':
            self.setWindowTitle('KIMng - Compress '+preset.title())
            if preset!='custom':
                notice=QLabel({'recommended':'Starting with recommended settings. You can adjust them before applying.',
                              'maximum':'Starting with maximum compression settings. You can adjust them before applying.'}[preset])
                notice.setWordWrap(True)
                policy = notice.sizePolicy()
                policy.setVerticalPolicy(QSizePolicy.Maximum)
                notice.setSizePolicy(policy)
                self.layout.addWidget(notice)
                self.compression_preset_notice = notice
        self.form=QFormLayout(); self.layout.addLayout(self.form)
        if kind=='compress':
            self.form.setFormAlignment(Qt.AlignTop)
            self.layout.setAlignment(self.form, Qt.AlignTop)
            self.setMinimumWidth(560)
        else: self.resize(660,270 if kind=='rotate' else 460)
        self.message=QLabel(); self.message.setWordWrap(True); self.layout.addWidget(self.message)
        if kind=='compress':
            self.preview=QLabel(); self.preview.setWordWrap(True); self.preview.setTextFormat(Qt.PlainText)
            policy = self.preview.sizePolicy()
            policy.setVerticalPolicy(QSizePolicy.Maximum)
            self.preview.setSizePolicy(policy)
            self.preview.setTextInteractionFlags(Qt.TextSelectableByMouse|Qt.TextSelectableByKeyboard)
        else:
            self.preview=QPlainTextEdit(); self.preview.setReadOnly(True)
        self.layout.addWidget(self.preview)
        if kind == 'resize':
            from kim_review_ui import (
                configure_image_review_table,
                remember_dialog_size,
            )

            self.form.setFieldGrowthPolicy(
                QFormLayout.AllNonFixedFieldsGrow
            )
            self.form.setFormAlignment(Qt.AlignTop)
            self.form.setVerticalSpacing(8)
            self.form.setHorizontalSpacing(12)

            settings_heading = QLabel('Resize settings')
            font = settings_heading.font()
            font.setBold(True)
            settings_heading.setFont(font)
            self.layout.insertWidget(0, settings_heading)

            self.resize_rows = []
            self.message.setVisible(bool(self.message.text()))
            self.resize_heading = QLabel('Preview changes')
            font = self.resize_heading.font()
            font.setBold(True)
            self.resize_heading.setFont(font)
            self.layout.addWidget(self.resize_heading)
            self.resize_table = QTableWidget(0, 3, self)
            self.resize_table.setHorizontalHeaderLabels(
                ['Image', 'Original', 'Planned']
            )
            configure_image_review_table(
                self.resize_table,
                "ResizeSettingsColumnsV2",
                [440, 100, 160],
                compact_columns=(1, 2),
            )

            adaptive = self.resize_table._adaptive_columns
            original_minimums = adaptive.minimum_widths

            def resize_dimension_minimums():
                widths = original_minimums()

                from PySide6.QtGui import QFontMetrics

                normal = self.resize_table.font()
                italic = self.resize_table.font()
                italic.setItalic(True)

                metrics = QFontMetrics(normal)
                italic_metrics = QFontMetrics(italic)

                padding = max(
                    16,
                    self.resize_table.style().pixelMetric(
                        QStyle.PM_HeaderMargin,
                        None,
                        self.resize_table.horizontalHeader(),
                    ) * 2 + 8,
                )

                # Reserve space for ordinary five-digit image
                # dimensions, including italic skipped values.
                sample = "99999 × 99999"

                dimension_width = max(
                    metrics.horizontalAdvance(sample),
                    italic_metrics.horizontalAdvance(sample),
                ) + padding

                widths[1] = max(widths[1], dimension_width)
                widths[2] = max(widths[2], dimension_width)

                return widths

            adaptive.minimum_widths = resize_dimension_minimums

            self.resize_table.setRowCount(len(self.files))

            for index, filename in enumerate(self.files):
                item = QTableWidgetItem(Path(filename).name)
                item.setToolTip(str(filename))

                self.resize_table.setItem(index, 0, item)
                self.resize_table.setItem(
                    index, 1, QTableWidgetItem("Pending")
                )
                self.resize_table.setItem(
                    index, 2, QTableWidgetItem("Pending")
                )

            from kim_review_ui import fit_review_rows

            fit_review_rows(self.resize_table)

            configure_resize_dimension_table(
                self.resize_table,
                settings=True,
            )

            self.layout.addWidget(self.resize_table)

            self.resize_summary = QLabel()
            self.resize_summary.setWordWrap(True)
            self.layout.addWidget(self.resize_summary)
            from PySide6.QtWidgets import QProgressBar
            self.resize_progress = QProgressBar()
            self.resize_progress.setRange(0, max(1, len(self.files)))
            self.resize_progress.setValue(0)
            self.resize_progress.setTextVisible(False)
            self.resize_progress.setMaximumHeight(12)
            self.layout.addWidget(self.resize_progress)
            self.preview.hide()
            self.resize_table.show()

            file_count = len(self.files)
            self.resize_heading.setText(
                f"Preview changes: {file_count} image"
                + ("s" if file_count != 1 else "")
            )

            self.resize_summary.setText(
                f"Inspecting images: 0 of {file_count}"
            )

            self.resize_summary.setMinimumHeight(
                self.resize_summary.fontMetrics().lineSpacing() + 4
            )

            remember_dialog_size(
                self, 'ResizeSettingsV2', QSize(710, 420)
            )

            self._resize_initial_compact = False
        self.buttons=QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel)
        style_button_box(self.buttons)
        self.apply=self.buttons.button(QDialogButtonBox.Ok); self.apply.setText('Apply')
        self.buttons.accepted.connect(self.accept); self.buttons.rejected.connect(self.reject); self.layout.addWidget(self.buttons)
        if kind=='rotate':
            self.rotate_exif = preset == 'EXIF'
            starting_angle = (
                0 if self.rotate_exif else
                45 if preset == 'custom' else float(preset)
            )

            self.rotation = RotationInput(starting_angle)
            self.form.addRow('Rotation', self.rotation)

            self.condition = QComboBox()
            self.condition.addItem('All selected images', '')

            self.form.setRowVisible(
                self.rotation, not self.rotate_exif
            )

            self.rotate_selector = QComboBox()
            for filename in self.files:
                self.rotate_selector.addItem(
                    Path(filename).name, filename
                )
            self.form.addRow('Preview image', self.rotate_selector)

            panel = QWidget()
            image_row = QHBoxLayout(panel)
            image_row.setContentsMargins(0, 0, 0, 0)
            image_row.setSpacing(10)

            self.before_picture = QLabel('Loading source preview…')
            self.after_picture = QLabel('Loading rotated preview…')

            for label in (
                self.before_picture,
                self.after_picture
            ):
                label.setAlignment(Qt.AlignCenter)
                label.setMinimumSize(230, 190)
                label.setWordWrap(True)

            image_row.addWidget(self.before_picture)
            image_row.addWidget(self.after_picture)

            self.layout.insertWidget(self.layout.indexOf(self.message), panel, 0)
            # The images are the preview. Remove the empty text area.
            self.preview.hide()
            self.message.hide()

            self.before_picture.setMinimumSize(290, 250)
            self.after_picture.setMinimumSize(290, 250)

            self.resize(790, 490)

            self.message.setText(
                'Left: original image. Right: proposed rotation. '
                'Review the result before applying.'
            )

            self.rotate_selector.currentIndexChanged.connect(
                self.update_rotation_preview
            )
            self.rotation.degrees.valueChanged.connect(
                self.update_rotation_preview
            )
        elif kind == 'resize':
            self.setWindowTitle('KIMng - Resize')
            self.choice('method', 'Sizing', [
                ('Resize to fit', 'fit'),
                ('Exact dimensions', 'exact'),
                ('Percentage', 'percent'),
            ])
            self.choice('resize_filter', 'Resampling algorithm', [
                ('Automatic (ImageMagick default)', 'auto'),
                ('Lanczos', 'Lanczos'),
                ('Bicubic', 'Cubic'),
                ('Nearest-neighbor', 'Point'),
            ])
            try:
                from kim_settings_file import read_processing_preferences
                default_filter = read_processing_preferences()['resize_filter']
            except (OSError, ValueError):
                default_filter = 'auto'
            filter_idx = self.fields['resize_filter'].findData(default_filter)
            if filter_idx >= 0:
                self.fields['resize_filter'].setCurrentIndex(filter_idx)
            sizes = [
                300, 600, 800, 1024, 1280, 1400,
                1600, 1920, 2048, 2560, 3440, 3840
            ]
            presets = self.choice(
                'preset', 'Common sizes',
                [('Custom dimensions', '')]
                + [(f'{s} × {s}', str(s)) for s in sizes]
            )
            self.spin('width', 'Width (pixels)', 1, 100000, 1600)
            self.spin('height', 'Height (pixels)', 1, 100000, 1600)
            self.spin('percent', 'Percentage (%)', 1, 1000, 50)

            for key in ('width', 'height', 'percent'):
                field = self.fields[key]
                field.setMaximumWidth(
                    max(
                        field.sizeHint().width(),
                        field.fontMetrics().horizontalAdvance(
                            '000000000000'
                        ) + 32,
                    )
                )

            self.fields['upscale'] = QCheckBox('Allow enlargement')
            self.form.addRow(self.fields['upscale'])
            self.resize_help_label = QLabel()
            self.resize_help_label.setWordWrap(True)
            self.form.addRow(self.resize_help_label)

            presets.currentIndexChanged.connect(self.size_preset)
            self.fields['method'].currentIndexChanged.connect(
                self.update_resize_controls
            )
            self.apply.setText('Review Changes…')
            style_button_box(
                self.buttons, workflow_colors=True
            )
            self.update_resize_controls()
        elif kind=='convert':
            self.setWindowTitle('KIMng - Convert images')
            self.setMinimumWidth(560)
            self.form.setFieldGrowthPolicy(
                QFormLayout.AllNonFixedFieldsGrow
            )
            self.form.setFormAlignment(Qt.AlignTop)
            self.form.setVerticalSpacing(8)
            self.form.setHorizontalSpacing(12)

            self.apply.setText('Review Changes…')
            style_button_box(self.buttons, workflow_colors=True)
            self.choice('format','Output format',[(f.upper(),f) for f in ('jpeg','png','webp','avif','heic','bmp','gif','pdf','tiff','jp2','jxl')])
            self.configure_convert_formats()
            try:
                from kim_settings_file import read_processing_preferences
                proc_defaults = read_processing_preferences()
            except (OSError, ValueError):
                proc_defaults = {
                    'jpeg_scan': 'auto',
                    'jpeg_optimize': False,
                    'jp2_mode': 'lossy',
                    'jp2_quality': 95,
                    'background': '#FFFFFF',
                }
            self.choice('jp2_mode','JPEG 2000',[('Lossless','lossless'),('Lossy','lossy')])
            jp2_idx = self.fields['jp2_mode'].findData(proc_defaults['jp2_mode'])
            if jp2_idx >= 0:
                self.fields['jp2_mode'].setCurrentIndex(jp2_idx)
            self.spin('jp2_quality','JPEG 2000 lossy quality',1,100,int(proc_defaults['jp2_quality']))
            self.fields['progressive'] = QComboBox()

            for label, value in (
                ('Automatic', ''),
                ('Baseline', 'None'),
                ('Progressive', 'Plane'),
            ):
                self.fields['progressive'].addItem(label, value)

            self.fields['progressive'].setAccessibleName(
                'JPEG encoding mode'
            )

            scan_value = {
                'auto': '',
                'baseline': 'None',
                'progressive': 'Plane',
            }[proc_defaults['jpeg_scan']]

            self.fields['progressive'].setCurrentIndex(
                self.fields['progressive'].findData(scan_value)
            )
            self.fields['optimize'] = QCheckBox(
                'Optimize JPEG Huffman coding'
            )
            self.fields['optimize'].setChecked(
                bool(proc_defaults['jpeg_optimize'])
            )

            self.jpeg_help_rows = {
                key: with_help(self.fields[key], key)
                for key in ('progressive', 'optimize')
            }

            self.form.addRow(
                'JPEG encoding mode',
                self.jpeg_help_rows['progressive'],
            )
            self.form.addRow(
                self.jpeg_help_rows['optimize']
            )
            self.fields['strip']=QCheckBox()
            self.format_profile_note = QLabel()
            self.format_profile_note.setWordWrap(True)
            # Color-profile impacts are reported in Review changes.

            self.format_quality_note = QLabel()
            self.format_quality_note.setWordWrap(True)
            self.form.addRow('Encoder quality', self.format_quality_note)

            self.message.setText('')

            self.preview.hide()
            self.message.setText('Inspecting selected images…')
            self.message.show()

            self.setup_image_settings_inventory()

            self.convert_inspection_summary = QLabel(
                'Inspecting selected images…'
            )
            self.convert_inspection_summary.setWordWrap(True)

            self.layout.insertWidget(
                self.layout.indexOf(self.compression_details),
                self.convert_inspection_summary,
            )

            from PySide6.QtCore import QSettings

            self.convert_preferences = QSettings(
                'KIMng', 'ConvertSettings'
            )

            saved_format = self.convert_preferences.value(
                'output_format', '', type=str
            )

            combo = self.fields['format']
            index = combo.findData(saved_format)

            if index >= 0 and combo.model().item(index).isEnabled():
                combo.setCurrentIndex(index)

            def remember_convert_format():
                value = combo.currentData()

                if value:
                    self.convert_preferences.setValue(
                        'output_format', value
                    )

            self.buttons.accepted.connect(
                remember_convert_format
            )

            self.apply.setEnabled(False)

            from kim_review_ui import remember_dialog_size

            remember_dialog_size(
                self,
                'ConvertSettingsV3',
                QSize(640, 560),
            )

        elif kind=='compress':
            base_quality=70 if preset=='maximum' else 85

            # Native KDE/Qt tabs for the formats represented in
            # this compression batch. Preserve the existing selector
            # API so format-specific fields and values are unchanged.
            from PySide6.QtWidgets import QTabBar

            class CompressionFormatTabs(QTabBar):
                def addItem(self, label, value):
                    index = self.addTab(label)
                    self.setTabData(index, value)
                    return index

                def currentData(self):
                    index = self.currentIndex()
                    return (
                        self.tabData(index)
                        if index >= 0 else None
                    )

                def findData(self, value):
                    for index in range(self.count()):
                        if self.tabData(index) == value:
                            return index
                    return -1

                def clear(self):
                    while self.count():
                        self.removeTab(self.count() - 1)

            self.compression_type = CompressionFormatTabs()
            self.compression_type.setExpanding(False)
            self.compression_type.setUsesScrollButtons(True)
            policy = self.compression_type.sizePolicy()
            policy.setVerticalPolicy(QSizePolicy.Fixed)
            self.compression_type.setSizePolicy(policy)
            self.compression_type.setAccessibleName(
                "Compression format settings"
            )
            self.form.addRow(self.compression_type)
            self.compression_type.currentChanged.connect(
                self.refresh
            )

            self.setWindowTitle('KIMng – Compress images')

            from PySide6.QtWidgets import QStackedWidget

            self.compression_stack = QStackedWidget()
            self.compression_stack.setSizePolicy(
                QSizePolicy.Preferred, QSizePolicy.Fixed
            )
            self.compression_pages = {}

            for codec, title in (
                ('JPEG', 'JPEG quality'),
                ('PNG', 'Compression level'),
                ('WEBP', 'WebP quality'),
                ('AVIF', 'AVIF quality'),
            ):
                page = QWidget()
                page_layout = QFormLayout(page)
                page_layout.setContentsMargins(0, 6, 0, 0)
                page_layout.setVerticalSpacing(7)

                key = (
                    'png' if codec == 'PNG'
                    else codec.lower() + '_quality'
                )

                control = QSpinBox()

                if codec == 'PNG':
                    control.setRange(0, 9)
                    control.setValue(
                        9 if preset == 'maximum' else 6
                    )
                else:
                    control.setRange(1, 100)
                    control.setValue(base_quality)

                self.fields[key] = control
                page_layout.addRow(title, control)

                if codec == 'JPEG':
                    self.fields['progressive'] = QComboBox()

                    for label, value in (
                        ('Automatic', ''),
                        ('Baseline', 'None'),
                        ('Progressive', 'Plane'),
                    ):
                        self.fields['progressive'].addItem(
                            label, value
                        )

                    self.fields['progressive'].setAccessibleName(
                        'JPEG encoding mode'
                    )
                    self.fields['optimize'] = QCheckBox(
                        'Optimize JPEG Huffman coding'
                    )
                    if preset == 'custom':
                        try:
                            from kim_settings_file import read_processing_preferences
                            proc_defaults = read_processing_preferences()
                        except (OSError, ValueError):
                            proc_defaults = {'jpeg_scan': 'auto', 'jpeg_optimize': False}
                        scan_value = {
                            'auto': '',
                            'baseline': 'None',
                            'progressive': 'Plane',
                        }[proc_defaults['jpeg_scan']]

                        self.fields['progressive'].setCurrentIndex(
                            self.fields['progressive'].findData(
                                scan_value
                            )
                        )
                        self.fields['optimize'].setChecked(
                            bool(proc_defaults['jpeg_optimize'])
                        )
                    else:
                        self.fields['progressive'].setCurrentIndex(
                            self.fields['progressive'].findData('Plane')
                        )

                    self.jpeg_help_rows = {
                        key: with_help(self.fields[key], key)
                        for key in ('progressive', 'optimize')
                    }

                    page_layout.addRow(
                        'JPEG encoding mode',
                        self.jpeg_help_rows['progressive'],
                    )
                    page_layout.addRow(
                        self.jpeg_help_rows['optimize']
                    )

                elif codec == 'PNG':
                    explanation = QLabel(
                        'PNG compression is lossless. '
                        'Higher levels may take longer.'
                    )
                    explanation.setWordWrap(True)
                    page_layout.addRow(explanation)

                self.compression_pages[codec] = (
                    self.compression_stack.addWidget(page)
                )

            self.form.addRow(self.compression_stack)
            self.form.setRowVisible(self.compression_type, False)
            self.form.setRowVisible(self.compression_stack, False)
            # Start at the first page's measured size. Refresh will
            # adjust this whenever the selected format changes.
            self.compression_stack.setFixedHeight(
                self.compression_stack.currentWidget().sizeHint().height()
            )
            self.apply.setText('Review Changes…')
            style_button(self.apply, 'review', workflow_colors=True)
            style_button(self.buttons.button(QDialogButtonBox.Cancel), 'cancel', workflow_colors=True)

            resume_opts = getattr(self, '_compression_resume_options', None)

            if resume_opts is not None:
                self.fields['jpeg_quality'].setValue(int(resume_opts.jpeg_quality))
                self.fields['webp_quality'].setValue(int(resume_opts.webp_quality))
                self.fields['avif_quality'].setValue(int(resume_opts.avif_quality))
                self.fields['png'].setValue(int(resume_opts.png_level))
                scan_index = self.fields['progressive'].findData(
                    resume_opts.jpeg_scan
                )

                if scan_index >= 0:
                    self.fields['progressive'].setCurrentIndex(
                        scan_index
                    )
                self.fields['optimize'].setChecked(bool(resume_opts.jpeg_optimize))
            self.message.hide()

            self.setup_image_settings_inventory()
        elif kind=='copyright':
            self.setWindowTitle(
                'KIMng - Set creator/copyright/usage'
            )
            self.resize(620, 230)
            self.apply.setText('Review Changes…')
            self.apply.setIcon(QIcon.fromTheme(
                'dialog-ok-apply',
                self.style().standardIcon(
                    QStyle.SP_DialogApplyButton
                ),
            ))
            self.inherited = copyright_settings()

            for field, label in (
                ('creator', 'Creator'),
                ('notice', 'Copyright'),
                ('rights', 'Usage terms'),
            ):
                row = QWidget(self)
                controls = QHBoxLayout(row)
                controls.setContentsMargins(0, 0, 0, 0)
                controls.setSpacing(6)

                edit = QLineEdit(self.inherited[field])
                edit.setObjectName(
                    'copyright_' + field
                )
                edit.setClearButtonEnabled(True)
                self.fields[field] = edit
                controls.addWidget(edit, 1)

                reset = QToolButton(row)
                reset.setObjectName(
                    'reset_copyright_' + field
                )
                reset.setIcon(QIcon.fromTheme(
                    'view-refresh',
                    self.style().standardIcon(
                        QStyle.SP_BrowserReload
                    ),
                ))
                reset.setIconSize(QSize(16, 16))
                reset.setFixedSize(28, 28)
                reset.setToolTip(
                    'Reset ' + label.lower()
                    + ' from KIMng Settings'
                )
                reset.setAccessibleName(
                    'Reset ' + label.lower()
                    + ' from Settings'
                )
                reset.setAutoRaise(False)
                reset.clicked.connect(
                    lambda checked=False, key=field:
                    self.reset_setting(key)
                )
                controls.addWidget(reset)
                self.form.addRow(label, row)

            self.message.setText(
                'Blank fields remain unchanged. '
                'Settings values are prefilled; edit or reset them '
                'for this batch. Review changes before applying.'
            )
            self.preview.hide()
        elif kind=='strip':
            self.choice('mode','Metadata to remove',[('GPS location metadata','gps'),('AI metadata','ai'),('Descriptive metadata','all')])
            self.form.addRow('Full removal in Recipes',with_help(QLabel('Recipes also offers Remove All Metadata, including ICC.'),'strip'))
        elif kind=='rename':
            self.rename_policy_widget = QWidget(self)
            rename_policy_row = QHBoxLayout(self.rename_policy_widget)
            rename_policy_row.setContentsMargins(0, 0, 0, 0)

            self.rename_policy_group = QButtonGroup(self)
            self.rename_create = QRadioButton(
                'Create renamed copies (originals untouched)'
            )
            self.rename_overwrite = QRadioButton(
                'Rename selected originals (confirmation required)'
            )
            self.rename_policy_group.addButton(self.rename_create)
            self.rename_policy_group.addButton(self.rename_overwrite)
            self.rename_create.setChecked(True)

            rename_policy_row.addWidget(self.rename_create)
            rename_policy_row.addWidget(self.rename_overwrite)
            rename_policy_row.addStretch(1)
            self.form.addRow(
                'Save renamed images', self.rename_policy_widget
            )
            self.choice('method','Method',[(label,value) for label,value in [('Sequential numbering','sequential'),('Rename using Image Capture Date','exifdate'),('Lowercase','lowercase'),('Uppercase','uppercase'),('Spaces to dashes','spacestodash'),('Spaces to underscores','spacestounderscore'),('Underscores to spaces','underscorestospace'),('Dashes to spaces','dashestospace'),('Add prefix','addprefix'),('Add suffix','addsuffix'),('Replace text','overwrite')]])
            for field,label,default in [('value','Base name','image_'),('replacement','Replace with','')]:
                self.fields[field]=QLineEdit(default); self.form.addRow(label,self.fields[field])
            self.spin('start','Starting number',0,1000000000,1); self.spin('padding','Minimum digits',1,18,3)
            self.choice('date_format','Date format',[('YYYYMMDD_HHMMSS','compact'),('YYYY-MM-DD_HH-MM-SS','iso'),('YYYY-DD-MM_HH-MM-SS','day_first'),('IMG-YYYYMMDD_HHMMSS','camera')])
            self.rename_method='sequential'; self.rename_states={}
            self.fields['method'].currentIndexChanged.connect(self.rename_method_changed)
            from kim_preview import qt_classes
            self.rename_view=qt_classes()[0](self)
            self.rename_table=self.rename_view.table
            self.layout.insertWidget(self.layout.indexOf(self.preview),self.rename_view,1)
            self.resize(830,610)
            self.apply.setText('Review Changes…')
            self.rename_approved=None; self.rename_pending=False
            self.preview.setMaximumHeight(75)
            self.preview.hide()
            self.update_rename_controls()
            from kim_review_ui import DestinationControls, DestinationReviewLifecycle

            from kim_destination import preferred_destination_from_settings

            initial_directory = preferred_destination_from_settings(validate=False)
            controls = DestinationControls(
                initial_directory, str(Path(self.files[0]).parent),
                'Rename destination', parent=self,
            )
            self.fields['directory'] = controls.entry
            self.layout.insertWidget(self.layout.indexOf(self.buttons), controls)
            self.rename_destination = DestinationReviewLifecycle(
                controls, self, invalidate=self.invalidate_rename,
                replan=lambda _: self.refresh(), unchanged=self.refresh,
            )
            self.message.clear()
            self.message.hide()

            self.rename_view.setSizePolicy(
                QSizePolicy.Expanding,
                QSizePolicy.Expanding,
            )

            rename_layout = self.rename_view.layout()
            rename_layout.setContentsMargins(0, 0, 0, 0)
            rename_layout.setSpacing(6)

            self.rename_view.summary.setMinimumHeight(0)
            self.rename_view.summary.setMaximumHeight(16777215)
            self.rename_view.summary.setSizePolicy(
                QSizePolicy.Preferred,
                QSizePolicy.Maximum,
            )
            self.rename_view.summary.setAlignment(
                Qt.AlignLeft | Qt.AlignTop
            )

            self.rename_table.setMinimumHeight(150)
            self.rename_table.setMaximumHeight(16777215)
            self.rename_table.setSizePolicy(
                QSizePolicy.Expanding,
                QSizePolicy.Expanding,
            )

            rename_layout.setStretchFactor(
                self.rename_table, 1
            )

            self.layout.setStretchFactor(
                self.rename_view, 1
            )

            self.setWindowTitle('KIMng - Rename images')
        self.timer=QTimer(self); self.timer.setSingleShot(True); self.timer.setInterval(100); self.timer.timeout.connect(self.refresh)
        if kind == 'rename':
            self.rename_create.toggled.connect(
                lambda checked: checked and self.schedule_rename()
            )
            self.rename_overwrite.toggled.connect(
                lambda checked: checked and self.schedule_rename()
            )

        for widget in self.fields.values():
            signal=widget.textChanged if isinstance(widget,QLineEdit) else widget.currentIndexChanged if isinstance(widget,QComboBox) else widget.toggled if isinstance(widget,QCheckBox) else widget.valueChanged
            if kind == 'rename':
                if widget is not self.fields['directory']:
                    signal.connect(self.schedule_rename)
            else:
                signal.connect(lambda *_: self.timer.start())
        if kind in ('resize','percent','compress') and self.files:
            self.worker = SourceHeaders(self.files, self)
            self.worker.finished.connect(self.headers_finished)
            if kind == 'compress':
                self.worker.compression_progress.connect(
                    self.update_compression_inspection
                )
                QTimer.singleShot(
                    0, self.start_compression_inspection
                )
            else:
                if kind == 'resize':
                    self.worker.header_progress.connect(
                        self.update_resize_inspection
                    )
                self.worker.start()
        if kind == 'convert':
            self.populate_convert_inventory()

            self.worker = ConvertSettingsInspection(
                self.files, self
            )
            self.worker.inspected.connect(
                self.update_convert_inspection
            )
            self.worker.finished.connect(
                self.convert_inspection_finished
            )

            QTimer.singleShot(
                0, self.start_compression_inspection
            )

        self.refresh()
        if kind == 'compress':
            from kim_review_ui import remember_dialog_size

            self.populate_compression_table()
            remember_dialog_size(self, 'CompressSettings', QSize(640, self.sizeHint().height()))

    def setup_image_settings_inventory(self):
        """Build the shared ordinary-action Settings inventory."""
        self.compress_table=QTableWidget(0,3)
        self.compress_table.setHorizontalHeaderLabels(
            ('Image', 'Format', 'Status')
        )
        self.compress_table.setEditTriggers(
            QAbstractItemView.NoEditTriggers
        )
        self.compress_table.setSelectionBehavior(
            QAbstractItemView.SelectRows
        )
        self.compress_table.setIconSize(QSize(84,64))
        header=self.compress_table.horizontalHeader()
        header.setSectionResizeMode(0,QHeaderView.Stretch)
        header.setSectionResizeMode(1,QHeaderView.Fixed)
        header.setSectionResizeMode(2,QHeaderView.Fixed)

        metrics = self.compress_table.fontMetrics()
        header.resizeSection(
            1,
            max(76, metrics.horizontalAdvance('Format') + 24),
        )
        header.resizeSection(
            2,
            max(108, metrics.horizontalAdvance('Inspecting…') + 24),
        )

        self.compress_table.setAlternatingRowColors(True)
        vertical_header = self.compress_table.verticalHeader()
        vertical_header.hide()
        vertical_header.setSectionResizeMode(QHeaderView.Fixed)
        vertical_header.setDefaultSectionSize(30)

        self.layout.insertWidget(
            self.layout.indexOf(self.buttons),
            self.compress_table,1
        )
        from kim_image_cache import OriginalImageCache
        from kim_review_ui import InventoryThumbnailScheduler
        from kim_photo_selection import read_thumbnail
        from kim_preview import review_icon
        from kim_process import check_source

        self.compression_original_cache = OriginalImageCache()

        def _settings_thumb_key(item):
            key = item.data(Qt.UserRole)
            if not key:
                key = item.toolTip().splitlines()[0] if item.toolTip() else ""
            return str(key) if key else None

        def _settings_thumb_prepare(filename, _item):
            expected = self.header_stamps.get(filename)
            return (tuple(expected),) if expected is not None else (None,)

        def _settings_thumb_render(filename, payload):
            (expected,) = payload
            if expected is not None:
                check_source(Path(filename), expected)
                image = self.compression_original_cache.thumbnail(
                    filename, expected, QSize(84, 64)
                )
                check_source(Path(filename), expected)
                return image, expected
            image, _ = read_thumbnail(filename, QSize(84, 64))
            return image, None

        def _settings_thumb_apply(filename, item, value, error):
            try:
                image, expected = value if value is not None else (None, None)
                if expected is not None:
                    check_source(Path(filename), expected)
                if image is not None and not image.isNull():
                    item.setIcon(
                        review_icon(
                            image,
                            self.kind == "compress"
                            and filename not in self.compress_eligible,
                        )
                    )
                elif error:
                    item.setToolTip(
                        item.toolTip()
                        + "\nThumbnail unavailable: "
                        + error
                    )
            except Exception as exc:
                item.setToolTip(
                    item.toolTip()
                    + "\nThumbnail unavailable: "
                    + str(exc)
                )
            return True

        self._compression_thumbnail_scheduler = InventoryThumbnailScheduler(
            self.compress_table,
            self,
            render_fn=_settings_thumb_render,
            apply_fn=_settings_thumb_apply,
            key_fn=_settings_thumb_key,
            prepare_fn=_settings_thumb_prepare,
            is_eligible_fn=lambda: (
                not self.closing
                and self.worker is None
                and not getattr(self, "_thumbnail_shutdown", False)
            ),
            buffer=2,
            fallback_rows=6,
            interval_ms=20,
        )

        self.compression_details = QPushButton('Show details')
        self.compression_details.setAutoDefault(False)
        self.compression_details.hide()

        self.compression_details_panel = QPlainTextEdit()
        self.compression_details_panel.setReadOnly(True)
        self.compression_details_panel.setMaximumHeight(145)
        self.compression_details_panel.setMinimumHeight(85)
        self.compression_details_panel.hide()
        self.compression_details.clicked.connect(
            self.show_compression_inspection_details
        )

        self.layout.insertWidget(
            self.layout.indexOf(self.compress_table),
            self.compression_details,
            0,
            Qt.AlignLeft,
        )

        self.layout.insertWidget(
            self.layout.indexOf(self.compress_table),
            self.compression_details_panel,
        )

        from PySide6.QtWidgets import QProgressBar

        self.compression_inspection_progress = QProgressBar()
        self.compression_inspection_progress.setRange(
            0, len(self.files)
        )
        self.compression_inspection_progress.setValue(0)
        self.compression_inspection_progress.setFormat(
            '%v of %m images inspected'
        )
        self.compression_inspection_progress.setTextVisible(True)

        self.layout.insertWidget(
            self.layout.indexOf(self.compress_table),
            self.compression_inspection_progress,
        )

        self.compression_rows = {
            str(filename): index
            for index, filename in enumerate(self.files)
        }

        self.layout.setStretch(
            self.layout.indexOf(self.compress_table), 1
        )

        self.compress_table.setSizePolicy(
            QSizePolicy.Expanding,
            QSizePolicy.Expanding,
        )

    def configure_convert_formats(self):
        """Disable output formats without qualified encoder support."""
        import shutil
        import subprocess

        from kim_image_encoding import (
            FormatRegistry,
            conversion_coder_supported,
            output_coder,
        )

        combo = self.fields['format']
        identify = shutil.which('identify')
        registry = ''

        if identify:
            try:
                result = subprocess.run(
                    [identify, '-list', 'format'],
                    capture_output=True,
                    text=True,
                    timeout=12,
                    check=False,
                )
                if result.returncode == 0:
                    registry = result.stdout
            except (OSError, subprocess.TimeoutExpired):
                pass

        capabilities = FormatRegistry.parse(registry)
        available = []

        for index in range(combo.count()):
            fmt = combo.itemData(index)
            coder = output_coder(fmt)

            supported = conversion_coder_supported(
                capabilities, coder, "write"
            )

            item = combo.model().item(index)

            if supported:
                available.append(index)
            else:
                item.setEnabled(False)
                combo.setItemData(
                    index,
                    'Encoder unavailable on this system',
                    Qt.ToolTipRole,
                )

        if available:
            combo.setCurrentIndex(available[0])
        else:
            combo.setCurrentIndex(-1)
            self.apply.setEnabled(False)
            self.message.setText(
                'No supported output encoders are available.'
            )

        return bool(available)



    def resizeEvent(self, event):
        super().resizeEvent(event)


    def update_rotation_preview(self, *_):
        """Inspect only bounded thumbnails. Never write source pixels."""
        if self.kind != 'rotate':
            return True

        selected = self.rotate_selector.currentData()

        if not selected:
            self.before_picture.setText('No image selected')
            self.after_picture.setText('No image selected')
            return False

        from kim_photo_selection import read_thumbnail

        try:
            original, stamp = read_thumbnail(
                selected, QSize(360, 260), auto_orient=False
            )

            if self.rotate_exif:
                rotated, second_stamp = read_thumbnail(
                    selected, QSize(360, 260), auto_orient=True
                )
                if stamp != second_stamp:
                    raise ValueError('Image changed during inspection')
            else:
                angle = self.rotation.degrees.value()
                rotated = original.transformed(
                    QTransform().rotate(angle),
                    Qt.SmoothTransformation
                )

            if original.isNull() or rotated.isNull():
                raise ValueError('Preview decoder unavailable')

            left = QPixmap.fromImage(original)
            right = QPixmap.fromImage(rotated)

            self.before_picture.setPixmap(
                left.scaled(
                    340, 245,
                    Qt.KeepAspectRatio,
                    Qt.SmoothTransformation
                )
            )

            self.after_picture.setPixmap(
                right.scaled(
                    340, 245,
                    Qt.KeepAspectRatio,
                    Qt.SmoothTransformation
                )
            )

            self.before_picture.setToolTip('Before rotation')
            self.after_picture.setToolTip('After rotation')
            return True

        except Exception as exc:
            self.before_picture.setText(
                'Preview unavailable: ' + str(exc)
            )
            self.after_picture.setText(
                'No verified preview available'
            )
            return False

    def start_compression_inspection(self):
        """Start selection validation after Settings is presented."""
        if self.worker is None:
            return

        if self.closing:
            worker, self.worker = self.worker, None
            worker.deleteLater()
            super().reject()
            return

        self.worker.start()


    def update_compression_inspection(
        self, completed, total, path, record, problem
    ):
        """Display completed source inspection without enabling early Apply."""
        if self.closing:
            return

        self.compression_inspection_progress.setValue(completed)

        row = self.compression_rows.get(path)
        if row is None:
            return

        if record:
            fmt = str(record[2])
        else:
            fmt = 'Unknown'

        if problem:
            status = 'Blocked'
            explanation = problem
        elif record and record[2] in (
            'JPEG', 'PNG', 'WEBP', 'AVIF'
        ):
            status = 'Ready'
            explanation = 'Eligible for format-specific compression'
        elif record:
            status = 'Skipped'
            explanation = 'Unsupported compression format'
        else:
            status = 'Blocked'
            explanation = 'No verified image-format result'

        for column, value in (
            (1, fmt),
            (2, status),
        ):
            item = self.compress_table.item(row, column)

            if item is not None:
                item.setText(value)
                item.setToolTip(path + '\\n' + explanation)

        item = self.compress_table.item(row, 0)
        if item is not None:
            item.setToolTip(path + '\\n' + explanation)

        # Update the summary without recomputing the whole
        # table or changing settings eligibility prematurely.
        self.set_preview_text('Inspecting selected images…')



    def populate_convert_inventory(self):
        inventory_table = self.compress_table
        updates_enabled = inventory_table.updatesEnabled()
        inventory_table.setUpdatesEnabled(False)
        try:
            table = self.compress_table

            table.setRowCount(len(self.files))

            for row, filename in enumerate(self.files):
                path = str(filename)

                for column, value in enumerate((
                    Path(path).name,
                    '',
                    'Inspecting…',
                )):
                    item = QTableWidgetItem(value)
                    item.setToolTip(path)
                    table.setItem(row, column, item)

            table.setMinimumHeight(210)
            table.setMaximumHeight(16777215)
        finally:
            inventory_table.setUpdatesEnabled(updates_enabled)

    def update_convert_inspection(
        self, completed, total, path, record, problem
    ):
        if self.closing:
            return

        self.compression_inspection_progress.setValue(
            completed
        )

        row = self.compression_rows.get(path)

        if row is None:
            return

        if record:
            values = (str(record[2]), 'Inspected')
        else:
            values = ('Unknown', 'Check in review')

        for column, value in enumerate(values, 1):
            item = self.compress_table.item(row, column)

            if item is not None:
                item.setText(value)
                item.setToolTip(
                    path + ("\\n" + problem if problem else "")
                )

        original = self.compress_table.item(row, 0)

        if original is not None and problem:
            original.setToolTip(path + "\\n" + problem)

    def convert_inspection_finished(self):
        worker, self.worker = self.worker, None

        self.headers = dict(worker.headers)
        self.header_stamps = dict(worker.stamps)
        self.header_errors = dict(worker.problems)

        worker.deleteLater()

        if self.closing:
            super().reject()
            return

        # Settings inspection does not authorize conversion.
        # Every selected source continues to the existing
        # operation-specific Review Changes planner.

        self.compress_eligible = list(self.files)

        self.compression_inspection_progress.hide()
        self.compression_details.show()

        self.compress_table.verticalHeader().setDefaultSectionSize(
            74
        )

        self._compression_thumbnail_scheduler.invalidate()

        count = len(self.files)
        inspected = len(self.headers)
        pending = count - inspected

        summary = f'{inspected} inspected'

        if pending:
            summary += f', {pending} to check in review'

        self.convert_inspection_summary.setText(
            summary + '.'
        )

        self.refresh()

        self.schedule_compression_thumbnails()

    def populate_compression_types(self):
        from collections import Counter
        counts = Counter(
            record[2]
            for record in self.headers.values()
            if record and len(record) > 2 and record[2]
        )
        previous=self.compression_type.currentData()
        self.compression_type.blockSignals(True)
        self.compression_type.clear()

        self.compression_type.addItem(
            f'All ({len(self.files)})',
            'ALL',
        )
        for kind, label in (('JPEG', 'JPEG'), ('PNG', 'PNG'), ('WEBP', 'WebP'), ('AVIF', 'AVIF')):
            count = counts[kind]
            if count:
                self.compression_type.addItem(f'{label} ({count})', kind)
        if previous is not None:
            index=self.compression_type.findData(previous)
            if index>=0: self.compression_type.setCurrentIndex(index)
        self.compression_type.blockSignals(False)

    def populate_compression_table(self):
        """Display every selected file, including failed inspections."""
        from kim_preview import (
            fit_review_table,
            review_row_style,
        )

        self._compression_thumbnail_scheduler.reset_inventory()
        self.compress_table.setUpdatesEnabled(False)
        self.compress_table.setSortingEnabled(False)

        self.compress_table.setRowCount(
            len(self.files)
        )

        # Each item is rebound below to its actual source.
        # Never retain an icon belonging to a previous row.
        self.compress_table.clearContents()

        problems = getattr(
            self,
            'header_errors',
            {},
        )

        inspected = self.worker is None

        self.compress_table.verticalHeader().setDefaultSectionSize(
            74 if inspected else 30
        )

        eligible = set(self.compress_eligible)

        for index, filename in enumerate(self.files):
            path = str(filename)
            record = self.headers.get(path)

            fmt = (
                str(record[2])
                if record
                else 'Unknown'
            )

            issue = problems.get(path)

            if not inspected and not record and not issue:
                status = 'Inspecting…'
                explanation = (
                    'Checking the selected image format'
                )

            elif issue:
                status = 'Blocked'
                explanation = issue

            elif path in eligible:
                status = 'Ready'
                explanation = (
                    'Eligible for format-specific compression'
                )

            elif record:
                status = 'Skipped'
                explanation = (
                    'Compression supports JPEG, PNG, '
                    'WebP and AVIF'
                )

            else:
                status = 'Blocked'
                explanation = (
                    'No verified image-format result'
                )

            values = (
                Path(path).name,
                fmt,
                status,
            )

            for column, value in enumerate(values):
                item = self.compress_table.item(index, column)

                if item is None:
                    item = QTableWidgetItem(str(value))
                    self.compress_table.setItem(
                        index, column, item
                    )
                else:
                    item.setText(str(value))

                item.setData(Qt.UserRole, path)

                item.setToolTip(
                    path + '\\n' + explanation
                )

                if column == 0:
                    self._compression_thumbnail_scheduler.bind_item(path, item)

            review_row_style(
                self.compress_table,
                index,
                status == 'Skipped',
            )

        self.compress_table.setSortingEnabled(
            inspected and self.kind == 'compress'
        )

        self.compress_table.setUpdatesEnabled(True)

        if inspected and self.kind == 'compress':
            self.filter_compression_inventory()

        table_height = fit_review_table(
            self.compress_table,
            maximum_rows=3 if inspected else 6,
        )

        self.compress_table.setMinimumHeight(table_height)
        self.compress_table.setMaximumHeight(16777215)

        if inspected:
            self.schedule_compression_thumbnails()



    def show_compression_inspection_details(self):
        """Expand inspection diagnostics inside Settings."""
        panel = self.compression_details_panel
        visible = not panel.isVisible()

        if visible:
            problems = getattr(self, 'header_errors', {})
            lines = []

            if problems:
                lines.append(
                    f'Inspection issues ({len(problems)})'
                    if self.kind == 'convert'
                    else f'Blocked images ({len(problems)})'
                )
                lines.extend(
                    f'{Path(path).name}: {reason}'
                    for path, reason in problems.items()
                )
            elif self.kind == 'convert':
                lines.append(
                    'Conversion compatibility and metadata impacts '
                    'are checked in Review Changes.'
                )
            else:
                lines.append('No blocked images.')

            panel.setPlainText(chr(10).join(lines))

        panel.setVisible(visible)

        self.compression_details.setText(
            'Hide details' if visible else 'Show details'
        )


    def filter_compression_inventory(self, *_):
        """Filter presentation without changing execution inventory."""
        if (
            self.kind != 'compress'
            or self.closing
            or self.worker is not None
        ):
            return

        selected = self.compression_type.currentData()

        for row in range(self.compress_table.rowCount()):
            item = self.compress_table.item(row, 0)

            if item is None:
                continue

            path = item.data(Qt.UserRole)
            record = self.headers.get(path)

            visible = (
                selected in (None, 'ALL')
                or (
                    record is not None
                    and record[2] == selected
                )
            )

            self.compress_table.setRowHidden(
                row,
                not visible,
            )

        self.form.setRowVisible(
            self.compression_stack,
            selected not in (None, 'ALL'),
        )


    def schedule_compression_thumbnails(self, *_):
        self._compression_thumbnail_scheduler.schedule()

    def update_resize_inspection(self, completed, total, path, record, problem):
        if self.closing or self.kind != 'resize':
            return
        if hasattr(self, 'resize_progress'):
            self.resize_progress.setRange(0, max(1, total))
            self.resize_progress.setValue(completed)
            self.resize_progress.show()
        if hasattr(self, 'resize_summary'):
            self.resize_summary.setText(
                f"Inspecting images: {completed} of {total}"
            )
            self.resize_summary.show()
        row = completed - 1
        if hasattr(self, 'resize_table') and 0 <= row < self.resize_table.rowCount():
            orig_item = self.resize_table.item(row, 1)
            if orig_item is not None:
                if record and record[0] and record[1]:
                    orig_item.setText(f"{int(record[0])} × {int(record[1])}")
                elif problem:
                    orig_item.setText("Unavailable")
                    orig_item.setToolTip(problem)
                orig_item.setTextAlignment(Qt.AlignCenter)

    def headers_finished(self):
        worker, self.worker = self.worker, None

        self.headers = dict(worker.headers)
        self.header_stamps = dict(worker.stamps)
        self.header_error = worker.error

        self.header_errors = dict(
            getattr(worker, 'problems', {})
        )

        worker.deleteLater()

        if self.closing:
            super().reject()
            return

        if self.kind == 'resize' and hasattr(self, 'resize_progress'):
            self.resize_progress.hide()

        if self.kind != 'compress':
            self.refresh()
            return

        if self.header_error:
            for filename in self.files:
                if filename not in self.headers:
                    self.header_errors.setdefault(
                        filename,
                        self.header_error,
                    )

        for filename in self.files:
            if filename not in self.headers:
                self.header_errors.setdefault(
                    filename,
                    'Image inspection did not complete',
                )

        self.compression_inspection_progress.setValue(
            len(self.files)
        )
        self.compression_inspection_progress.hide()

        self._compression_thumbnail_scheduler.invalidate()
        self.compression_details.setVisible(True)
        self.populate_compression_types()
        self.refresh()
        self.populate_compression_table()

        if not self.compress_eligible:
            def compact_blocked_selection():
                if self.closing or self.compress_eligible:
                    return

                self.form.invalidate()
                self.layout.invalidate()
                self.layout.activate()

                self.resize(
                    self.width(),
                    self.sizeHint().height(),
                )

            QTimer.singleShot(0, compact_blocked_selection)

    def geometry_finished(self):
        worker,self.worker=self.worker,None
        self.geometry_cache[worker.geometry]=(worker.lines,worker.error,worker.rows); worker.deleteLater()
        if self.closing: super().reject()
        else: self.refresh()

    def reject(self):
        if self.worker:
            self.closing=True; self.worker.requestInterruption(); self.apply.setEnabled(False)
        else: super().reject()

    def closeEvent(self,event):
        if self.worker: self.reject(); event.ignore()
        else: event.accept()

    def spin(self,key,label,low,high,value):
        w=QSpinBox(); w.setRange(low,high); w.setValue(value); self.fields[key]=w; self.form.addRow(label,w); return w

    def choice(self,key,label,values):
        w=QComboBox()
        for caption,value in values: w.addItem(caption,value)
        self.fields[key]=w; self.form.addRow(label,w); return w

    def rename_method_changed(self,*_):
        # Values belong to a method, so switching through unrelated forms never
        # erases a custom suffix, search string or numbering configuration.
        keys=('value','replacement','start','padding')
        self.rename_states[self.rename_method]=[self.fields[k].text() if isinstance(self.fields[k],QLineEdit) else self.fields[k].value() for k in keys]
        self.rename_method=self.fields['method'].currentData()
        defaults=['_photo' if self.rename_method=='addsuffix' else 'photo_' if self.rename_method in ('addprefix','sequential') else '', '', 1, 3]
        for key,value in zip(keys,self.rename_states.get(self.rename_method,defaults)):
            widget=self.fields[key]
            if isinstance(widget,QLineEdit): widget.setText(value)
            else: widget.setValue(value)
        self.update_rename_controls()
        self.refresh()

    def update_rename_controls(self):
        method=self.fields['method'].currentData()
        labels={'sequential':'Base name','addprefix':'Prefix','addsuffix':'Suffix','overwrite':'Find'}
        if method in labels: self.form.labelForField(self.fields['value']).setText(labels[method])
        for key,visible in {'value':method in labels,'replacement':method=='overwrite',
                            'start':method=='sequential','padding':method=='sequential','date_format':method=='exifdate'}.items():
            self.form.setRowVisible(self.fields[key],visible)

    def reset_setting(self,key): self.fields[key].setText(copyright_settings()[key])

    def invalidate_rename(self):
        self.rename_approved = None
        self.apply.setEnabled(False)
        if self.worker:
            self.rename_pending = True
            self.worker.requestInterruption()

    def schedule_rename(self, *_):
        self.invalidate_rename()
        self.timer.start()

    def update_resize_controls(self, *_):
        """Show only controls used by the selected sizing method."""
        method = self.fields['method'].currentData()
        dimensions = method in ('fit', 'exact')

        for key in ('preset', 'width', 'height'):
            self.form.setRowVisible(
                self.fields[key], dimensions
            )

        self.form.setRowVisible(
            self.fields['upscale'], method == 'fit'
        )
        self.form.setRowVisible(
            self.fields['percent'], method == 'percent'
        )

        descriptions = {
            'fit': (
                'Fits images within the specified dimensions '
                'without changing their proportions.'
            ),
            'exact': (
                'Forces the specified width and height. '
                'Images may appear stretched.'
            ),
            'percent': (
                '50% halves both dimensions. '
                '100% keeps them unchanged. '
                '200% doubles them.'
            ),
        }

        self.resize_help_label.setText(
            descriptions[method]
        )

        # This label is used elsewhere for inspection feedback.
        # Do not remove it from the dialog.
        if not self.header_error:
            self.message.clear()

    def size_preset(self):
        value=self.fields['preset'].currentData()
        if value:
            for key in ('width','height'): self.fields[key].setValue(int(value))

    def show_resize_table(self):
        rows = self.resize_rows
        values = []
        skipped = []

        for index, (filename, w, h, new_w, new_h) in enumerate(rows):
            values.append((
                Path(filename).name,
                f"{w} × {h}",
                f"{new_w} × {new_h}",
            ))

            if (w, h) == (new_w, new_h):
                skipped.append(index)

        if (
            hasattr(self, "_resize_thumbnail_scheduler")
            and self.resize_table.rowCount() != len(values)
        ):
            self._resize_thumbnail_scheduler.reset_inventory()

        update_review_table_values(
            self.resize_table,
            values,
            skipped,
        )

        for index, row in enumerate(rows):
            item = self.resize_table.item(index, 0)
            source_path = str(row[0])
            item.setData(Qt.UserRole, source_path)
            item.setToolTip(source_path)
            if hasattr(self, "_resize_thumbnail_scheduler"):
                self._resize_thumbnail_scheduler.bind_item(source_path, item)

        count = len(rows)

        self.resize_heading.setText(
            f"Preview changes: {count} image"
            + ("s" if count != 1 else "")
        )

        if skipped:
            self.resize_summary.setText(
                f"{len(skipped)} unchanged (will be skipped in Review Changes)."
            )
            self.resize_summary.show()
        else:
            self.resize_summary.clear()
            self.resize_summary.hide()

        configure_resize_dimension_table(
            self.resize_table,
            settings=True,
        )

        self.preview.hide()
        self.resize_table.show()

        self.schedule_resize_thumbnails()

    def schedule_resize_thumbnails(self):
        from pathlib import Path
        from PySide6.QtCore import QSize
        from PySide6.QtWidgets import QHeaderView
        from kim_image_cache import OriginalImageCache
        from kim_preview import review_icon, fit_review_table
        from kim_review_ui import InventoryThumbnailScheduler
        from kim_process import check_source

        if (
            self.closing
            or getattr(self, "_thumbnail_shutdown", False)
        ):
            return

        table = self.resize_table
        table.setIconSize(QSize(84, 64))

        if not hasattr(self, "_resize_original_cache"):
            self._resize_original_cache = OriginalImageCache()

        if not hasattr(self, "_resize_thumbnail_scheduler"):
            def _resize_key(item):
                key = item.data(Qt.UserRole)
                return str(key) if key else None

            def _resize_prepare(filename, _item):
                expected = self.header_stamps.get(filename)
                if expected is None:
                    # Header inspection has not arrived yet; skip without
                    # marking failed or spinning a retry loop.
                    return None
                return tuple(expected)

            def _resize_render(filename, expected):
                check_source(Path(filename), expected)
                image = self._resize_original_cache.thumbnail(
                    filename, expected, QSize(84, 64)
                )
                check_source(Path(filename), expected)
                return image, expected

            def _resize_apply(filename, item, value, error):
                try:
                    image, expected = value if value is not None else (None, None)
                    if expected is not None:
                        check_source(Path(filename), expected)
                    if image is not None and not image.isNull():
                        item.setIcon(review_icon(image, False))
                    elif error:
                        item.setToolTip(
                            filename + "\nThumbnail unavailable: " + error
                        )
                except Exception as exc:
                    item.setToolTip(
                        filename + "\nThumbnail unavailable: " + str(exc)
                    )
                # Terminal success or failure: mark settled to avoid retry loops.
                return True

            self._resize_thumbnail_scheduler = InventoryThumbnailScheduler(
                table,
                self,
                render_fn=_resize_render,
                apply_fn=_resize_apply,
                key_fn=_resize_key,
                prepare_fn=_resize_prepare,
                is_eligible_fn=lambda: (
                    not self.closing
                    and not getattr(self, "_thumbnail_shutdown", False)
                ),
                buffer=2,
                fallback_rows=6,
                interval_ms=20,
            )

        if getattr(
            self, "_resize_thumbnail_row_count", None
        ) != table.rowCount():
            self._resize_thumbnail_row_count = table.rowCount()
            vertical = table.verticalHeader()
            vertical.setSectionResizeMode(QHeaderView.Fixed)
            vertical.setDefaultSectionSize(74)
            fit_review_table(table, maximum_rows=3)

        self._resize_thumbnail_scheduler.schedule()


    def set_preview_text(self, text):
        if self.kind == 'compress':
            import re
            text = re.sub(r', 0 (?:blocked|skipped)', '', text)
            text = text.replace(
                'Each eligible file retains its original format; '
                'EXIF and ICC are preserved.',
                '',
            ).strip()

        if self.kind == 'resize':
            self.preview.hide()
            self.resize_table.show()

            loading = (
                "Inspecting" in text
                or "Planning" in text
            )

            summary_text = (
                "Updating planned dimensions…"
                if loading and self.headers
                and any(
                    self.resize_table.item(row, 1) is not None
                    and self.resize_table.item(row, 1).text() != "Pending"
                    for row in range(self.resize_table.rowCount())
                )
                else f"Inspecting images: {self.resize_progress.value()} of {len(self.files)}"
                if loading and hasattr(self, 'resize_progress')
                else "Inspecting images…"
                if loading
                else text
            )
            self.resize_summary.setText(summary_text)
            self.resize_summary.setVisible(bool(summary_text))

            for row in range(self.resize_table.rowCount()):
                item = self.resize_table.item(row, 2)

                if item is not None:
                    item.setText("Pending" if loading else "Unavailable")

                    from PySide6.QtGui import QBrush

                    item.setForeground(QBrush())
                    font = item.font()
                    font.setItalic(False)
                    item.setFont(font)

            return
        if self.kind == 'compress':
            self.preview.setText(text)
            self.preview.setVisible(bool(text))
        else:
            self.preview.setPlainText(text)

            if self.kind == 'rename':
                normal = (
                    text.startswith(
                        'Preparing changes'
                    )
                    or text.startswith(
                        'Preview changes: final'
                    )
                )

                # Keep errors visible, not the redundant
                # successful-plan explanation.
                self.preview.setVisible(
                    bool(text) and not normal
                )



    def refresh(self):
        if self.kind == 'resize':
            self.resize_rows = []
        if self.kind=='rename':
            self.start_rename_plan(); return
        if self.worker:
            self.set_preview_text('Inspecting selected images…' if self.kind=='compress' else 'Inspecting selected files / planning dimensions…'); self.apply.setEnabled(False); return
        try:
            if self.header_error: raise ValueError(self.header_error)
            if self.kind=='rotate':
                self.values = (
                    ['EXIF'] if self.rotate_exif else
                    [
                        f'{self.rotation.degrees.value():g}'
                        + self.condition.currentData()
                    ]
                )

                if not self.update_rotation_preview():
                    raise ValueError(
                        'Cannot safely preview the selected image.'
                    )

                lines = []
            elif self.kind == 'resize':
                method = self.fields['method'].currentData()

                if method == 'percent':
                    geometry = str(
                        self.fields['percent'].value()
                    ) + '%'
                else:
                    geometry = (
                        f"{self.fields['width'].value()}x"
                        f"{self.fields['height'].value()}"
                        + ('!' if method == 'exact' else '')
                    )
                    if (
                        method == 'fit'
                        and not self.fields['upscale'].isChecked()
                    ):
                        geometry += '>'

                from kim_recipe_image import ImageHandler
                if not geometry.endswith('%'):
                    ImageHandler().validate_step({
                        'op': 'image.resize_geometry',
                        'geometry': geometry
                    })

                resize_filter = self.fields[
                    'resize_filter'
                ].currentData()

                filter_labels = {
                    'auto': 'Automatic (ImageMagick default)',
                    'Lanczos': 'Lanczos',
                    'Cubic': 'Bicubic',
                    'Point': 'Nearest-neighbor',
                }

                if resize_filter not in filter_labels:
                    raise ValueError(
                        'Select a supported resampling algorithm.'
                    )

                self.values = [geometry, resize_filter]
                lines = [
                    'Planned geometry: ' + geometry,
                    'Resampling: ' + filter_labels[resize_filter],
                ]

                if self.files and geometry not in self.geometry_cache:
                    self.worker = GeometryPlan(
                        self.files, self.headers, geometry, self
                    )
                    self.worker.finished.connect(
                        self.geometry_finished
                    )
                    self.worker.start()
                    self.set_preview_text('Planning dimensions…')
                    self.apply.setEnabled(False)
                    return

                planned, error, rows = self.geometry_cache.get(
                    geometry, ([], None, [])
                )
                if error:
                    raise ValueError(error)

                self.resize_rows = rows
                lines += planned
            elif self.kind=='convert':
                fmt=self.fields['format'].currentData()
                if fmt is None:
                    self.apply.setEnabled(False)
                    self.message.setText(
                        'No supported output encoders are available.'
                    )
                    return
                self.form.setRowVisible(self.fields['jp2_mode'],fmt=='jp2'); self.form.setRowVisible(self.fields['jp2_quality'],fmt=='jp2' and self.fields['jp2_mode'].currentData()=='lossy')
                for key in ('progressive','optimize'):
                    self.form.setRowVisible(
                        self.jpeg_help_rows[key], fmt == 'jpeg'
                    )

                self.format_quality_note.setText(
                    'JPEG 2000 lossy quality applies only in Lossy mode.'
                    if fmt == 'jp2' and
                       self.fields['jp2_mode'].currentData() == 'lossy'
                    else 'Lossless mode does not expose a quality setting.'
                    if fmt == 'jp2' else ''
                )
                self.form.setRowVisible(
                    self.format_quality_note, fmt == 'jp2'
                )

                self.message.setText('')

                self.values=[fmt,self.fields['jp2_mode'].currentData(),str(self.fields['jp2_quality'].value()),self.fields['progressive'].currentData(),'true' if self.fields['optimize'].isChecked() else 'false','true' if self.fields['strip'].isChecked() else 'false']
                lines = []
            elif self.kind=='compress':
                if not self.files:
                    raise ValueError(
                        'No selected file paths were received from Dolphin.'
                    )

                problems = getattr(self, 'header_errors', {})
                formats={path:record[2] for path,record in self.headers.items()}
                allowed=('JPEG','PNG','WEBP','AVIF')
                self.compress_eligible=[path for path in self.files
                    if path not in problems and formats.get(path) in allowed]
                counts={kind:sum(formats.get(path)==kind for path in self.compress_eligible)
                        for kind in allowed}
                has_eligible = bool(self.compress_eligible)

                self.form.setRowVisible(
                    self.compression_type, has_eligible
                )
                self.form.setRowVisible(
                    self.compression_stack,
                    has_eligible and
                    self.compression_type.currentData() != 'ALL'
                )

                notice = getattr(
                    self, 'compression_preset_notice', None
                )
                if notice is not None:
                    notice.setVisible(has_eligible)

                self.filter_compression_inventory()
                self.schedule_compression_thumbnails()

                chosen=self.compression_type.currentData()
                field={'JPEG':'jpeg_quality','WEBP':'webp_quality',
                       'AVIF':'avif_quality','PNG':'png'}.get(chosen)
                if chosen in self.compression_pages:
                    self.compression_stack.setCurrentIndex(
                        self.compression_pages[chosen]
                    )
                    page = self.compression_stack.currentWidget()
                    self.compression_stack.setFixedHeight(
                        page.sizeHint().height()
                    )

                    self.form.invalidate()
                    self.layout.invalidate()
                    self.layout.activate()
                baseline_q,baseline_png=(70,9) if self.compression_preset=='maximum' else (85,6)
                adjusted=(any(counts[kind] and self.fields[key].value()!=baseline_q
                    for kind,key in (('JPEG','jpeg_quality'),('WEBP','webp_quality'),
                                     ('AVIF','avif_quality')))
                    or counts['PNG'] and self.fields['png'].value()!=baseline_png
                    or counts['JPEG'] and (self.fields['progressive'].currentData() != 'Plane'
                        or self.fields['optimize'].isChecked()))
                self.values=[str(self.fields[key].value()) for key in
                    ('jpeg_quality','webp_quality','avif_quality','png')]
                self.values += [self.fields['progressive'].currentData(),
                    'true' if self.fields['optimize'].isChecked() else 'false',
                    'true' if adjusted else 'false']
                self.message.clear()
                if not self.compress_eligible:
                    blocked_count = sum(
                        path in problems for path in self.files
                    )
                    skipped_count = len(self.files) - blocked_count

                    parts = ['0 Ready']
                    if skipped_count:
                        parts.append(f'{skipped_count} skipped')
                    if blocked_count:
                        parts.append(f'{blocked_count} blocked')
                    summary = '; '.join(parts) + '.'

                    if len(self.files) == 1 and problems:
                        summary += '\n' + next(iter(problems.values()))
                    elif problems:
                        summary += '\nSelect Show details for blocked image reasons.'
                    else:
                        summary += '\nNo supported images are eligible.'

                    raise ValueError(summary)
                blocked_count = sum(1 for path in self.files if path in problems)
                skipped_count = len(self.files) - len(self.compress_eligible) - blocked_count
                parts = [f'{len(self.compress_eligible)} Ready']
                if skipped_count:
                    parts.append(f'{skipped_count} skipped')
                if blocked_count:
                    parts.append(f'{blocked_count} blocked')
                lines = ['; '.join(parts) + '.']
            elif self.kind=='copyright':
                self.values=[self.fields[k].text() for k in ('creator','notice','rights')]
                if not any(self.values): raise ValueError('Enter at least one creator, copyright or usage-rights value, or reset from Settings.')
                lines=['Values are resolved for each selected image in Preview changes. {YEAR} in Copyright Notice uses its capture year, or the current year when missing. Blank fields preserve existing values.']
            elif self.kind=='strip':
                from kim_preview import STRIP_MODE_EXPLANATIONS
                value=self.fields['mode'].currentData(); self.values=[value]
                lines=[STRIP_MODE_EXPLANATIONS[value]]
            if (
                self.kind == 'resize'
                and self.files
                and len(self.resize_rows) == len(self.files)
            ):
                self.show_resize_table()
            elif self.kind == 'copyright':
                self.preview.hide()
            else:
                self.set_preview_text('\n'.join(lines))
            self.apply.setEnabled(True)
        except Exception as exc:
            if self.kind == 'copyright':
                self.message.setText(str(exc))
                self.preview.hide()
            else:
                self.set_preview_text(str(exc))
            self.apply.setEnabled(False)
            if self.kind=='rename': self.rename_table.setRowCount(0)

        finally:
            if self.kind in ('resize', 'convert'):
                self.message.setVisible(bool(self.message.text()))

        if self.kind == 'convert' and self.worker is not None:
            self.apply.setEnabled(False)


    def rename_request(self):
        method = self.fields['method'].currentData()
        policy = (
            'create' if self.rename_create.isChecked()
            else 'overwrite'
        )
        value=self.fields['date_format'].currentData() if method=='exifdate' else self.fields['value'].text()
        config=dict(method=method,value=value,replacement=self.fields['replacement'].text(),
                    start=self.fields['start'].value(),padding=self.fields['padding'].value(),directory=(self.fields['directory'].text() if policy == 'create' else ''))
        return policy, config

    def start_rename_plan(self):
        if self.rename_create.isChecked() and self.rename_destination.dirty:
            return
        self.apply.setEnabled(False)
        if self.worker:
            self.rename_pending=True; self.worker.requestInterruption(); return
        self.rename_pending=False
        self.policy, config = self.rename_request()
        value = config['value']
        self.values=[config['method'],'--parameters',value,config['replacement'],str(config['start']),str(config['padding'])]
        if config['directory']: self.values+=['--output-dir',config['directory']]
        from kim_preview import qt_classes
        self.worker=qt_classes()[1]('rename',self.policy,self.files,config,None,self)
        self.worker.progress.connect(lambda i,n,p:self.rename_view.summary.setText(f'Preview changes: inspecting image {i+1} of {n}: {Path(p).name}'))
        self.worker.finished.connect(self.rename_finished); self.worker.start()
        self.set_preview_text('Preparing output filenames…')

    def rename_finished(self):
        worker,self.worker=self.worker,None
        if self.closing: worker.deleteLater(); super().reject(); return
        if self.rename_pending or (
            self.rename_create.isChecked() and self.rename_destination.dirty
        ):
            worker.deleteLater()
            self.start_rename_plan()
            return
        if worker.error: self.set_preview_text(worker.error)
        else:
            self.rename_approved=worker.plan
            self.rename_view.show_plan(worker.plan)
            try:
                self.verify_rename_review()
            except (ValueError, OSError) as exc:
                self.apply.setToolTip(str(exc))
            else:
                self.apply.setEnabled(True)
                self.apply.setToolTip('')
            # Keep the user's chosen window dimensions.
            self.rename_table.setMaximumHeight(16777215)
            self.rename_table.setSizePolicy(
                QSizePolicy.Expanding,
                QSizePolicy.Expanding,
            )
            self.rename_view.layout().setStretchFactor(
                self.rename_table, 1
            )
            self.rename_view.summary.setSizePolicy(
                QSizePolicy.Preferred,
                QSizePolicy.Maximum,
            )
            self.set_preview_text('Preview changes: final paths are available in each row’s tooltip. Changed sources or destinations require a fresh review.')
        worker.deleteLater()

    def verify_rename_review(self):
        from kim_preview import approve_reviewed_subset

        if self.rename_approved is None or (
            self.rename_create.isChecked() and self.rename_destination.dirty
        ):
            raise ValueError('Review is incomplete.')
        policy, config = self.rename_request()
        return approve_reviewed_subset(self.rename_approved, 'rename', policy, config, self.files, ())

    def accept(self):
        if self.kind=='rename':
            if self.timer.isActive(): self.timer.stop(); self.start_rename_plan(); return
            if not self.apply.isEnabled(): return
            try:
                approved = self.verify_rename_review()
            except Exception as exc:
                self.set_preview_text(
                    str(exc) + ' Review the updated plan before applying.'
                )
                self.start_rename_plan()
                return

            from kim_preview import confirm_frozen_review, verify_plan

            def revalidate():
                current = self.verify_rename_review()

                if current != approved:
                    raise ValueError('The reviewed filenames changed.')

                verify_plan(approved)

            result = confirm_frozen_review(
                self, approved, 'Rename images', revalidate
            )

            if result == 131:
                return

            if result != QDialog.Accepted:
                return

            self.rename_approved = approved

            if self.rename_approved['policy'] == 'overwrite':
                from PySide6.QtWidgets import QMessageBox
                decision = QMessageBox.warning(
                    self,
                    'Confirm renaming originals',
                    'Rename the selected original files? '
                    'Their previous filenames will no longer exist.',
                    QMessageBox.Yes | QMessageBox.Cancel,
                    QMessageBox.Cancel,
                )
                if decision != QMessageBox.Yes:
                    return
        else: self.refresh()
        if self.apply.isEnabled(): super().accept()

    def done(self, result):
        self._thumbnail_shutdown = True

        for name in (
            "_compression_thumbnail_scheduler",
            "_resize_thumbnail_scheduler",
        ):
            scheduler = getattr(self, name, None)
            if scheduler is not None:
                scheduler.shutdown()

        super().done(result)



def _shared_transform_validate_destination(self):
    from kim_destination import validate_shared_directory

    if self.selected_policy() == 'overwrite':
        return '', None
    try:
        return validate_shared_directory(self.destination_entry.text().strip()), None
    except ValueError as error:
        return None, str(error)


def _shared_transform_update_output_controls(self):
    policy = self.selected_policy()
    is_create = policy == 'create'
    self.destination_entry.setVisible(is_create)
    self.browse_button.setVisible(is_create)

    resolved, dest_error = self.validate_destination()
    if not is_create:
        self.destination_label.setText(
            'Destination: Replace selected originals (confirmation required in Review Changes)'
        )
        self.destination_error.setText('')
        self.destination_error.setVisible(False)
    elif dest_error:
        self.destination_label.setText('Destination: Invalid shared directory')
        self.destination_error.setText(dest_error)
        self.destination_error.setVisible(True)
    else:
        self.destination_label.setText(
            'Destination: ' + (resolved or 'Beside each source')
        )
        self.destination_error.setText('')
        self.destination_error.setVisible(False)

    self.update_state()


class _TransformFilenameLabel(QLabel):
    """Display a filename without forcing the dialog wider."""

    def __init__(self, filename, parent=None):
        super().__init__(parent)
        self._filename = str(filename)
        self.setToolTip(self._filename)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setText(self._filename)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.setText(self.fontMetrics().elidedText(
            self._filename,
            Qt.ElideMiddle,
            max(0, self.contentsRect().width()),
        ))


class RotateBatchDialog(QDialog):
    """Review one independent rotation per image before publication."""

    CHOICES = (
        ('90° CCW', '270', 'object-rotate-left'),
        ('90° CW', '90', 'object-rotate-right'),
        ('180°', '180', 'object-flip-vertical'),
        ('Custom', 'custom', 'transform-rotate'),
        ('EXIF', 'EXIF', 'transform-rotate'),
        ('Skip', 'SKIP', 'process-stop'),
    )

    def __init__(self, files, preset, *, destination='', naming=None):
        super().__init__()
        from kim_transform import load_transform_affixes

        self.naming = dict(load_transform_affixes() if naming is None else naming)

        from kim_settings_file import read_workflow_planning_preferences

        self.collision_policy = (
            read_workflow_planning_preferences()["collision_policy"]
        )

        self.setWindowTitle('KIMng - Rotate images')
        self.resize(970, 630)
        self.setMinimumWidth(790)

        self.rows = []
        self.pending = []

        outer = QVBoxLayout(self)

        file_count = len(files)
        headline = QLabel(
            f"{file_count} selected {'image' if file_count == 1 else 'images'}. "
            'Choose a rotation for each image.'
        )
        outer.addWidget(headline)

        # Toolbar for assigning the same rotation to every image.
        toolbar = QHBoxLayout()
        toolbar.addWidget(QLabel('Apply to all:'))

        for caption, mode, icon_name in self.CHOICES:
            button = QPushButton(caption)
            icon = QIcon.fromTheme(icon_name)

            if not icon.isNull():
                button.setIcon(icon)

            button.clicked.connect(
                lambda _checked=False, value=mode:
                self.set_all(value)
            )
            toolbar.addWidget(button)

        toolbar.addStretch(1)
        outer.addLayout(toolbar)

        headers = QHBoxLayout()

        for text, width in (
            ('Source', 265),
            ('Rotation', 385),
            ('Result', 160),
        ):
            label = QLabel(text)
            label.setMinimumWidth(width)
            headers.addWidget(label)

        headers.addStretch(1)
        outer.addLayout(headers)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)

        container = QWidget()
        self.list_layout = QVBoxLayout(container)
        self.list_layout.setSpacing(5)
        self.list_layout.setContentsMargins(4, 4, 4, 4)

        scroll.setWidget(container)
        outer.addWidget(scroll, 1)

        for path in files:
            self.add_row(path, preset)

        self.list_layout.addStretch(1)

        self.status = QLabel('Loading source previews…')
        outer.addWidget(self.status)

        from PySide6.QtWidgets import QRadioButton

        policy_row = QHBoxLayout()
        policy_row.addWidget(QLabel('Save images:'))
        policy_row.addSpacing(8)
        self.policy_group = QButtonGroup(self)
        self.create_radio = QRadioButton('Create new files (originals untouched)')
        self.overwrite_radio = QRadioButton('Overwrite originals (confirmation required)')
        self.overwrite_radio.setEnabled(False)
        self.policy_group.addButton(self.create_radio)
        self.policy_group.addButton(self.overwrite_radio)
        self.create_radio.setChecked(True)
        policy_row.addWidget(self.create_radio)
        policy_row.addSpacing(16)
        policy_row.addWidget(self.overwrite_radio)
        policy_row.addStretch(1)
        outer.addLayout(policy_row)

        self.destination_label = QLabel('Destination: Beside each source')
        self.destination_label.setWordWrap(True)
        self.destination_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        outer.addWidget(self.destination_label)

        destination_row = QHBoxLayout()
        self.destination_entry = QLineEdit(self)
        self.destination_entry.setText(destination)
        self.destination_entry.setAccessibleName('Shared destination directory')
        self.browse_button = QPushButton('Change Destination…')
        destination_row.addWidget(self.destination_entry, 1)
        destination_row.addWidget(self.browse_button)
        outer.addLayout(destination_row)

        self.destination_error = QLabel('')
        self.destination_error.setWordWrap(True)
        self.destination_error.setVisible(False)
        outer.addWidget(self.destination_error)

        self.create_radio.toggled.connect(lambda _checked: self.update_output_controls())
        self.overwrite_radio.toggled.connect(lambda _checked: self.update_output_controls())
        self.destination_entry.textChanged.connect(lambda _text: self.update_output_controls())
        self.browse_button.clicked.connect(self.choose_destination)

        controls = QDialogButtonBox(
            QDialogButtonBox.Ok | QDialogButtonBox.Cancel
        )
        self.apply = controls.button(QDialogButtonBox.Ok)
        self.apply.setText('Review Changes…')
        style_button_box(controls, workflow_colors=True)
        self.apply.setEnabled(False)

        controls.accepted.connect(self.accept)
        controls.rejected.connect(self.reject)

        outer.addWidget(controls)

        # Process one thumbnail per event-loop turn, keeping the
        # dialog responsive while reviewing a larger selection.
        self.pending = list(self.rows)
        self.update_output_controls()
        from kim_review_ui import remember_dialog_size
        remember_dialog_size(
            self, 'RotateSettingsV2', QSize(970, 630)
        )

        QTimer.singleShot(0, self.load_next)

    def add_row(self, path, preset):
        frame = QFrame()
        frame.setFrameShape(QFrame.StyledPanel)

        line = QHBoxLayout(frame)
        line.setContentsMargins(6, 6, 6, 6)
        line.setSpacing(7)

        original = QLabel('Loading…')
        result = QLabel('Loading…')

        for label in (original, result):
            label.setFixedSize(145, 112)
            label.setAlignment(Qt.AlignCenter)
            label.setWordWrap(True)

        name = _TransformFilenameLabel(Path(path).name)
        name.setToolTip(path)
        name.setWordWrap(True)
        name.setMaximumWidth(125)
        name.setMinimumWidth(110)

        left = QHBoxLayout()
        left.addWidget(original)
        left.addWidget(name, 1)
        line.addLayout(left, 3)

        center = QVBoxLayout()
        buttons = QGridLayout()
        button_group = QButtonGroup(self)

        row = {
            'path': path,
            'mode': preset,
            'method': 'reencode',
            'original': original,
            'result': result,
            'source': None,
            'oriented': None,
            'stamp': None,
            'error': None,
            'result_error': None,
            'controls': {},
            'custom': None,
        }

        for index, (caption, mode, icon_name) in enumerate(self.CHOICES):
            button = QPushButton(caption)
            button.setCheckable(True)
            button.setMinimumHeight(29)
            button.setToolTip(caption)

            icon = QIcon.fromTheme(icon_name)

            if not icon.isNull():
                button.setIcon(icon)

            button_group.addButton(button)
            row['controls'][mode] = button

            button.clicked.connect(
                lambda _checked=False, current=row, value=mode:
                self.set_mode(current, value)
            )

            buttons.addWidget(button, index // 3, index % 3)

        center.addLayout(buttons)

        degrees = QDoubleSpinBox()
        degrees.setDecimals(3)
        degrees.setRange(-360, 360)
        degrees.setSuffix('°')
        degrees.setValue(90)
        degrees.setSingleStep(1)

        degrees.valueChanged.connect(
            lambda _value, current=row:
            self.update_result(current)
        )

        center.addWidget(degrees, 0, Qt.AlignLeft)
        row['custom'] = degrees

        line.addLayout(center, 5)
        result_column=QVBoxLayout()
        result_column.addWidget(result, 0, Qt.AlignHCenter)
        row['caption']=QLabel('')
        row['caption'].setAlignment(Qt.AlignCenter)
        result_column.addWidget(row['caption'])
        row['method_label']=QLabel('')
        row['method_label'].setAlignment(Qt.AlignCenter)
        row['method_label'].setWordWrap(True)
        row['method_label'].setTextFormat(Qt.PlainText)
        result_column.addWidget(row['method_label'])
        row['method_label'].hide()
        line.addLayout(result_column,2)

        self.list_layout.addWidget(frame)
        self.rows.append(row)

        self.set_mode(row, preset)

    def set_all(self, mode):
        for row in self.rows:
            self.set_mode(row, mode)

    def set_mode(self, row, mode):
        row['mode'] = mode

        for key, button in row['controls'].items():
            button.setChecked(key == mode)

        row['custom'].setVisible(mode == 'custom')
        self.update_result(row)

    def selected_angle(self, row):
        value=(
            f"{row['custom'].value():g}"
            if row['mode']=='custom'
            else row['mode']
        )

        if value not in ('SKIP','EXIF') and float(value)%360==0:
            return 'SKIP'

        return value

    def planned_angles(self):
        return [
            self.selected_angle(row)
            for row in self.rows
        ]

    def planned_methods(self):
        return [
            row.get('method', 'reencode')
            for row in self.rows
        ]

    def load_next(self):
        if not self.pending:
            self.update_state()
            return

        row = self.pending.pop(0)
        row['inspected'] = True

        try:
            from kim_photo_selection import read_thumbnail

            source, stamp = read_thumbnail(
                row['path'],
                QSize(150, 112),
                auto_orient=False
            )

            if source.isNull():
                raise ValueError(
                    'No supported source thumbnail decoder'
                )

            row['source'] = source
            row['stamp'] = stamp
            row['orig_dims'] = self._read_image_dimensions(row['path'])

            self.display_image(
                row['original'],
                source
            )

        except Exception as exc:
            row['error'] = str(exc)
            row['orig_dims'] = self._read_image_dimensions(row['path'])
            row['original'].setText(
                'Preview unavailable'
            )
            row['original'].setToolTip(str(exc))
            row['result'].setText(
                'Preview unavailable'
            )
            row['result'].setToolTip(str(exc))

        self.update_result(row)

        if self.pending:
            QTimer.singleShot(0, self.load_next)

    @staticmethod
    def _read_image_dimensions(path):
        import os
        from PySide6.QtCore import QBuffer, QByteArray, QIODevice
        from PySide6.QtGui import QImageReader
        from kim_jpeg_lossless import inspect_jpeg_header
        from kim_preview import inspection_path

        try:
            hdr = inspect_jpeg_header(str(path))
            if hdr is not None:
                return (hdr.width, hdr.height)
            with inspection_path(str(path)) as (_opened, fd):
                data = os.read(fd, 262144)
            ba = QByteArray(data)
            buf = QBuffer(ba)
            buf.open(QIODevice.ReadOnly)
            reader = QImageReader(buf)
            size = reader.size()
            buf.close()
            if size.isValid() and size.width() > 0 and size.height() > 0:
                return (size.width(), size.height())
        except Exception:
            pass
        return None

    @staticmethod
    def _describe_rotation(mode, angle):
        if angle == 'SKIP':
            return 'No change (0°)' if mode == 'custom' else 'Skipped'
        if mode == 'EXIF' or angle == 'EXIF':
            return 'Auto-rotate using EXIF orientation'
        val = str(angle).strip()
        if val in ('90', '+90', '-270'):
            return 'Rotate 90° clockwise'
        if val in ('270', '+270', '-90'):
            return 'Rotate 90° counterclockwise'
        if val in ('180', '+180', '-180'):
            return 'Rotate 180°'
        try:
            deg = float(val)
            if deg < 0:
                return f'Rotate {abs(deg):g}° counterclockwise'
            return f'Rotate {deg:g}° clockwise'
        except ValueError:
            return f'Rotate {val}°'

    @staticmethod
    def _planned_dimensions(orig_dims, angle, loss_plan=None):
        if loss_plan is not None and loss_plan.target_width > 0 and loss_plan.target_height > 0:
            return (loss_plan.target_width, loss_plan.target_height)
        if not orig_dims:
            return None
        w, h = orig_dims
        if angle in ('SKIP', 'EXIF'):
            return (w, h)
        val = str(angle).strip()
        if val in ('90', '+90', '-90', '270', '+270', '-270'):
            return (h, w)
        if val in ('180', '+180', '-180'):
            return (w, h)
        try:
            from PySide6.QtCore import QRectF

            rect = QTransform().rotate(float(val)).mapRect(QRectF(0, 0, w, h))
            return (max(1, int(round(rect.width()))), max(1, int(round(rect.height()))))
        except ValueError:
            return (w, h)

    @staticmethod
    def display_image(label, image):
        if image is None or image.isNull():
            return
        pixmap = QPixmap.fromImage(image)
        if pixmap.isNull() or label.size().isEmpty():
            return

        label.setPixmap(
            pixmap.scaled(
                label.size(),
                Qt.KeepAspectRatio,
                Qt.SmoothTransformation
            )
        )

    def update_result(self, row):
        if not row.get('inspected'):
            self.update_state()
            return

        row['result_error'] = None
        mode = row['mode']
        angle = self.selected_angle(row)
        rotation_text = self._describe_rotation(mode, angle)
        row['caption'].setText({
            '90': '90° CW',
            '270': '90° CCW',
            '-90': '90° CCW',
            '180': '180°',
            'EXIF': 'EXIF',
            'SKIP': 'Skip',
        }.get(str(angle), rotation_text))

        if row['source'] is not None and not row['error']:
            try:
                if mode == 'EXIF':
                    if row['oriented'] is None:
                        from kim_photo_selection import read_thumbnail

                        oriented, stamp = read_thumbnail(
                            row['path'],
                            QSize(150, 112),
                            auto_orient=True
                        )

                        if stamp != row['stamp'] or oriented.isNull():
                            raise ValueError(
                                'Image changed or EXIF preview unavailable'
                            )

                        row['oriented'] = oriented

                    output = row['oriented']

                elif angle == 'SKIP':
                    output = row['source']

                else:
                    output = row['source'].transformed(
                        QTransform().rotate(float(angle)),
                        Qt.SmoothTransformation
                    )

                self.display_image(
                    row['result'],
                    output
                )
                row['output_image'] = output
            except Exception as exc:
                row['result_error'] = str(exc)
                row['result'].clear()
                row['result'].setText('Preview unavailable')
                row['result'].setToolTip(str(exc))

        try:
            if angle == 'SKIP':
                row['loss_plan'] = None
                row['loss_plan_key'] = None
                row['method'] = 'reencode'
                row['method_summary'] = ''
                row['method_reason'] = ''
                row['method_label'].setText('')
                row['method_label'].setToolTip('')
                row['method_label'].hide()
                row['result'].setToolTip('No change')
            else:
                import os
                from kim_jpeg_lossless import plan_lossless_transform
                from kim_process import source_token

                before_token = tuple(source_token(os.lstat(row['path'])))
                plan = plan_lossless_transform(
                    row['path'],
                    '-auto-orient' if mode == 'EXIF' else '-rotate',
                    '' if mode == 'EXIF' else angle,
                )
                after_token = tuple(source_token(os.lstat(row['path'])))
                if before_token == after_token:
                    row['loss_plan'] = plan
                    row['loss_plan_key'] = (after_token, angle)
                else:
                    row['loss_plan'] = None
                    row['loss_plan_key'] = None
                row['method'] = plan.method
                row['method_summary'] = plan.summary
                row['method_reason'] = plan.reason
                row['method_label'].setText(
                    'Blocked' if plan.method == 'blocked' else ''
                )
                row['method_label'].setVisible(
                    plan.method == 'blocked'
                )
                row['method_label'].setToolTip(plan.reason or plan.summary)
                tip = f'{rotation_text} — {plan.summary}'
                if plan.reason:
                    tip += f': {plan.reason}'
                if not row['result_error']:
                    row['result'].setToolTip(tip)

        except Exception as exc:
            row['loss_plan'] = None
            row['loss_plan_key'] = None
            row['method'] = 'blocked'
            row['method_summary'] = 'Blocked'
            row['method_reason'] = str(exc)
            row['method_label'].setText('Blocked')
            row['method_label'].setVisible(True)
            row['method_label'].setToolTip(str(exc))

        self.update_state()

    def selected_policy(self):
        return 'overwrite' if self.overwrite_radio.isChecked() else 'create'

    validate_destination = _shared_transform_validate_destination

    def selected_destination(self):
        resolved, _err = self.validate_destination()
        return resolved or ''

    def choose_destination(self):
        import os

        typed = self.destination_entry.text().strip()
        initial = (
            typed if typed and os.path.isdir(typed)
            else os.path.dirname(self.rows[0]['path']) if self.rows else ''
        )
        selected = QFileDialog.getExistingDirectory(
            self,
            'Choose rotation destination',
            initial,
        )
        if selected:
            self.destination_entry.setText(selected)
            self.update_output_controls()

    update_output_controls = _shared_transform_update_output_controls

    def build_review_plan(self):
        import os
        from kim_jpeg_lossless import plan_lossless_transform, verify_rotate_plan
        from kim_preview import absolute, allocate_derivative, base_entry, finish_entry
        from kim_destination import CollisionSkippedError, CollisionBlockedError

        policy = self.selected_policy()
        directory, dest_error = self.validate_destination()
        if dest_error:
            return None, [], [dest_error]

        selected = {absolute(row['path']) for row in self.rows}
        reserved = set()
        seen = set()
        entries = []
        excluded_entries = []
        review_rows = []
        errors = []
        collision_blocked = False

        for row in self.rows:
            angle = self.selected_angle(row)
            if angle == 'SKIP':
                excluded_entries.append({
                    'source': row['path'],
                    'status': 'skip',
                    'reason': 'Skipped by user',
                })
                continue

            source = row['path']
            rotation_label = self._describe_rotation(row['mode'], angle)
            loss_plan = None
            target = None
            row_error = None
            collision_skip = None

            try:
                entry = base_entry(source, preserve_alias=(policy == 'create'))
                entry['atime_ns'] = os.lstat(entry['source']).st_atime_ns
                source_identity = tuple(entry['identity'][:2])
                if source_identity in seen:
                    raise ValueError('Repeated source identity')
                seen.add(source_identity)

                cached_plan = row.get('loss_plan')
                if (
                    cached_plan is not None
                    and row.get('loss_plan_key') == (tuple(entry['identity'][:5]), angle)
                ):
                    loss_plan = cached_plan
                else:
                    loss_plan = plan_lossless_transform(
                        entry['source'],
                        '-auto-orient' if angle == 'EXIF' else '-rotate',
                        '' if angle == 'EXIF' else angle,
                    )

                if loss_plan.method == 'blocked' or loss_plan.preservation_class == 'Blocked':
                    raise ValueError(loss_plan.blocked_reason or loss_plan.reason or 'Auxiliary content cannot be safely preserved')

                if policy == 'overwrite':
                    target = entry['source']
                else:
                    from kim_transform import transform_filename_seed

                    action = 'EXIF' if angle == 'EXIF' else 'rotate'
                    dest_dir = directory or os.path.dirname(entry['source'])
                    proposed = os.path.join(
                        dest_dir,
                        transform_filename_seed(entry['source'], action, self.naming),
                    )
                    target, _ = allocate_derivative(
                        entry['source'],
                        os.path.basename(proposed),
                        os.path.dirname(proposed),
                        reserved,
                        collision_policy=self.collision_policy,
                    )
                    if absolute(target) in selected:
                        raise ValueError('Output aliases a selected source')

                entry['angle'] = angle
                entry['method'] = loss_plan.method
                entry['method_summary'] = loss_plan.summary
                entry['method_reason'] = loss_plan.reason
                entry['exif_orientation'] = loss_plan.exif_orientation
                entry['preservation_class'] = loss_plan.preservation_class
                if loss_plan.warnings:
                    entry['warnings'] = list(loss_plan.warnings)
                if loss_plan.preservation is not None:
                    entry['preservation'] = loss_plan.preservation
                finish_entry(entry, target, policy)
                entries.append(entry)
            except CollisionSkippedError as exc:
                collision_skip = str(exc)
                target = None

                excluded_entries.append({
                    'source': entry['source'],
                    'identity': entry['identity'],
                    'status': 'skip',
                    'reason': collision_skip,
                    'collision_skip': True,
                })

            except CollisionBlockedError as exc:
                collision_blocked = True
                row_error = str(exc)
                errors.append(f'{os.path.basename(source)}: {exc}')

            except Exception as exc:
                row_error = str(exc)
                errors.append(f'{os.path.basename(source)}: {exc}')

            orig_dims = row.get('orig_dims')
            if orig_dims is None and loss_plan and loss_plan.raw_width > 0 and loss_plan.raw_height > 0:
                orig_dims = (loss_plan.raw_width, loss_plan.raw_height)
            result_dims = self._planned_dimensions(orig_dims, angle, loss_plan)

            review_rows.append({
                'source': source,
                'original': row.get('source'),
                'result': (
                    None if collision_skip else row.get('output_image')
                ),
                'orig_dims': orig_dims,
                'result_dims': result_dims,
                'angle': angle,
                'rotation_label': rotation_label,
                'method': loss_plan.method if loss_plan else row.get('method', 'reencode'),
                'method_summary': loss_plan.summary if loss_plan else row.get('method_summary', 'JPEG re-encoding'),
                'method_reason': loss_plan.reason if loss_plan else row.get('method_reason', ''),
                'preservation_class': (
                    'Blocked' if row_error
                    else (loss_plan.preservation_class if loss_plan else 'Ready')
                ),
                'warnings': list(loss_plan.warnings) if loss_plan and not row_error else [],
                'target': target,
                'policy': policy,
                'error': row_error,
                'collision_skip': collision_skip,
            })

        if not entries or collision_blocked:
            return None, review_rows, errors

        plan = {
            'operation': 'rotate-batch',
            'policy': policy,
            'total': len(entries),
            'config': {'destination': directory or ''},
            'entries': entries,
            'excluded_entries': excluded_entries,
        }
        try:
            verify_rotate_plan(plan)
        except Exception as exc:
            errors.append(str(exc))
            return None, review_rows, errors

        return plan, review_rows, errors

    def update_state(self):
        if not hasattr(self, 'apply'):
            return

        _resolved, dest_error = self.validate_destination()

        if self.pending:
            completed = len(self.rows) - len(self.pending)
            self.apply.setEnabled(False)
            self.status.setText(
                f'Inspecting images: {completed} of {len(self.rows)}'
                + (' — invalid destination' if dest_error else '')
            )
            return

        active = [
            row for row in self.rows
            if self.selected_angle(row) != 'SKIP'
        ]
        skipped_count = len(self.rows) - len(active)
        blocked_rows = [
            row for row in active
            if row.get('method') == 'blocked'
        ]
        ready_rows = [
            row for row in active
            if row.get('method') != 'blocked'
        ]
        preview_failed = [
            row for row in ready_rows
            if row['error'] or row['result_error']
        ]

        self.apply.setEnabled(
            bool(ready_rows)
            and dest_error is None
        )

        parts = [f'{len(ready_rows)} Ready']
        if skipped_count:
            parts.append(f'{skipped_count} Skipped')
        if blocked_rows:
            parts.append(f'{len(blocked_rows)} Blocked')
        summary = '; '.join(parts) + '.'
        if preview_failed:
            noun = 'preview' if len(preview_failed) == 1 else 'previews'
            summary += f' {len(preview_failed)} {noun} unavailable.'
        if dest_error:
            summary += ' Invalid destination.'
        self.status.setText(summary)

    def accept(self):
        from kim_preview import identity

        for row in self.rows:
            if self.selected_angle(row) != 'SKIP' and row['source'] is not None and not row['error']:
                try:
                    if identity(row['path']) != row['stamp']:
                        raise ValueError('Image changed since preview')
                except Exception as exc:
                    row['result_error'] = str(exc)
                    row['result'].setToolTip(str(exc))

        self.update_state()

        if self.apply.isEnabled():
            super().accept()


class RotateReviewDialog(QDialog):
    """Mandatory native Review Changes dialog before executing transforms."""

    def __init__(
        self,
        parent,
        plan,
        review_rows,
        errors,
        *,
        window_title=None,
        heading_verb='to rotate',
        action_field_label='Action',
        plan_verifier=None,
    ):
        import os

        from kim_review_ui import (
            ImageReviewComparison,
            configure_persistent_review,
            fit_transform_review_rows,
        )

        super().__init__(parent)

        self.plan = plan
        self.review_rows = list(review_rows)
        self.errors = list(errors)
        self.plan_verifier = plan_verifier

        self.policy = (
            plan['policy'] if plan
            else (
                review_rows[0]['policy']
                if review_rows else 'create'
            )
        )

        self.destination = (
            plan.get('config', {}).get('destination', '')
            if plan
            else (
                parent.selected_destination()
                if parent is not None
                and hasattr(parent, 'selected_destination')
                else ''
            )
        )

        self.requested_destination = None
        self.destination_dirty = False

        title = window_title or review_title('Rotate')
        self.setWindowTitle(title)

        settings_name = (
            'FlipReviewSharedV2'
            if 'flip' in title.lower()
            else 'RotateReviewSharedV2'
        )

        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 10, 12, 10)
        outer.setSpacing(8)

        count = len(self.review_rows)

        heading = QLabel(
            f'{count} image{"s" if count != 1 else ""} '
            + heading_verb
        )
        heading.setWordWrap(True)
        outer.addWidget(heading)

        if self.policy == 'overwrite':
            warning = QLabel(
                'Selected originals will be overwritten '
                'without backups. This cannot be undone.'
            )
            warning.setWordWrap(True)
            outer.addWidget(warning)

        table = QTableWidget(count, 5)

        table.setHorizontalHeaderLabels([
            'Original', 'Planned', action_field_label,
            'Method', 'Status',
        ])

        configure_persistent_review(
            self,
            table,
            settings_name,
            [280, 280, 125, 110, 95],
            compact_columns=(2, 3, 4),
            default_size=(1050, 650),
        )

        from kim_review_classification import BLOCKED, FULL, PARTIAL

        self.table = table
        self.row_widgets = []

        ready_count = 0
        partial_count = 0
        blocked_count = 0
        skipped_count = 0

        method_labels = {
            'lossless': 'Lossless',
            'preserved': 'Preserved',
            'reencode': 'Re-encode',
            'blocked': 'Blocked',
        }

        for row, item in enumerate(self.review_rows):
            error = item.get('error')
            item_warnings = list(item.get('warnings') or ())
            if error:
                status = BLOCKED
                blocked_count += 1
            elif item.get('collision_skip'):
                status = 'Skipped'
                skipped_count += 1
            elif item.get('preservation_class') == PARTIAL or item_warnings:
                status = PARTIAL
                partial_count += 1
            else:
                status = FULL
                ready_count += 1

            raw_method = item.get('method', '')
            method_display = (
                'Not applied'
                if item.get('collision_skip')
                else method_labels.get(
                    raw_method,
                    item.get('method_summary') or raw_method or 'Unavailable',
                )
            )

            values = (
                Path(item['source']).name,
                (
                    Path(item['target']).name
                    if item.get('target') and not error
                    else 'No output'
                ),
                item.get('rotation_label', ''),
                method_display,
                status,
            )

            tooltip = '\n'.join(filter(None, (
                item['source'],
                item.get('target', ''),
                item.get('method_summary', ''),
                item.get('method_reason', ''),
                *item_warnings,
                item.get('collision_skip') or '',
                error or '',
            )))

            for column, value in enumerate(values):
                cell = QTableWidgetItem(value)
                cell.setToolTip(tooltip)

                if column in (2, 3, 4):
                    cell.setTextAlignment(Qt.AlignCenter)

                table.setItem(row, column, cell)

        table._adaptive_columns.fit()
        outer.addWidget(table)
        fit_transform_review_rows(table)

        QTimer.singleShot(
            0, lambda: fit_transform_review_rows(table)
        )

        actionable_count = ready_count + partial_count
        parts = []
        if ready_count:
            parts.append(f'{ready_count} Ready')
        if partial_count:
            parts.append(f'{partial_count} Partial')
        if skipped_count:
            parts.append(f'{skipped_count} Skipped')
        if blocked_count:
            parts.append(f'{blocked_count} Blocked')
        if not parts:
            parts.append('0 Ready')

        summary_line = '; '.join(parts) + '.'
        if blocked_count and actionable_count and self.plan is not None:
            summary_line += ' Only Ready and Partial images will be processed.'

        counts = QLabel(summary_line)
        counts.setWordWrap(True)
        outer.addWidget(counts)

        details_button = QPushButton('Show details')
        details_button.setAutoDefault(False)
        outer.addWidget(details_button, 0, Qt.AlignLeft)

        from PySide6.QtWidgets import QPlainTextEdit

        details = QPlainTextEdit()
        details.setReadOnly(True)

        metrics = details.fontMetrics()

        details.setMinimumHeight(
            metrics.lineSpacing() * 3 + 16
        )
        details.setMaximumHeight(
            metrics.lineSpacing() * 7 + 24
        )
        details.hide()

        outer.addWidget(details)

        comparison = ImageReviewComparison(self)
        outer.addWidget(comparison, 1)

        self.comparison = comparison
        self.details = details

        def toggle_details():
            visible = not details.isVisible()
            details.setVisible(visible)
            details_button.setText(
                'Hide details' if visible
                else 'Show details'
            )

        details_button.clicked.connect(toggle_details)

        from kim_review_ui import TransformReviewPreview

        self.review_preview = TransformReviewPreview(
            self, comparison, self.plan
        )

        def select_image():
            row = table.currentRow()

            if not 0 <= row < len(self.review_rows):
                self.review_preview.clear()
                details.clear()
                return

            item = self.review_rows[row]

            if item.get('collision_skip'):
                self.review_preview.clear()
            else:
                self.review_preview.request(item)

            item_warnings = list(item.get('warnings') or ())
            detail_lines = [
                'Source: ' + item['source'],
                (
                    'Output: ' + item['target']
                    if item.get('target') and not item.get('error')
                    else 'No output'
                ),
                'Action: ' + item.get('rotation_label', ''),
                'Status: ' + (
                    BLOCKED if item.get('error')
                    else 'Skipped' if item.get('collision_skip')
                    else (PARTIAL if (item.get('preservation_class') == PARTIAL or item_warnings) else FULL)
                ),
                'Method: ' + (
                    'Not applied' if item.get('collision_skip')
                    else item.get('method_summary', '')
                ),
            ]
            if item.get('collision_skip'):
                detail_lines.append(item['collision_skip'])
            elif item_warnings:
                detail_lines.extend('Notice: ' + w for w in item_warnings)
            elif item.get('method_reason'):
                detail_lines.append(item['method_reason'])
            if item.get('error'):
                detail_lines.append('Blocked: ' + item['error'])
            details.setPlainText('\n'.join(filter(None, detail_lines)))

        table.itemSelectionChanged.connect(select_image)

        if count:
            table.selectRow(0)

        if self.policy == 'overwrite':
            destination_text = (
                'Destination: Replace selected originals'
            )
        elif self.destination:
            destination_text = (
                'Destination: ' + self.destination
            )
        else:
            destination_text = 'Destination: Beside each source'

        self.destination_label = QLabel(destination_text)

        self.destination_label.setTextFormat(Qt.PlainText)
        self.destination_label.setWordWrap(True)
        self.destination_label.setTextInteractionFlags(
            Qt.TextSelectableByMouse
        )

        if self.policy == 'create':
            from kim_review_ui import DestinationControls

            initial_folder = (
                str(Path(self.review_rows[0]['source']).parent)
                if self.review_rows else str(Path.home())
            )

            self.destination_controls = DestinationControls(
                self.destination,
                initial_folder,
                'Choose output destination',
                parent=self,
            )

            self.destination_controls.edited.connect(
                self.invalidate_destination
            )

            self.destination_controls.submitted.connect(
                self.submit_destination
            )

            self.destination_controls.entry.editingFinished.connect(
                self.destination_controls.submit
            )

            outer.addWidget(self.destination_controls)
        else:
            self.destination_controls = None
            outer.addWidget(self.destination_label)

        # Keep the established verifier's diagnostic target.
        self.summary = QLabel()
        self.summary.setWordWrap(True)

        if self.errors:
            self.summary.setText(
                '\n'.join(self.errors[:4])
            )
        elif partial_count:
            self.summary.hide()
        else:
            self.summary.hide()

        outer.addWidget(self.summary)

        buttons = QHBoxLayout()

        self.apply_button, _, self.back_button = review_buttons(
            buttons,
            self.approve_changes,
            self.reject,
            back=lambda: self.done(131),
        )

        self.apply_button.setEnabled(
            self.plan is not None
            and actionable_count > 0
        )

        outer.addLayout(buttons)


    def invalidate_destination(self):
        self.destination_dirty = True

        if hasattr(self, 'apply_button'):
            self.apply_button.setEnabled(False)

    def submit_destination(self, directory):
        if self.requested_destination is not None:
            return

        if directory == self.destination:
            self.destination_dirty = False
            self.destination_controls.set_current(directory)

            self.apply_button.setEnabled(
                self.plan is not None
                and bool(self.plan.get('entries'))
            )
            return

        self.destination_dirty = True
        self.apply_button.setEnabled(False)
        self.requested_destination = directory

        # End this review before constructing its replacement.
        # Its old plan and preview worker cannot authorize output.
        self.done(132)

    def approve_changes(self):
        from PySide6.QtWidgets import QMessageBox
        from kim_jpeg_lossless import verify_rotate_plan

        if self.destination_dirty:
            self.apply_button.setEnabled(False)
            return

        if self.plan is None:
            self.apply_button.setEnabled(False)
            return

        verifier = self.plan_verifier or verify_rotate_plan
        try:
            verifier(self.plan)
        except Exception as exc:
            self.apply_button.setEnabled(False)
            self.summary.setText(f'Approved plan is no longer valid: {exc}. Go Back and review again.')
            self.summary.setVisible(True)
            return

        if self.policy == 'overwrite':
            confirmation = QMessageBox.warning(
                self,
                'Confirm overwriting originals',
                'Replace the selected original images?\n\n'
                'This operation cannot be undone. '
                'No backup copies will be created.',
                QMessageBox.Yes | QMessageBox.Cancel,
                QMessageBox.Cancel,
            )
            if confirmation != QMessageBox.Yes:
                return

        self.accept()


def _capture_transform_request(dialog, operation):
    """Capture accepted settings independently of the review plan."""
    from kim_preview import logical_absolute

    directory, error = dialog.validate_destination()
    if error:
        raise ValueError(error)

    if dialog.selected_policy() != 'create':
        raise ValueError('Only create-only image transformations are authorized.')

    selections = {}

    for row in dialog.rows:
        source = logical_absolute(row['path'])
        action = (
            dialog.selected_angle(row)
            if operation == 'rotate-batch'
            else row['mode']
        )

        if source in selections:
            raise ValueError('Repeated transformation source.')

        selections[source] = {
            'action': action,
            'method': None if action == 'SKIP' else row.get('method'),
        }

    config = {'destination': directory or ''}

    if operation == 'transform':
        config['flip'] = dialog.preset

    return {
        'operation': operation,
        'policy': 'create',
        'sources': list(selections),
        'config': config,
        'destination': directory or '',
        'selections': selections,
        'collision_policy': dialog.collision_policy,
    }


def _bind_transform_outputs(request, plan):
    """Freeze the filenames displayed by the subsequent mandatory review."""
    if plan is None:
        return

    from kim_preview import logical_absolute

    request['reviewed_targets'] = {
        logical_absolute(entry['source']): entry['target']
        for entry in plan['entries']
    }

    request['reviewed_collision_skips'] = {
        logical_absolute(entry['source']): entry['identity']
        for entry in plan.get('excluded_entries', ())
        if entry.get('collision_skip') is True
    }


def _review_transform_configuration(
    dialog, operation, *, verifier, review_options=None
):
    """Review an accepted transformation configuration.

    Destination changes invalidate the old plan and rebuild
    both the authoritative request and the displayed review.
    """
    from kim_image_encoding import verify_image_approval_against_request

    options = dict(review_options or {})

    while True:
        request = _capture_transform_request(
            dialog, operation
        )

        plan, review_rows, errors = dialog.build_review_plan()

        _bind_transform_outputs(request, plan)

        review = RotateReviewDialog(
            dialog,
            plan,
            review_rows,
            errors,
            **options,
        )

        review_rc = review.exec()

        if review_rc == 132:
            selected = review.requested_destination

            if selected is None:
                raise ValueError(
                    'Missing requested transformation destination.'
                )

            dialog.destination_entry.setText(selected)
            dialog.update_output_controls()

            # The next iteration produces a new plan.
            # No approval from the previous review survives.
            continue

        if review_rc == 131:
            return None

        if review_rc != QDialog.Accepted:
            return {'status': 'cancelled'}

        verifier(plan)

        verify_image_approval_against_request(
            plan, request
        )

        return {
            'status': 'approved',
            'plan': plan,
            'request': request,
        }


def run_rotate_batch_workflow(preset, files, *, destination='', naming=None):
    """Run native Rotate configuration -> mandatory Review Changes -> approved plan."""
    from kim_jpeg_lossless import verify_rotate_plan

    dialog = RotateBatchDialog(
        files, preset, destination=destination, naming=naming
    )
    while True:
        if dialog.exec() != QDialog.Accepted:
            return {'status': 'cancelled'}

        outcome = _review_transform_configuration(
            dialog,
            'rotate-batch',
            verifier=verify_rotate_plan,
        )

        if outcome is None:
            continue

        return outcome


class FlipBatchDialog(QDialog):
    """Native Flip and Flop configuration aligned with RotateBatchDialog."""

    CHOICES = (
        ('Flip', 'flip', 'object-flip-vertical', 'Flip vertically (top to bottom)'),
        ('Flop', 'flop', 'object-flip-horizontal', 'Flop horizontally (left to right)'),
        ('Skip', 'SKIP', 'process-stop', 'Skip this image'),
    )

    def __init__(self, files, preset, candidates=None, *, destination='', naming=None):
        super().__init__()
        from kim_transform import load_transform_affixes

        self.naming = dict(load_transform_affixes() if naming is None else naming)

        from kim_settings_file import read_workflow_planning_preferences

        self.collision_policy = (
            read_workflow_planning_preferences()["collision_policy"]
        )
        if preset not in ('flip', 'flop') or not files:
            raise ValueError('Invalid Flip and Flop configuration selection')

        self.preset = preset
        self.candidates = dict(candidates or {})
        self.setWindowTitle('KIMng - Flip and Flop')
        self.resize(930, 610)
        self.setMinimumWidth(760)

        self.rows = []
        self.pending = []

        outer = QVBoxLayout(self)

        file_count = len(files)
        headline = QLabel(
            f"{file_count} selected {'image' if file_count == 1 else 'images'}. "
            'Choose a transformation for each image.'
        )
        outer.addWidget(headline)

        if len(files) > 1:
            toolbar = QHBoxLayout()
            toolbar.addWidget(QLabel('Apply to all:'))
            for caption, mode, icon_name, tooltip in self.CHOICES:
                button = QPushButton(caption)
                button.setToolTip(tooltip)
                icon = QIcon.fromTheme(icon_name)
                if not icon.isNull():
                    button.setIcon(icon)
                button.clicked.connect(
                    lambda _checked=False, value=mode: self.set_all(value)
                )
                toolbar.addWidget(button)
            toolbar.addStretch(1)
            outer.addLayout(toolbar)

        headers = QHBoxLayout()
        for text, width in (
            ('Source', 265),
            ('Transformation', 340),
            ('Result', 160),
        ):
            label = QLabel(text)
            label.setMinimumWidth(width)
            headers.addWidget(label)
        headers.addStretch(1)
        outer.addLayout(headers)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        container = QWidget()
        self.list_layout = QVBoxLayout(container)
        self.list_layout.setSpacing(5)
        self.list_layout.setContentsMargins(4, 4, 4, 4)
        scroll.setWidget(container)
        outer.addWidget(scroll, 1)

        for path in files:
            self.add_row(path, preset)

        self.list_layout.addStretch(1)

        self.status = QLabel('Loading source previews…')
        outer.addWidget(self.status)

        from PySide6.QtWidgets import QRadioButton

        policy_row = QHBoxLayout()
        policy_row.addWidget(QLabel('Save images:'))
        policy_row.addSpacing(8)
        self.policy_group = QButtonGroup(self)
        self.create_radio = QRadioButton('Create new files (originals untouched)')
        self.overwrite_radio = QRadioButton('Overwrite originals (confirmation required)')
        self.overwrite_radio.setEnabled(False)
        self.policy_group.addButton(self.create_radio)
        self.policy_group.addButton(self.overwrite_radio)
        self.create_radio.setChecked(True)
        policy_row.addWidget(self.create_radio)
        policy_row.addSpacing(16)
        policy_row.addWidget(self.overwrite_radio)
        policy_row.addStretch(1)
        outer.addLayout(policy_row)

        self.destination_label = QLabel('Destination: Beside each source')
        self.destination_label.setWordWrap(True)
        self.destination_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        outer.addWidget(self.destination_label)

        destination_row = QHBoxLayout()
        self.destination_entry = QLineEdit(self)
        self.destination_entry.setText(destination)
        self.destination_entry.setAccessibleName('Shared destination directory')
        self.browse_button = QPushButton('Change Destination…')
        destination_row.addWidget(self.destination_entry, 1)
        destination_row.addWidget(self.browse_button)
        outer.addLayout(destination_row)

        self.destination_error = QLabel('')
        self.destination_error.setWordWrap(True)
        self.destination_error.setVisible(False)
        outer.addWidget(self.destination_error)

        self.create_radio.toggled.connect(lambda _checked: self.update_output_controls())
        self.overwrite_radio.toggled.connect(lambda _checked: self.update_output_controls())
        self.destination_entry.textChanged.connect(lambda _text: self.update_output_controls())
        self.browse_button.clicked.connect(self.choose_destination)

        controls = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.apply = controls.button(QDialogButtonBox.Ok)
        self.apply.setText('Review Changes…')
        style_button_box(controls, workflow_colors=True)
        self.apply.setEnabled(False)

        controls.accepted.connect(self.accept)
        controls.rejected.connect(self.reject)
        outer.addWidget(controls)

        self.pending = list(self.rows)
        self.update_output_controls()
        from kim_review_ui import remember_dialog_size
        remember_dialog_size(
            self, 'FlipSettingsV2', QSize(970, 630)
        )

        QTimer.singleShot(0, self.load_next)

    @staticmethod
    def _describe_flip(mode):
        if mode == 'flop':
            return 'Flop horizontally'
        if mode == 'flip':
            return 'Flip vertically'
        return 'Skipped'

    def add_row(self, path, preset):
        frame = QFrame()
        frame.setFrameShape(QFrame.StyledPanel)

        line = QHBoxLayout(frame)
        line.setContentsMargins(6, 6, 6, 6)
        line.setSpacing(7)

        original = QLabel('Loading…')
        result = QLabel('Loading…')
        for label in (original, result):
            label.setFixedSize(145, 112)
            label.setAlignment(Qt.AlignCenter)
            label.setWordWrap(True)

        name = _TransformFilenameLabel(Path(path).name)
        name.setToolTip(path)
        name.setWordWrap(True)
        name.setMaximumWidth(125)
        name.setMinimumWidth(110)

        left = QHBoxLayout()
        left.addWidget(original)
        left.addWidget(name, 1)
        line.addLayout(left, 3)

        buttons = QHBoxLayout()
        button_group = QButtonGroup(self)

        row = {
            'path': path,
            'mode': preset,
            'method': 'reencode',
            'method_summary': '',
            'method_reason': '',
            'original': original,
            'result': result,
            'source': None,
            'output_image': None,
            'orig_dims': None,
            'stamp': None,
            'error': None,
            'result_error': None,
            'controls': {},
        }

        for caption, mode, icon_name, tooltip in self.CHOICES:
            button = QPushButton(caption)
            button.setCheckable(True)
            button.setMinimumHeight(29)
            button.setToolTip(tooltip)
            icon = QIcon.fromTheme(icon_name)
            if not icon.isNull():
                button.setIcon(icon)
            button_group.addButton(button)
            row['controls'][mode] = button
            button.clicked.connect(
                lambda _checked=False, current=row, value=mode: self.set_mode(current, value)
            )
            buttons.addWidget(button)

        line.addLayout(buttons, 4)

        result_column = QVBoxLayout()
        result_column.addWidget(result)
        row['caption'] = QLabel('')
        row['caption'].setAlignment(Qt.AlignCenter)
        result_column.addWidget(row['caption'])
        row['method_label'] = QLabel('')
        row['method_label'].setAlignment(Qt.AlignCenter)
        row['method_label'].setWordWrap(True)
        row['method_label'].setTextFormat(Qt.PlainText)
        result_column.addWidget(row['method_label'])
        row['method_label'].hide()
        line.addLayout(result_column, 2)

        self.list_layout.addWidget(frame)
        self.rows.append(row)
        self.set_mode(row, preset)

    def set_all(self, mode):
        for row in self.rows:
            self.set_mode(row, mode)

    def set_mode(self, row, mode):
        row['mode'] = mode
        for key, button in row['controls'].items():
            button.setChecked(key == mode)
        self.update_result(row)

    def planned_modes(self):
        return [row['mode'] for row in self.rows]

    def load_next(self):
        if not self.pending:
            self.update_state()
            return

        row = self.pending.pop(0)
        row['inspected'] = True
        try:
            from kim_photo_selection import read_thumbnail

            source, stamp = read_thumbnail(
                row['path'],
                QSize(150, 112),
                auto_orient=False,
            )
            if source.isNull():
                raise ValueError('No supported source thumbnail decoder')

            row['source'] = source
            row['stamp'] = stamp
            row['orig_dims'] = RotateBatchDialog._read_image_dimensions(row['path'])
            RotateBatchDialog.display_image(row['original'], source)
        except Exception as exc:
            row['error'] = str(exc)
            row['orig_dims'] = RotateBatchDialog._read_image_dimensions(row['path'])
            row['original'].setText('Preview unavailable')
            row['original'].setToolTip(str(exc))
            row['result'].setText('Preview unavailable')
            row['result'].setToolTip(str(exc))

        self.update_result(row)
        if self.pending:
            QTimer.singleShot(0, self.load_next)

    def update_result(self, row):
        if not row.get('inspected'):
            self.update_state()
            return

        row['result_error'] = None
        mode = row['mode']
        action_text = self._describe_flip(mode)
        row['caption'].setText({
            'flip': 'Flip',
            'flop': 'Flop',
            'SKIP': 'Skip',
        }.get(mode, action_text))

        if row['source'] is not None and not row['error']:
            try:
                if mode == 'SKIP':
                    output = row['source']
                else:
                    output = row['source'].mirrored(mode == 'flop', mode == 'flip')

                RotateBatchDialog.display_image(row['result'], output)
                row['output_image'] = output
            except Exception as exc:
                row['result_error'] = str(exc)
                row['result'].clear()
                row['result'].setText('Preview unavailable')
                row['result'].setToolTip(str(exc))

        try:
            if mode == 'SKIP':
                row['loss_plan'] = None
                row['loss_plan_key'] = None
                row['method'] = 'reencode'
                row['method_summary'] = ''
                row['method_reason'] = ''
                row['method_label'].setText('')
                row['method_label'].setToolTip('')
                row['method_label'].hide()
                row['result'].setToolTip('No change')
            else:
                import os
                from kim_jpeg_lossless import plan_lossless_transform
                from kim_process import source_token

                before_token = tuple(source_token(os.lstat(row['path'])))
                plan = plan_lossless_transform(row['path'], '-' + mode)
                after_token = tuple(source_token(os.lstat(row['path'])))
                if before_token == after_token:
                    row['loss_plan'] = plan
                    row['loss_plan_key'] = (after_token, mode)
                else:
                    row['loss_plan'] = None
                    row['loss_plan_key'] = None
                row['method'] = plan.method
                row['method_summary'] = plan.summary
                row['method_reason'] = plan.reason
                row['method_label'].setText(
                    'Blocked' if plan.method == 'blocked' else ''
                )
                row['method_label'].setVisible(
                    plan.method == 'blocked'
                )
                row['method_label'].setToolTip(plan.reason or plan.summary)
                tip = f'{action_text} — {plan.summary}'
                if plan.reason:
                    tip += f': {plan.reason}'
                if not row['result_error']:
                    row['result'].setToolTip(tip)
        except Exception as exc:
            row['loss_plan'] = None
            row['loss_plan_key'] = None
            row['method'] = 'blocked'
            row['method_summary'] = 'Blocked'
            row['method_reason'] = str(exc)
            row['method_label'].setText('Blocked')
            row['method_label'].setVisible(True)
            row['method_label'].setToolTip(str(exc))

        self.update_state()

    def selected_policy(self):
        return 'overwrite' if self.overwrite_radio.isChecked() else 'create'

    validate_destination = _shared_transform_validate_destination

    def selected_destination(self):
        resolved, _err = self.validate_destination()
        return resolved or ''

    def choose_destination(self):
        import os

        typed = self.destination_entry.text().strip()
        initial = (
            typed if typed and os.path.isdir(typed)
            else os.path.dirname(self.rows[0]['path']) if self.rows else ''
        )
        selected = QFileDialog.getExistingDirectory(
            self,
            'Choose flip destination',
            initial,
        )
        if selected:
            self.destination_entry.setText(selected)
            self.update_output_controls()

    update_output_controls = _shared_transform_update_output_controls

    def build_review_plan(self):
        import os
        from kim_jpeg_lossless import plan_lossless_transform
        from kim_preview import absolute, allocate_derivative, base_entry, finish_entry
        from kim_destination import CollisionSkippedError, CollisionBlockedError

        policy = self.selected_policy()
        directory, dest_error = self.validate_destination()
        if dest_error:
            return None, [], [dest_error]

        selected = {absolute(row['path']) for row in self.rows}
        reserved = set()
        seen = set()
        entries = []
        excluded_entries = []
        review_rows = []
        errors = []
        collision_blocked = False

        for row in self.rows:
            mode = row['mode']
            if mode == 'SKIP':
                excluded_entries.append({
                    'source': row['path'],
                    'status': 'skip',
                    'reason': 'Skipped by user',
                })
                continue

            source = row['path']
            action_label = self._describe_flip(mode)
            loss_plan = None
            target = None
            row_error = None
            collision_skip = None

            try:
                entry = base_entry(source, preserve_alias=(policy == 'create'))
                entry['atime_ns'] = os.lstat(entry['source']).st_atime_ns
                source_identity = tuple(entry['identity'][:2])
                if source_identity in seen:
                    raise ValueError('Repeated source identity')
                seen.add(source_identity)

                cached_plan = row.get('loss_plan')
                if (
                    cached_plan is not None
                    and row.get('loss_plan_key') == (tuple(entry['identity'][:5]), mode)
                ):
                    loss_plan = cached_plan
                else:
                    loss_plan = plan_lossless_transform(entry['source'], '-' + mode)

                if loss_plan.method == 'blocked' or loss_plan.preservation_class == 'Blocked':
                    raise ValueError(loss_plan.blocked_reason or loss_plan.reason or 'Auxiliary content cannot be safely preserved')

                if policy == 'overwrite':
                    target = entry['source']
                else:
                    candidate = self.candidates.get(source) if mode == self.preset else None
                    if candidate:
                        proposed = (
                            os.path.join(directory, os.path.basename(candidate))
                            if directory
                            else candidate
                        )
                    else:
                        from kim_transform import transform_filename_seed

                        dest_dir = directory or os.path.dirname(entry['source'])
                        proposed = os.path.join(
                            dest_dir,
                            transform_filename_seed(entry['source'], mode, self.naming),
                        )
                    target, _ = allocate_derivative(
                        entry['source'],
                        os.path.basename(proposed),
                        os.path.dirname(proposed),
                        reserved,
                        collision_policy=self.collision_policy,
                    )
                    if absolute(target) in selected:
                        raise ValueError('Output aliases a selected source')

                entry['flip'] = mode
                entry['method'] = loss_plan.method
                entry['method_summary'] = loss_plan.summary
                entry['method_reason'] = loss_plan.reason
                entry['exif_orientation'] = loss_plan.exif_orientation
                entry['preservation_class'] = loss_plan.preservation_class
                if loss_plan.warnings:
                    entry['warnings'] = list(loss_plan.warnings)
                if loss_plan.preservation is not None:
                    entry['preservation'] = loss_plan.preservation
                finish_entry(entry, target, policy)
                entries.append(entry)
            except CollisionSkippedError as exc:
                collision_skip = str(exc)
                target = None

                excluded_entries.append({
                    'source': entry['source'],
                    'identity': entry['identity'],
                    'status': 'skip',
                    'reason': collision_skip,
                    'collision_skip': True,
                })

            except CollisionBlockedError as exc:
                collision_blocked = True
                row_error = str(exc)
                errors.append(f'{os.path.basename(source)}: {exc}')

            except Exception as exc:
                row_error = str(exc)
                errors.append(f'{os.path.basename(source)}: {exc}')

            orig_dims = row.get('orig_dims')
            if orig_dims is None and loss_plan and loss_plan.raw_width > 0 and loss_plan.raw_height > 0:
                orig_dims = (loss_plan.raw_width, loss_plan.raw_height)
            result_dims = (
                (loss_plan.target_width, loss_plan.target_height)
                if loss_plan and loss_plan.target_width > 0 and loss_plan.target_height > 0
                else orig_dims
            )

            review_rows.append({
                'source': source,
                'original': row.get('source'),
                'result': (
                    None if collision_skip else row.get('output_image')
                ),
                'orig_dims': orig_dims,
                'result_dims': result_dims,
                'mode': mode,
                'rotation_label': action_label,
                'method': loss_plan.method if loss_plan else row.get('method', 'reencode'),
                'method_summary': loss_plan.summary if loss_plan else row.get('method_summary', 'JPEG re-encoding'),
                'method_reason': loss_plan.reason if loss_plan else row.get('method_reason', ''),
                'preservation_class': (
                    'Blocked' if row_error
                    else (loss_plan.preservation_class if loss_plan else 'Ready')
                ),
                'warnings': list(loss_plan.warnings) if loss_plan and not row_error else [],
                'target': target,
                'policy': policy,
                'error': row_error,
                'collision_skip': collision_skip,
            })

        if not entries or collision_blocked:
            return None, review_rows, errors

        plan = {
            'operation': 'transform',
            'policy': policy,
            'total': len(entries),
            'config': {'flip': self.preset, 'destination': directory or ''},
            'entries': entries,
            'excluded_entries': excluded_entries,
        }
        try:
            verify_flip_plan(plan)
        except Exception as exc:
            errors.append(str(exc))
            return None, review_rows, errors

        return plan, review_rows, errors

    def update_state(self):
        if not hasattr(self, 'apply'):
            return

        _resolved, dest_error = self.validate_destination()

        if self.pending:
            completed = len(self.rows) - len(self.pending)
            self.apply.setEnabled(False)
            self.status.setText(
                f'Inspecting images: {completed} of {len(self.rows)}'
                + (' — invalid destination' if dest_error else '')
            )
            return

        active = [row for row in self.rows if row['mode'] != 'SKIP']
        skipped_count = len(self.rows) - len(active)
        blocked_rows = [
            row for row in active
            if row.get('method') == 'blocked'
        ]
        ready_rows = [
            row for row in active
            if row.get('method') != 'blocked'
        ]
        preview_failed = [
            row for row in ready_rows
            if row['error'] or row['result_error']
        ]

        self.apply.setEnabled(
            bool(ready_rows)
            and dest_error is None
        )

        parts = [f'{len(ready_rows)} Ready']
        if skipped_count:
            parts.append(f'{skipped_count} Skipped')
        if blocked_rows:
            parts.append(f'{len(blocked_rows)} Blocked')
        summary = '; '.join(parts) + '.'
        if preview_failed:
            noun = 'preview' if len(preview_failed) == 1 else 'previews'
            summary += f' {len(preview_failed)} {noun} unavailable.'
        if dest_error:
            summary += ' Invalid destination.'
        self.status.setText(summary)

    def accept(self):
        from kim_preview import identity

        for row in self.rows:
            if row['mode'] != 'SKIP' and row['source'] is not None and not row['error']:
                try:
                    if identity(row['path']) != row['stamp']:
                        raise ValueError('Image changed since preview')
                except Exception as exc:
                    row['result_error'] = str(exc)
                    row['result'].setToolTip(str(exc))

        self.update_state()
        if self.apply.isEnabled():
            super().accept()



class FlipSourceLabel(QLabel):
    """Keep the source extension visible, with its complete path in a tooltip."""

    def __init__(self, path):
        self.filename = Path(path).name
        super().__init__(self.filename)
        self.setTextFormat(Qt.PlainText)
        self.setToolTip(str(path))
        self.setAccessibleName(self.filename)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.setText(self.fontMetrics().elidedText(
            self.filename, Qt.ElideMiddle, self.contentsRect().width()))


class FlipReviewDialog(QDialog):
    """Review a batch flip using bounded, read-only thumbnails."""

    def __init__(self, files, operation, require_output_plan=False):
        super().__init__()

        if operation not in ('flip', 'flop') or not files:
            raise ValueError('Invalid Flip review selection')

        self.operation = operation
        self.require_output_plan = require_output_plan
        self.output_plan = None
        self.rows = []
        self.pending = []

        self.setWindowTitle(review_title('Flip and Flop'))
        # Match the initial height to the batch rather than
        # reserving a large, mostly empty scroll area.
        # Four or more images use a bounded scrolling window.
        visible_rows = min(len(files), 4)
        self.resize(
            830,
            min(740, 195 + 165 * visible_rows)
        )

        outer = QVBoxLayout(self)

        description = (
            'Flip vertically (top to bottom)'
            if operation == 'flip'
            else 'Flop horizontally (left to right)'
        )

        heading = QLabel(
            f'{len(files)} selected ' + ('image. ' if len(files) == 1 else 'images. ') +
            f'Planned operation: {description}. '
            'Image dimensions remain unchanged.'
        )
        heading.setWordWrap(True)
        outer.addWidget(heading)

        note = QLabel(
            'Review the original and resulting images below. '
            'Originals remain unchanged. Review the exact output names '
            'and destinations before applying.'
        )
        note.setWordWrap(True)
        outer.addWidget(note)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        container = QWidget()
        listing = QGridLayout(container)
        listing.setContentsMargins(8, 8, 8, 8)
        listing.setHorizontalSpacing(12)
        listing.setVerticalSpacing(10)
        for column in range(2):
            listing.setColumnMinimumWidth(column, 280)
            listing.setColumnStretch(column, 1)
        for column, title in enumerate(('Original', 'Planned')):
            listing.addWidget(QLabel(title), 0, column, Qt.AlignHCenter)

        for index, path in enumerate(files):
            name = FlipSourceLabel(path)

            original = QLabel('Inspecting…')
            result = QLabel('Inspecting…')
            source_directory = QLabel(str(Path(path).absolute().parent))
            source_directory.setToolTip(source_directory.text())
            result_name = QLabel()
            result_directory = QLabel()
            method_label = QLabel('')
            for label in (source_directory, result_name, result_directory, method_label):
                label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
                label.setWordWrap(True)
                label.setTextFormat(Qt.PlainText)
                label.setTextInteractionFlags(Qt.TextSelectableByMouse)
            for widget in (original, result):
                widget.setFixedSize(180, 130)
                widget.setAlignment(Qt.AlignCenter)

            # Share all rows so wrapping never offsets the preview pair.
            row = 1 + index * 5
            listing.addWidget(name, row, 0, Qt.AlignTop)
            listing.addWidget(result_name, row, 1, Qt.AlignTop)
            listing.addWidget(original, row + 1, 0, Qt.AlignHCenter)
            listing.addWidget(result, row + 1, 1, Qt.AlignHCenter)
            listing.addWidget(source_directory, row + 2, 0, Qt.AlignTop)
            listing.addWidget(result_directory, row + 2, 1, Qt.AlignTop)
            listing.addWidget(method_label, row + 3, 1, Qt.AlignTop)
            if index < len(files) - 1:
                separator = QFrame()
                separator.setFrameShape(QFrame.HLine)
                listing.addWidget(separator, row + 4, 0, 1, 2)

            self.rows.append({
                'path': path,
                'source_name': name,
                'source_directory': source_directory,
                'original': original,
                'result': result,
                'result_name': result_name,
                'result_directory': result_directory,
                'method_label': method_label,
                'method': 'reencode',
                'target': None,
                'stamp': None,
                'ready': False,
                'error': None,
            })

        # Keep rows at the top. The scroll area itself manages
        # any remaining space when the dialog is resized.
        listing.setAlignment(Qt.AlignTop)
        scroll.setWidget(container)
        outer.addWidget(scroll, 1)

        self.status = QLabel('Inspecting selected images…')
        outer.addWidget(self.status)

        buttons = QHBoxLayout()
        self.apply, _, _ = review_buttons(buttons, self.accept, self.reject)
        self.apply.setEnabled(False)
        outer.addLayout(buttons)

        self.pending = list(self.rows)
        QTimer.singleShot(0, self.load_next)

    def load_next(self):
        if not self.pending:
            self.update_state()
            return

        row = self.pending.pop(0)

        try:
            from kim_photo_selection import read_thumbnail

            image, stamp = read_thumbnail(
                row['path'],
                QSize(180, 130),
                auto_orient=False
            )

            if image.isNull():
                raise ValueError(
                    'No supported source thumbnail decoder'
                )

            result = image.mirrored(
                self.operation == 'flop',
                self.operation == 'flip'
            )

            for label, value in (
                (row['original'], image),
                (row['result'], result),
            ):
                if value is None or value.isNull():
                    continue
                pixmap = QPixmap.fromImage(value)
                if pixmap.isNull() or label.size().isEmpty():
                    continue
                label.setPixmap(
                    pixmap.scaled(
                        label.size(),
                        Qt.KeepAspectRatio,
                        Qt.SmoothTransformation
                    )
                )

            row['stamp'] = stamp
            from kim_jpeg_lossless import plan_lossless_transform

            loss_plan = plan_lossless_transform(row['path'], '-' + self.operation)
            row['method'] = loss_plan.method
            row['method_label'].setText(loss_plan.summary)
            row['method_label'].setToolTip(loss_plan.reason)
            row['ready'] = True

        except Exception as exc:
            row['error'] = str(exc)
            row['original'].setText('Preview unavailable')
            row['result'].setText('Blocked')
            row['result'].setToolTip(str(exc))

        self.update_state()

        if self.pending:
            QTimer.singleShot(0, self.load_next)

    def update_state(self):
        ready = sum(row['ready'] for row in self.rows)
        blocked = sum(bool(row['error']) for row in self.rows)

        self.apply.setEnabled(
            bool(self.rows)
            and ready == len(self.rows)
            and not blocked
            and not self.pending
            and (not self.require_output_plan or self.output_plan is not None)
        )

        self.status.setText(
            f'{ready} ready, {blocked} blocked, '
            f'{len(self.pending)} awaiting inspection. '
            'No files have been modified.'
        )

    def accept(self):
        # Reject approval if a source changed after its preview.
        from kim_preview import identity

        for row in self.rows:
            if row['ready'] and not row['error']:
                try:
                    if identity(row['path']) != row['stamp']:
                        raise ValueError(
                            'Image changed since preview'
                        )
                except Exception as exc:
                    row['error'] = str(exc)
                    row['result'].setToolTip(str(exc))

        self.update_state()

        if self.require_output_plan and self.output_plan is not None:
            try:
                verify_flip_plan(self.output_plan)
            except Exception as exc:
                self.output_plan = None
                self.update_state()
                self.status.setText(f'Output plan changed: {exc}. Review again.')

        if self.apply.isEnabled():
            super().accept()


def resize_output_review(
    records, seeds, cache_dir, destination, geometry,
    resize_filter, auto_orient=False
):
    """Review exact Resize output paths in-process before publication."""
    import os
    import subprocess
    import time

    review_started = time.monotonic()
    from kim_preview import (
        identity, inspection_path, logical_absolute,
        target_snapshot, classified_approval_plan,
    )
    from kim_recipe_image import planned_geometry
    from kim_review_ui import (
        DestinationControls,
        configure_image_review_table,
        fit_review_rows,
        compact_review_dialog,
        restore_review_geometry,
        save_review_size,
        save_review_columns,
    )
    from PySide6.QtCore import QSettings

    records = [list(rec) for rec in records]
    if not records:
        raise ValueError("Invalid Resize output plan")

    policy = "create"
    cache_dir = Path(cache_dir)

    from kim_settings_file import read_workflow_planning_preferences

    collision_policy = (
        read_workflow_planning_preferences()["collision_policy"]
    )

    filter_labels = {
        'auto': 'Automatic (ImageMagick default)',
        'Lanczos': 'Lanczos',
        'Cubic': 'Bicubic',
        'Point': 'Nearest-neighbor',
    }

    if resize_filter not in filter_labels:
        raise ValueError(
            "Invalid approved Resize resampling algorithm"
        )

    existing_app = QApplication.instance()
    app = existing_app or QApplication(sys.argv)
    owned_app = existing_app is None
    approved_plan = None
    from PySide6.QtWidgets import (
        QRadioButton, QButtonGroup, QMessageBox
    )

    dialog = QDialog()
    dialog.setWindowTitle(review_title("Resize"))

    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(12, 10, 12, 10)
    layout.setSpacing(8)

    heading = QLabel(
        f"Selected images: {len(records)} | "
        f"Resampling: {filter_labels[resize_filter]}"
    )
    heading.setToolTip(
        f"Requested resize geometry: {geometry}"
    )
    layout.addWidget(heading)


    policy_group = QButtonGroup(dialog)

    create_radio = QRadioButton(
        "Create new files (originals untouched)"
    )
    overwrite_radio = QRadioButton(
        "Overwrite originals (confirmation required)"
    )
    overwrite_radio.setEnabled(False)

    policy_group.addButton(create_radio)
    policy_group.addButton(overwrite_radio)

    policy_row = QHBoxLayout()
    policy_row.addWidget(QLabel("Save images:"))
    policy_row.addSpacing(10)
    policy_row.addWidget(create_radio)
    policy_row.addSpacing(20)
    policy_row.addWidget(overwrite_radio)
    policy_row.addStretch(1)
    layout.addLayout(policy_row)

    create_radio.setChecked(policy == "create")
    overwrite_radio.setChecked(policy == "overwrite")

    destination_controls = DestinationControls(
        destination,
        os.path.dirname(records[0][0]),
        "Choose Resize destination",
        parent=dialog,
        preserve_alias=True,
    )

    destination_label = QLabel(
        "Destination: Replace selected originals"
    )

    table = QTableWidget(len(records), 5)
    table.setHorizontalHeaderLabels([
        "Original",
        "Planned",
        "Original dimensions",
        "Planned dimensions",
        "Status",
    ])
    configure_image_review_table(
        table,
        "ResizeReviewColumnsV4",
        [290, 290, 125, 125, 85],
        compact_columns=(2, 3, 4),
    )

    reviewed_identities = {}
    reviewed_destinations = {}
    displayed_records = []
    geometry_cache = {}

    def inspect_dimensions(source):
        # No source access-time changes. Use the established protected
        # stdin inspection method, rather than opening images normally.
        source_stamp, lines = resize_frame_inspection(
            source, cache_dir
        )

        frames = []
        unchanged = True

        for line in lines:
            fields = line.split()

            if (
                len(fields) != 3
                or not fields[0].isdigit()
                or not fields[1].isdigit()
            ):
                raise ValueError(
                    "Invalid ImageMagick dimension information"
                )

            width, height = map(int, fields[:2])

            if not (0 < width <= 100000 and
                    0 < height <= 100000):
                raise ValueError(
                    "Source dimensions are outside safe limits"
                )

            planned_width, planned_height = width, height

            # Explicit percentage commands auto-orient before resize.
            # The dispatcher supplies this flag from its actual
            # execution mode, rather than inferring it from the label.
            if (
                auto_orient
                and fields[2] in (
                    "LeftTop", "RightTop",
                    "RightBottom", "LeftBottom",
                )
            ):
                planned_width, planned_height = height, width

            key = (
                planned_width,
                planned_height,
                geometry,
            )

            if key not in geometry_cache:
                geometry_cache[key] = resize_cached_geometry(
                    planned_width,
                    planned_height,
                    geometry,
                    cache_dir,
                )

            result_width, result_height = geometry_cache[key]

            if (
                (width, height)
                != (result_width, result_height)
                or (
                    auto_orient
                    and fields[2] not in (
                        "Undefined", "TopLeft"
                    )
                )
            ):
                unchanged = False

            frames.append((
                f"{width} × {height}",
                f"{result_width} × {result_height}",
            ))

        original_size, planned_size = frames[0]

        if len(frames) == 1:
            detail = (
                f"Original: {original_size}; "
                f"Planned: {planned_size}"
            )
        else:
            original_size += f" ({len(frames)} frames)"
            planned_size += f" ({len(frames)} frames)"
            detail = (
                f"{len(frames)} frames. First-frame sizes "
                "are displayed in the table.\\n"
                + "\\n".join(
                    f"Frame {index}: {a} -> {b}"
                    for index, (a, b) in enumerate(
                        frames[:20], 1
                    )
                )
            )
            if len(frames) > 20:
                detail += (
                    f"\\nAdditional frames: {len(frames) - 20}"
                )

        return (
            original_size,
            planned_size,
            detail,
            source_stamp,
            unchanged,
        )

    def prepare_records():
        prepared = []
        for source, target, status, note in records:
            from kim_process import checkpoint
            checkpoint()

            original_size = "Unavailable"
            planned_size = "Unavailable"
            dimension_detail = ""
            display_status = status
            display_note = note

            if status == "Ready":
                try:
                    (
                        original_size,
                        planned_size,
                        dimension_detail,
                        source_stamp,
                        unchanged,
                    ) = inspect_dimensions(source)

                    reviewed_source = logical_absolute(source)
                    reviewed_identities[reviewed_source] = source_stamp

                    if unchanged:
                        display_status = "Skipped"
                        display_note = (
                            "No change in image dimensions."
                        )
                        target = ""
                    else:
                        from kim_image_encoding import (
                            inspect_resize_preservation,
                        )

                        inspect_resize_preservation(
                            source,
                            source_stamp,
                        )

                        reviewed_destinations[reviewed_source] = (
                            target_snapshot(logical_absolute(target))
                        )


                except Exception as exc:
                    display_status = "Blocked"
                    display_note = str(exc)
                    target = ""


            prepared.append((
                source,
                target,
                display_status,
                display_note,
                original_size,
                planned_size,
                dimension_detail,
            ))

        return prepared

    try:
        prepared = prepare_review_in_background(
            dialog,
            "Resize",
            prepare_records,
        )
    except InterruptedError:
        return 130

    for row, record in enumerate(prepared):
        (
            source,
            target,
            display_status,
            display_note,
            original_size,
            planned_size,
            dimension_detail,
        ) = record

        values = (
            os.path.basename(source),
            os.path.basename(target) if target else "No output",
            original_size,
            planned_size,
            display_status,
        )

        displayed_records.append((
            source,
            target,
            display_status,
            display_note,
        ))

        tooltip = "\\n".join(
            filter(None, (
                source,
                target,
                dimension_detail,
                display_note,
            ))
        )

        for column, value in enumerate(values):
            item = QTableWidgetItem(value)
            item.setToolTip(tooltip)
            table.setItem(row, column, item)

        if display_status == "Skipped":
            style_resize_skipped(table, row)

    configure_resize_dimension_table(table)

    fit_review_rows(table)
    layout.addWidget(table)


    from PySide6.QtWidgets import (
        QPlainTextEdit, QSizePolicy,
    )

    ready = sum(
        record[2] == "Ready"
        for record in displayed_records
    )

    skipped = sum(
        record[2] == "Skipped"
        for record in displayed_records
    )

    blocked = len(displayed_records) - ready - skipped

    summary = QLabel(
        resize_status_summary(ready, skipped, blocked)
    )
    summary.setWordWrap(True)
    layout.addWidget(summary)

    details_button = QPushButton("Show details")
    details_button.setAutoDefault(False)
    layout.addWidget(details_button, 0, Qt.AlignLeft)

    details = QPlainTextEdit()
    details.setReadOnly(True)

    metrics = details.fontMetrics()
    details.setMinimumHeight(
        metrics.lineSpacing() * 3 + 16
    )
    details.setMaximumHeight(
        metrics.lineSpacing() * 7 + 24
    )

    messages = []

    for source, target, status, note in displayed_records:
        message = f"{os.path.basename(source)}: {status}."

        if note:
            message += " " + note

        if target:
            message += "\\nOutput: " + target

        messages.append(message)

    details.setPlainText("\\n\\n".join(messages))

    details.hide()
    details_button.setText("Show details")
    details_button.setVisible(bool(messages))

    layout.addWidget(details)

    def toggle_details():
        visible = not details.isVisible()
        details.setVisible(visible)
        details_button.setText(
            "Hide details" if visible
            else "Show details"
        )
        QTimer.singleShot(
            0, lambda: compact_review_dialog(dialog)
        )

    details_button.clicked.connect(toggle_details)



    from PySide6.QtCore import QSize
    from PySide6.QtGui import QImage
    from kim_photo_selection import (
        ImageCanvas,
        ThumbnailWorker,
        read_thumbnail,
        start_thumbnail_worker,
    )

    comparison = QWidget(dialog)
    comparison_layout = QHBoxLayout(comparison)
    comparison_layout.setContentsMargins(0, 0, 0, 0)

    canvases = []
    labels = []

    for name in ("Original", "Planned"):
        pane = QVBoxLayout()
        label = QLabel(name)
        canvas = ImageCanvas(comparison)

        canvas.setMinimumHeight(145)
        canvas.setAccessibleName(name + " resize preview")

        pane.addWidget(label)
        pane.addWidget(canvas, 1)

        comparison_layout.addLayout(pane, 1)

        labels.append(label)
        canvases.append(canvas)

    layout.addWidget(comparison, 1)

    preview_note = QLabel(
        "Scaled previews of the first frame. "
        "Final dimensions are shown above."
    )
    preview_note.setWordWrap(True)
    layout.addWidget(preview_note)

    preview_state = {
        "worker": None,
        "generation": 0,
        "requested": None,
        "closing": False,
        "cache": None,
    }

    preview_timer = QTimer(dialog)
    preview_timer.setSingleShot(True)
    preview_timer.setInterval(120)

    def set_preview_images(original, planned, message=""):
        for canvas, image in zip(
            canvases, (original, planned)
        ):
            canvas.image = image
            canvas.message = message
            canvas.update()

    def preview_reader(filename, size):
        return read_thumbnail(
            filename,
            size,
            auto_orient=False,
            allow_upscale=False,
        )

    def begin_preview():
        if preview_state["closing"]:
            return

        if preview_state["worker"] is not None:
            return

        request = preview_state["requested"]

        if request is None:
            return

        generation, filename, expected, width, height = request

        worker = ThumbnailWorker(
            [filename],
            QSize(1200, 900),
            dialog,
            thumbnail_reader=preview_reader,
        )

        preview_state["worker"] = worker
        worker.preview_received = False

        def receive(filename, original, stamp):
            worker.preview_received = True

            if (
                preview_state["closing"]
                or generation != preview_state["generation"]
            ):
                return

            try:
                if original.isNull() or stamp is None:
                    raise ValueError(
                        worker.errors.get(
                            filename,
                            "No supported thumbnail decoder."
                        )
                    )

                if tuple(identity(filename)) != expected:
                    raise ValueError(
                        "Source changed since review opened."
                    )

                planned_size = QSize(width, height)
                bounded = planned_size.scaled(
                    QSize(1200, 900),
                    Qt.KeepAspectRatio,
                )

                bounded = QSize(
                    min(width, bounded.width()),
                    min(height, bounded.height()),
                )

                transformation = (
                    Qt.FastTransformation
                    if resize_filter == "Point"
                    else Qt.SmoothTransformation
                )

                planned = original.scaled(
                    bounded,
                    Qt.IgnoreAspectRatio,
                    transformation,
                )

                # Percentage operations auto-orient the source.
                if auto_orient:
                    planned_source, _ = read_thumbnail(
                        filename,
                        QSize(1200, 900),
                        auto_orient=True,
                        allow_upscale=False,
                    )

                    planned = planned_source.scaled(
                        bounded,
                        Qt.IgnoreAspectRatio,
                        transformation,
                    )

                preview_state["cache"] = (
                    filename, expected, original, planned
                )

                set_preview_images(original, planned)

            except Exception as exc:
                set_preview_images(
                    QImage(), QImage(),
                    "Preview unavailable: " + str(exc),
                )

        def finished():
            worker.wait()

            if preview_state["worker"] is worker:
                preview_state["worker"] = None

            if preview_state["closing"]:
                return

            if generation != preview_state["generation"]:
                preview_timer.start(0)

            elif not worker.preview_received:
                set_preview_images(
                    QImage(), QImage(),
                    "Preview unavailable.",
                )

            worker.deleteLater()

        start_thumbnail_worker(
            worker, receive, finished
        )

    def select_preview():
        if preview_state["closing"]:
            return

        preview_state["generation"] += 1
        preview_state["requested"] = None
        preview_timer.stop()

        worker = preview_state["worker"]

        if worker is not None:
            worker.requestInterruption()

        try:
            row = table.currentRow()

            if not 0 <= row < len(displayed_records):
                set_preview_images(
                    QImage(), QImage(), "Select an image"
                )
                return

            filename, _, status, note = displayed_records[row]

            labels[0].setText(
                "Original: " + table.item(row, 2).text()
            )

            labels[1].setText(
                "Planned: " + table.item(row, 3).text()
            )

            if status not in ("Ready", "Skipped"):
                set_preview_images(
                    QImage(), QImage(), note
                )
                return

            expected = reviewed_identities.get(
                logical_absolute(filename)
            )

            if expected is None:
                raise ValueError(
                    "Reviewed source identity unavailable."
                )

            expected = tuple(expected)

            import re

            dimensions = re.match(
                r"^(\d+)\s*×\s*(\d+)",
                table.item(row, 3).text(),
            )

            if dimensions is None:
                raise ValueError(
                    "Planned dimensions unavailable."
                )

            width, height = map(int, dimensions.groups())

            cached = preview_state["cache"]

            if (
                cached is not None
                and cached[:2] == (filename, expected)
                and tuple(identity(filename)) == expected
            ):
                set_preview_images(
                    cached[2], cached[3]
                )
                return

            preview_state["requested"] = (
                preview_state["generation"],
                filename,
                expected,
                width,
                height,
            )

            set_preview_images(
                QImage(), QImage(), "Loading preview…"
            )

            preview_timer.start()

        except Exception as exc:
            set_preview_images(
                QImage(), QImage(),
                "Preview unavailable: " + str(exc),
            )

    def stop_resize_preview():
        preview_state["closing"] = True
        preview_timer.stop()

        worker = preview_state["worker"]

        if worker is not None:
            worker.requestInterruption()
            worker.wait()

    preview_timer.timeout.connect(begin_preview)
    table.itemSelectionChanged.connect(select_preview)

    dialog.finished.connect(
        lambda _: stop_resize_preview()
    )

    first_ready = next(
        (
            row for row, record in enumerate(displayed_records)
            if record[2] == "Ready"
        ),
        -1,
    )

    if first_ready >= 0:
        table.selectRow(first_ready)

    QTimer.singleShot(0, select_preview)

    # Destination is always immediately above the action buttons.
    if policy == "create":
        layout.addWidget(destination_controls)
    else:
        destination_controls.hide()
        layout.addWidget(destination_label)

    buttons = QHBoxLayout()

    def can_apply():
        return ready > 0 and (policy == "create" or blocked == 0)

    def approve_changes():
        if not can_apply() or not apply_button.isEnabled():
            return

        # An approved dimension preview must still refer to the
        # exact source identities inspected for this review.
        excluded_sources = {
            logical_absolute(source)
            for source, _, status, _ in displayed_records
            if status == "Blocked"
        }

        for source, source_stamp in reviewed_identities.items():
            if source in excluded_sources:
                continue
            try:
                if tuple(identity(source)) != source_stamp:
                    raise ValueError(
                        "Source changed since review opened"
                    )
            except Exception as exc:
                apply_button.setEnabled(False)
                details.setPlainText(
                    f"{os.path.basename(source)}: {exc}. "
                    "Reopen Review Changes."
                )
                summary.setText(
                    "Review invalid. See Show details."
                )
                details_button.setVisible(True)
                compact_review_dialog(dialog)
                return

        if policy == "overwrite":
            confirmation = QMessageBox.warning(
                dialog,
                "Confirm overwriting originals",
                "Replace the selected original images?\n\n"
                "This operation cannot be undone. "
                "No backup copies will be created.",
                QMessageBox.Yes | QMessageBox.Cancel,
                QMessageBox.Cancel,
            )
            if confirmation != QMessageBox.Yes:
                return

        nonlocal approved_plan
        try:
            approved_plan = classified_approval_plan(
                'resize',
                policy,
                dict(
                    geometry=geometry,
                    resize_filter=resize_filter,
                    auto_orient=bool(auto_orient),
                ),
                displayed_records,
                reviewed_identities,
                reviewed_destinations,
            )
        except Exception as exc:
            apply_button.setEnabled(False)
            details.setPlainText(
                str(exc) + '. Reopen Review Changes.'
            )
            summary.setText(
                "Review invalid. See Show details."
            )
            details_button.setVisible(True)
            compact_review_dialog(dialog)
            return

        dialog.accept()

    apply_button, button_box, back_button = review_buttons(
        buttons,
        approve_changes,
        dialog.reject,
        back=lambda: dialog.done(131),
    )

    apply_button.setText("Apply")
    apply_button.setEnabled(can_apply())
    layout.addLayout(buttons)

    def submit_destination(proposed):
        nonlocal destination

        if proposed == destination:
            destination_controls.set_current(proposed)
            apply_button.setEnabled(can_apply())
            return

        apply_button.setEnabled(False)

        try:
            from kim_preview import replan_review_destinations

            updated, snapshots = replan_review_destinations(
                displayed_records,
                reviewed_identities,
                seeds,
                proposed,
                collision_policy=collision_policy,
            )

        except Exception as exc:
            destination_controls.feedback.setText(str(exc))
            return

        displayed_records[:] = updated

        reviewed_destinations.clear()
        reviewed_destinations.update(snapshots)

        destination = proposed
        destination_controls.set_current(proposed)

        messages = []

        for row, (source, target, status, note) in enumerate(updated):
            item = table.item(row, 1)
            item.setText(
                os.path.basename(target)
                if target else "No output"
            )

            # Retain dimension details while replacing the
            # obsolete destination in existing tooltips.
            for column in range(table.columnCount()):
                cell = table.item(row, column)
                tooltip = cell.toolTip()
                old_lines = tooltip.splitlines()

                old_lines = [
                    line for line in old_lines
                    if not (
                        os.path.isabs(line)
                        and line != source
                    )
                ]

                if target:
                    old_lines.insert(1, target)

                cell.setToolTip("\n".join(old_lines))

            message = (
                f"{os.path.basename(source)}: {status}."
            )

            if note:
                message += " " + note

            if target:
                message += "\nOutput: " + target

            messages.append(message)

        details.setPlainText("\n\n".join(messages))

        table._adaptive_columns.fit()
        apply_button.setEnabled(can_apply())

    if policy == "create":
        destination_controls.edited.connect(
            lambda: apply_button.setEnabled(False)
        )

        destination_controls.submitted.connect(
            submit_destination
        )

        destination_controls.entry.editingFinished.connect(
            destination_controls.submit
        )

    settings = QSettings("KIMng", "ResizeReviewV2")
    restore_review_geometry(dialog, settings, (950, 560))

    layout.setAlignment(Qt.AlignTop)

    table._adaptive_columns.fit()
    fit_review_rows(table)

    QTimer.singleShot(
        0, lambda: compact_review_dialog(dialog)
    )

    dialog.finished.connect(
        lambda _: save_review_size(dialog, settings)
    )
    dialog.finished.connect(
        lambda _: save_review_columns(
            table, "ResizeReviewColumnsV4"
        )
    )

    # Qt-owned children must be destroyed before QApplication
    # teardown, as verified during the Set Dates crash fix.
    import shiboken6

    try:
        resize_timing(
            "Review Changes construction",
            review_started,
        )

        review_result = dialog.exec()
        if review_result == QDialog.Accepted:
            return {
                'status': 'approved',
                'plan': approved_plan,
                'destination': destination,
            }
        if review_result == 131:
            return {
                'status': 'back',
                'destination': destination,
            }
        return {
            'status': 'cancelled',
            'destination': destination,
        }
    finally:
        stop_resize_preview()

        shiboken6.delete(dialog)
        dialog = None
        if owned_app and QApplication.instance() is app:
            shiboken6.delete(app)







def verify_flip_plan(plan, entries=None):
    import os
    from kim_preview import verify_entry, verify_plan
    if (plan.get('policy') != 'create' or
            plan.get('config', {}).get('flip') not in ('flip', 'flop')):
        raise ValueError('Invalid Flip publication plan')
    if entries is None:
        verify_plan(plan)
        entries = plan['entries']
    else:
        for entry in entries:
            verify_entry(entry)
    for entry in entries:
        if os.lstat(entry['source']).st_atime_ns != entry['atime_ns']:
            raise ValueError('Source access time changed after preview: ' + entry['source'])
        if 'method' in entry and entry['method'] not in ('lossless', 'reencode', 'preserved'):
            raise ValueError('Invalid Flip transformation method: ' + str(entry['method']))
        if entry.get('method') == 'preserved' and not isinstance(entry.get('preservation'), dict):
            raise ValueError('Missing frozen preservation plan for Flip entry')
        if 'flip' in entry and entry['flip'] not in ('flip', 'flop'):
            raise ValueError('Invalid Flip operation: ' + str(entry['flip']))


def flip_output_review(source_target_pairs, operation, *, destination='', naming=None):
    """Run native Flip configuration -> mandatory Review Changes -> approved plan."""
    if operation not in ('flip', 'flop'):
        raise ValueError('Invalid Flip output operation')

    pairs = list(source_target_pairs)
    if not pairs or any(not src or not dst for src, dst in pairs):
        raise ValueError('Invalid Flip source and target pairs')

    sources = [source for source, _ in pairs]
    candidates = {source: candidate for source, candidate in pairs}
    dialog = FlipBatchDialog(
        sources, operation, candidates=candidates,
        destination=destination, naming=naming,
    )

    while True:
        if dialog.exec() != QDialog.Accepted:
            return {'status': 'cancelled'}

        outcome = _review_transform_configuration(
            dialog,
            'transform',
            verifier=verify_flip_plan,
            review_options={
                'window_title': review_title('Flip and Flop'),
                'heading_verb': 'to transform',
                'action_field_label': 'Action',
                'plan_verifier': verify_flip_plan,
            },
        )

        if outcome is None:
            continue

        return outcome



def run_convert_workflow(destination, files, *, preset_request=None):
    """Retain Convert Settings across mandatory review navigation in-process."""

    import os

    from kim_preview import (
        qt_classes,
        logical_absolute,
        split_name,
    )

    from kim_process import check_source

    if not files:
        raise ValueError('No selected images were received.')

    files = [logical_absolute(path) for path in files]

    if destination:
        destination = os.path.abspath(destination)

        if (
            '\n' in destination
            or '\r' in destination
            or not Path(destination).is_dir()
            or not os.access(
                destination, os.W_OK | os.X_OK
            )
        ):
            raise ValueError(
                'Convert output directory is unavailable.'
            )

    settings = ActionDialog('convert', files)
    settings.apply.setText('Review Changes…')
    style_button(
        settings.apply, 'review', workflow_colors=True
    )
    settings.layout.setSpacing(6)

    preset_format = None
    preset_initial_values = None

    if preset_request is not None:
        requested = preset_request['format']

        preset_format = (
            'jpeg'
            if requested in ('jpg', 'jpeg', 'jpe', 'jfif')
            else requested
        )

        combo = settings.fields['format']
        index = combo.findData(preset_format)

        if index < 0:
            raise ValueError(
                'Unsupported Convert preset format: '
                + requested
            )

        item = combo.model().item(index)

        if item is not None and not item.isEnabled():
            raise ValueError(
                'Requested encoder is unavailable: '
                + requested
            )

        combo.setCurrentIndex(index)

        if preset_format == 'jp2':
            if preset_request.get('explicit_jp2_mode'):
                mode = settings.fields['jp2_mode']
                idx = mode.findData(preset_request['jp2_mode'] or 'lossy')
                if idx >= 0:
                    mode.setCurrentIndex(idx)
            if preset_request.get('explicit_jp2_quality'):
                settings.fields['jp2_quality'].setValue(
                    int(preset_request['jp2_quality'])
                )

        if preset_request.get('explicit_jpeg_scan'):
            scan_index = settings.fields['progressive'].findData(
                preset_request['jpeg_scan']
            )

            if scan_index >= 0:
                settings.fields['progressive'].setCurrentIndex(
                    scan_index
                )
        if preset_request.get('explicit_jpeg_optimize'):
            settings.fields['optimize'].setChecked(
                bool(preset_request['jpeg_optimize'])
            )
        settings.fields['strip'].setChecked(
            bool(preset_request['strip_metadata'])
        )

        preset_initial_values = {
            'scan': settings.fields['progressive'].currentData(),
        }

        settings.refresh()

    from kim_settings_file import read_processing_preferences

    eff_background = read_processing_preferences()['background']

    inspection_cache = {}

    _, _, PreviewDialog = qt_classes()

    while True:
        if settings.exec() != QDialog.Accepted:
            return {'status': 'cancelled'}

        settings._compression_thumbnail_scheduler.pause()

        if len(settings.values) != 6:
            raise ValueError(
                'Incomplete Convert settings.'
            )

        values = list(settings.values)

        (
            fmt, jp2_mode, jp2_quality,
            scan, optimize, strip,
        ) = values


        # Review uses the same effective parameters as
        # the existing production conversion executor.
        config = {
            'format': fmt,
            'jp2_mode': (
                jp2_mode if fmt == 'jp2' else ''
            ),
            'jp2_quality': (
                jp2_quality if fmt == 'jp2' else '75'
            ),
            'jpeg_scan': (
                scan if fmt == 'jpeg' else ''
            ),
            'jpeg_optimize': (
                optimize if fmt == 'jpeg' else 'false'
            ),
            'bmp5': 'false',
            'strip_metadata': strip,
            'background': eff_background,
            'return_to_settings': 'true',
        }

        if (
            preset_request is not None
            and fmt == preset_format
        ):
            config['format'] = preset_request['format']

            if fmt == 'bmp':
                config['bmp5'] = (
                    'true' if preset_request['bmp5']
                    else 'false'
                )

            if (
                fmt == 'jpeg'
                and preset_request.get('explicit_jpeg_scan')
                and scan == preset_initial_values['scan']
            ):
                config['jpeg_scan'] = (
                    preset_request['jpeg_scan']
                )

        fmt = config['format']

        if strip == 'true':
            from kim_process import psd_selection_status

            if (
                fmt != 'pdf'
                or any(
                    Path(path).suffix.lower() == '.svg'
                    for path in files
                )
                or psd_selection_status(files, require_all=True) != 0
            ):
                raise ValueError(
                    'Metadata stripping is available only '
                    'for Photoshop to PDF conversion.'
                )

        # Reuse the same destination seed conventions
        # and mandatory planner as preset Convert.
        seeds = []

        for filename in files:
            path = Path(filename)
            stem, extension = split_name(filename)

            seeds.append(str(
                Path(destination or path.parent)
                / (stem + '.' + fmt)
            ))

        spec = {
            'operation': 'convert',
            'policy': 'create',
            'files': files,
            'seeds': seeds,
            'config': config,
        }

        review = PreviewDialog(spec)
        review._original_cache = settings.compression_original_cache

        # Existing cache keys include the complete source
        # identity and conversion-relevant settings.
        review.conversion_cache = dict(inspection_cache)

        result = review.exec()

        inspection_cache = dict(
            review.conversion_cache
        )

        # Back and ordinary cancellation both return to
        # the existing configuration. Review failures remain
        # terminal and must never authorize execution.
        if (
            result == 131
            or (
                result != QDialog.Accepted
                and review.failure is None
            )
        ):
            if review.destination_controls is not None:
                destination = (
                    review.destination_controls.entry.text()
                    .strip()
                )

            review.deleteLater()
            settings._compression_thumbnail_scheduler.resume()

            # Do not reconstruct Settings or repeat valid
            # source inspection. Reinspect only when a
            # previously observed identity is stale.
            changed = False

            for filename, stamp in settings.header_stamps.items():
                try:
                    check_source(Path(filename), stamp)
                except (OSError, ValueError):
                    changed = True
                    break

            if changed:
                settings.headers.clear()
                settings.header_stamps.clear()
                settings.compression_original_cache.clear()
                settings._compression_thumbnail_scheduler.invalidate()
                settings.header_errors = {}
                settings.populate_convert_inventory()

                settings.compression_inspection_progress.setValue(0)
                settings.compression_inspection_progress.show()
                settings.convert_inspection_summary.setText(
                    'Inspecting changed sources…'
                )

                settings.worker = ConvertSettingsInspection(
                    settings.files, settings
                )
                settings.worker.inspected.connect(
                    settings.update_convert_inspection
                )
                settings.worker.finished.connect(
                    settings.convert_inspection_finished
                )

                settings.apply.setEnabled(False)
                settings.worker.start()

                inspection_cache.clear()
            else:
                settings.schedule_compression_thumbnails()

            continue

        if result != QDialog.Accepted:
            if review.failure is not None:
                err = str(review.failure)
                review.deleteLater()
                return {'status': 'failed', 'error': err}
            review.deleteLater()
            return {'status': 'cancelled'}

        if not review.plan:
            review.deleteLater()
            raise ValueError(
                'Convert did not return an approved plan.'
            )

        approved_plan = review.plan
        final_dest = destination
        if review.destination_controls is not None:
            final_dest = review.destination_controls.entry.text().strip()
        review.deleteLater()

        return {
            'status': 'approved',
            'plan': approved_plan,
            'config': config,
            'destination': final_dest,
        }


def main():
    kind,result,*files=sys.argv[1:]; initial=None; policy='create'; preset='custom'



    if kind == 'percent':
        kind = 'resize'
        files = ['--preset-percent', '50', *files]

    resize_percent = None
    if kind == 'resize' and files[:1] == ['--preset-percent']:
        if len(files) < 3:
            raise ValueError('Percentage resize needs selected images')
        resize_percent = files[1]
        files = files[2:]
    resize_preset = None
    if kind == 'resize' and files[:1] == ['--preset']:
        if len(files) < 3:
            raise ValueError('Resize preset needs a value and selected images')
        resize_preset = files[1]
        files = files[2:]
    resize_resume = None
    if kind == 'resize' and files[:1] == ['--resume-geometry']:
        if len(files) < 3:
            raise ValueError(
                'Resume needs a geometry and selected images'
            )
        resize_resume = files[1]
        files = files[2:]

    resize_resume_filter = None

    if (
        kind == 'resize'
        and resize_resume is not None
        and files[:1] == ['--resume-filter']
    ):
        if len(files) < 3:
            raise ValueError(
                'Resume needs a filter and selected images'
            )

        resize_resume_filter = files[1]
        files = files[2:]

    if kind=='compress' and files[:1]==['--preset']:
        _,preset,*files=files
        if preset not in ('recommended','maximum','custom'): raise ValueError('Invalid compression preset')
    if kind=='rename' and files and files[0] in ('create','overwrite'): policy=files.pop(0)
    if kind=='strip' and files and files[0] in ('all','gps','ai'): initial=files.pop(0)
    if kind=='rotate' and files[:1]==['--preset']:
        _,preset,*files=files
        if preset not in ('90','270','180','custom','EXIF'):
            raise ValueError('Invalid rotation preset')
    app=QApplication(sys.argv[:1]); dialog=ActionDialog(kind,files,policy=policy,preset=preset)

    if resize_preset is not None:
        import re
        dimensions = re.fullmatch(
            r'([1-9][0-9]*)x([1-9][0-9]*)', resize_preset
        )
        if not dimensions:
            raise ValueError('Resize preset must be WIDTHxHEIGHT')
        width, height = map(int, dimensions.groups())
        if not (1 <= width <= 100000 and 1 <= height <= 100000):
            raise ValueError('Resize preset dimensions are out of range')
        dialog.fields['width'].setValue(width)
        dialog.fields['height'].setValue(height)
        if width == height:
            index = dialog.fields['preset'].findData(str(width))
            if index >= 0:
                dialog.fields['preset'].setCurrentIndex(index)
        dialog.refresh()
    if resize_percent is not None:
        import re

        if not re.fullmatch(r'[0-9]{1,4}', resize_percent):
            raise ValueError('Invalid percentage value')

        value = int(resize_percent)
        if not 1 <= value <= 1000:
            raise ValueError(
                'Percentage must be between 1 and 1000'
            )

        dialog.fields['method'].setCurrentIndex(
            dialog.fields['method'].findData('percent')
        )
        dialog.fields['percent'].setValue(value)
        dialog.refresh()

    if resize_resume is not None:
        import re

        percentage = re.fullmatch(
            r'([0-9]{1,4})%', resize_resume
        )
        dimensions = re.fullmatch(
            r'([1-9][0-9]*)x([1-9][0-9]*)([!>]?)',
            resize_resume,
        )

        if percentage:
            value = int(percentage.group(1))
            if not 1 <= value <= 1000:
                raise ValueError(
                    'Invalid saved Resize percentage'
                )

            dialog.fields['method'].setCurrentIndex(
                dialog.fields['method'].findData('percent')
            )
            dialog.fields['percent'].setValue(value)

        elif dimensions:
            width = int(dimensions.group(1))
            height = int(dimensions.group(2))
            suffix = dimensions.group(3)

            if not (
                1 <= width <= 100000
                and 1 <= height <= 100000
            ):
                raise ValueError(
                    'Invalid saved Resize dimensions'
                )

            method = 'exact' if suffix == '!' else 'fit'

            dialog.fields['method'].setCurrentIndex(
                dialog.fields['method'].findData(method)
            )
            dialog.fields['width'].setValue(width)
            dialog.fields['height'].setValue(height)

            if method == 'fit':
                dialog.fields['upscale'].setChecked(
                    suffix != '>'
                )
        else:
            raise ValueError(
                'Unsupported saved Resize geometry'
            )

        dialog.refresh()

    if resize_resume_filter is not None:
        index = dialog.fields['resize_filter'].findData(
            resize_resume_filter
        )
        if index < 0:
            raise ValueError(
                'Invalid saved Resize resampling algorithm'
            )

        dialog.fields['resize_filter'].setCurrentIndex(index)
        dialog.refresh()

    if initial is not None: dialog.fields['mode'].setCurrentIndex(dialog.fields['mode'].findData(initial)); dialog.refresh()
    if kind == 'convert':
        dialog.fields['strip'].setChecked(False)
    if dialog.exec()!=QDialog.Accepted: return 130 if kind in ('compress','resize','convert','copyright','strip','rename','rotate') else 1
    if kind=='compress':
        import os
        approved=[]

        for path in dialog.compress_eligible:
            info=os.lstat(path)
            stamp=(
                info.st_dev,info.st_ino,info.st_size,
                info.st_mtime_ns,info.st_ctime_ns
            )
            if stamp!=dialog.header_stamps[path]:
                raise ValueError(
                    'Image changed after compression review: '
                    +Path(path).name
                )
            approved.extend((
                path,':'.join(map(str,stamp))
            ))

        dialog.values.extend(approved)

    Path(result).write_bytes(b''.join(v.encode()+b'\0' for v in dialog.values)); return 0


if __name__=='__main__': raise SystemExit(main())
