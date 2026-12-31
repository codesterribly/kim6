"""Lazy Qt preview and review widgets extracted from kim_preview.py."""
import copy
from dataclasses import field
import os
from pathlib import Path
import sys
import time


def qt_classes():
    from kim_plan_validation import verify_plan as _verify_plan
    from kim_preview import (
        STRIP_MODE_EXPLANATIONS,
        STRIP_MODE_LABELS,
        STRIP_MODE_SHORT_NOTES,
        approve_recipe_review,
        approve_reviewed_subset,
        build_plan,
        confirm_frozen_review,
        conversion_action_text,
        conversion_encoder_suffix,
        convert_approval_plan,
        exclusion_eligible,
        fit_review_table,
        format_plan_row,
        identity,
        review_icon,
        review_row_style,
        reviewed_inventory,
        svg_review_thumbnail,
        trace_milestone,
    )
    from PySide6.QtCore import QThread,Signal,Qt,QSize,QTimer
    from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QLabel,QTableWidget,QTableWidgetItem,QHeaderView,QAbstractItemView,
                                  QDialog,QComboBox,QPlainTextEdit,QSizePolicy)

    from kim_review_ui import (DestinationControls, clamp_review_geometry, remember_dialog_size,
                               review_buttons, review_title, ReviewTableControls,
                               REVIEW_ENTRY_ROLE, REVIEW_STATUS_ROLE,
                               RecipeReviewSummary, configure_review_columns,
                               save_review_columns)

    class PreviewView(QWidget):
        def __init__(self, parent=None, *, original_cache=None):
            super().__init__(parent); layout=QVBoxLayout(self); layout.setContentsMargins(0,0,0,0)
            self.summary=QLabel('Inspecting selected images…'); self.summary.setTextFormat(Qt.PlainText); self.summary.setWordWrap(True); layout.addWidget(self.summary)
            self.recipe_summary = RecipeReviewSummary(self)
            layout.addWidget(self.recipe_summary)
            self._review_column_operation = None

            self.table=QTableWidget(0,5); self.table.setWordWrap(False); self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
            self.table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel); self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
            self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
            self.table_controls = ReviewTableControls(self.table, self)
            self.table_controls.setEnabled(False)
            layout.addWidget(self.table_controls)
            layout.addWidget(self.table)
            self.table.setIconSize(QSize(84, 64))

            self.rights_issue = QLabel(self)
            self.rights_issue.setWordWrap(True)
            self.rights_issue.setTextFormat(Qt.PlainText)
            self.rights_issue.setTextInteractionFlags(
                Qt.TextSelectableByMouse
            )
            self.rights_issue.setMinimumHeight(0)
            self.rights_issue.setMaximumHeight(160)
            self.rights_issue.setAlignment(
                Qt.AlignLeft | Qt.AlignVCenter
            )
            self.rights_issue.hide()
            layout.addWidget(self.rights_issue)

            self.table.itemSelectionChanged.connect(
                self.show_rights_issue
            )

            self.impact_details = QPlainTextEdit(self)
            self.impact_details.setReadOnly(True)
            metrics = self.impact_details.fontMetrics()
            self.impact_details.setMinimumHeight(
                metrics.lineSpacing() * 3 + 16
            )
            self.impact_details.setMaximumHeight(
                metrics.lineSpacing() * 6 + 24
            )
            self.impact_details.setPlaceholderText(
                'Select an image to review conversion impacts.'
            )
            from PySide6.QtWidgets import QPushButton

            self.impact_details_button = QPushButton(
                'Show details', self
            )
            self.impact_details_button.setAutoDefault(False)
            self.impact_details_button.setCheckable(True)
            self.impact_details_button.hide()

            layout.addWidget(
                self.impact_details_button, 0, Qt.AlignLeft
            )

            layout.addWidget(self.impact_details)
            self.impact_details.hide()

            self.impact_details_button.toggled.connect(
                self.toggle_impact_details
            )

            self.plan = None
            self._conversion_rows = []
            self.table.itemSelectionChanged.connect(
                self.show_conversion_impacts
            )

            self._progressive_items = None
            self._progressive_context = None

            from kim_image_cache import OriginalImageCache
            from kim_review_ui import InventoryThumbnailScheduler

            self._original_cache = (
                original_cache if original_cache is not None
                else OriginalImageCache()
            )
            self._thumbnail_source_role = Qt.UserRole + 3

            def _render_review_thumbnail(path, _payload):
                if Path(path).suffix.lower() == '.svg':
                    return svg_review_thumbnail(path, QSize(84, 64))
                expected = tuple(identity(path))
                image = self._original_cache.thumbnail(
                    path, expected[:5], QSize(84, 64)
                )
                if tuple(identity(path)) != expected:
                    raise ValueError('Image changed during preview')
                return image, expected

            def _apply_review_thumbnail(path, item, value, error):
                if value is not None:
                    image, stamp = value
                    if image is not None and not image.isNull():
                        try:
                            if tuple(identity(path)) != tuple(stamp):
                                raise ValueError('Image changed during preview')
                            skipped = item.data(REVIEW_STATUS_ROLE) == 'skip'
                            strip_review = bool(
                                self.plan and self.plan.get('operation') == 'strip'
                            )
                            item.setIcon(
                                review_icon(image, skipped and not strip_review)
                            )
                            trace_milestone("gui.first_preview_ready")
                        except (OSError, ValueError) as exc:
                            item.setToolTip(
                                item.toolTip()
                                + chr(10)
                                + 'Preview unavailable: '
                                + str(exc)
                            )
                elif error:
                    item.setToolTip(
                        item.toolTip()
                        + chr(10)
                        + 'Preview unavailable: '
                        + error
                    )
                return True

            self._thumbnail_scheduler = InventoryThumbnailScheduler(
                self.table,
                self,
                render_fn=_render_review_thumbnail,
                apply_fn=_apply_review_thumbnail,
                key_fn=lambda item: item.data(self._thumbnail_source_role),
                buffer=2,
                fallback_rows=6,
                interval_ms=20,
            )

            self.table.horizontalHeader().sortIndicatorChanged.connect(
                self.resume_thumbnails
            )
            self.table.model().layoutChanged.connect(
                self.resume_thumbnails
            )

            for control in self.table_controls.findChildren(QComboBox):
                control.currentIndexChanged.connect(
                    self.resume_thumbnails
                )


        def toggle_impact_details(self, expanded):
            self.impact_details_button.setText(
                'Hide details' if expanded else 'Show details'
            )
            if self.plan and self.plan.get('operation') == 'strip':
                self.show_strip_details()
            else:
                self.show_conversion_impacts()

        def show_strip_details(self):
            if not self.plan or self.plan.get('operation') != 'strip':
                self.impact_details.clear()
                self.impact_details.hide()
                return

            lines = []
            for entry in self.plan.get('entries', ()):
                name = Path(entry['source']).name
                if entry.get('status') == 'error':
                    reason = entry.get('error') or 'Cannot inspect this file.'
                    lines.append(f'{name}: Blocked — {reason}')
                for warning in entry.get('warnings') or ():
                    lines.append(f'{name}: Warning — {warning}')

            has_details = bool(lines)
            self.impact_details_button.setVisible(True)
            self.impact_details_button.setEnabled(has_details)
            expanded = has_details and self.impact_details_button.isChecked()
            self.impact_details.setVisible(expanded)
            if has_details:
                self.impact_details.setPlainText('\n'.join(lines))
            else:
                self.impact_details.clear()

        def show_conversion_impacts(self):
            if not self.plan or not self._conversion_rows:
                self.impact_details.clear()
                self.impact_details.hide()
                return

            operation = self.plan.get('operation')

            if operation not in ('convert', 'webexport'):
                self.impact_details.hide()
                return

            item = self.table.item(
                self.table.currentRow(), 0
            )

            if item is None:
                self.impact_details.clear()
                self.impact_details.hide()
                return

            entry_index = item.data(REVIEW_ENTRY_ROLE)

            if (
                not isinstance(entry_index, int)
                or not 0 <= entry_index < len(
                    self.plan['entries']
                )
            ):
                self.impact_details.clear()
                self.impact_details.hide()
                return

            entry = self.plan['entries'][entry_index]
            status = entry['status']

            notes = list(entry.get('warnings', []))
            if operation == 'convert' and status in ('skip', 'error'):
                notes = []

            batch_notes = []

            if operation == 'convert':
                from collections import Counter

                warning_counts = Counter(
                    warning
                    for image_entry in self.plan['entries']
                    if image_entry.get('status') == 'change'
                    for warning in set(
                        image_entry.get('warnings', [])
                    )
                )

                for warning, count in warning_counts.most_common():
                    if count > 1:
                        batch_notes.append(
                            f'{count} images: {warning}'
                        )

                # Repeated warnings are already represented
                # in the batch-level section.
                notes = [
                    warning for warning in notes
                    if warning_counts[warning] <= 1
                ]


            if status == 'pending':
                notes = ['Waiting for source inspection.']

            elif status == 'skip':
                notes.insert(
                    0,
                    'Skipped: ' + (
                        entry.get('skip_reason')
                        or 'No applicable change'
                    )
                )

            elif status == 'error':
                notes.insert(
                    0,
                    'Blocked: ' + (
                        entry.get('error')
                        or 'Source inspection failed'
                    )
                )

            if (
                not notes
                and not batch_notes
                and operation == 'convert'
            ):
                notes = [
                    'No additional conversion impacts identified '
                    'from inspected source information. '
                    'Final output verification still applies.'
                ]

            visible = bool(notes or batch_notes) and (
                operation == 'convert'
                or status in ('error', 'skip')
                or bool(entry.get('warnings'))
            )

            self.impact_details_button.show()
            expanded = self.impact_details_button.isChecked()

            self.impact_details.setVisible(
                visible and expanded
            )

            if visible:
                if operation == 'convert':
                    detail_lines = []

                    if batch_notes:
                        detail_lines.extend(
                            ['Batch conversion impacts:']
                            + batch_notes
                            + ['']
                        )

                    detail_lines.extend([
                        'Selected image: ' + Path(entry['source']).name,
                        'Source: ' + str(entry['source']),
                    ])

                    target = entry.get('target')

                    if status in ('skip', 'error'):
                        detail_lines.append('Planned output: No output')
                    elif target and status == 'change':
                        detail_lines.append(
                            'Planned output: ' + str(target)
                        )

                    if notes:
                        detail_lines.extend([''] + notes)

                    self.impact_details.setPlainText(
                        '\n'.join(detail_lines)
                    )
                else:
                    self.impact_details.setPlainText(
                        Path(entry['source']).name
                        + '\n'
                        + '\n'.join(notes)
                    )
            else:
                self.impact_details.clear()


        def cancel_thumbnails(self):
            """Clear item index and invalidate pending results before clearing rows."""
            self._thumbnail_scheduler.reset_inventory()

        def shutdown_thumbnails(self):
            """Finish the single active protected read before destruction."""
            self._thumbnail_scheduler.shutdown()

        def resume_thumbnails(self, *_):
            self._thumbnail_scheduler.schedule()

        def show_rights_issue(self):
            if (
                self.plan is None
                or self.plan['operation'] != 'copyright'
            ):
                return

            row = self.table.currentRow()

            def cell(column):
                item = (
                    self.table.item(row, column)
                    if row >= 0 else None
                )
                return item.text() if item else ''

            source_item = (
                self.table.item(row, 0)
                if row >= 0 else None
            )

            if source_item is None:
                self.rights_issue.hide()
                return

            field = cell(1)
            proposed = cell(3)
            status = cell(4)

            source = source_item.data(Qt.UserRole + 2)

            entry = next(
                (
                    item
                    for item in self.plan['entries']
                    if item['source'] == source
                ),
                None,
            )

            if entry is None:
                self.rights_issue.hide()
                return

            field_lower = field.casefold()

            if field_lower.startswith('creator'):
                key, friendly = 'creator', 'Creator'
            elif field_lower.startswith('copyright'):
                key, friendly = 'notice', 'Copyright'
            elif field_lower.startswith('usage'):
                key, friendly = 'rights', 'Usage terms'
            else:
                key, friendly = None, field or 'Metadata'

            target = entry.get('target')
            config = self.plan['config']

            if status == 'Blocked':
                explanation = (
                    'Blocked: ' +
                    str(
                        entry.get('error')
                        or entry.get('skip_reason')
                        or 'The image cannot be processed safely.'
                    )
                )

            elif status == 'Skipped':
                explanation = (
                    friendly +
                    ': Unchanged. No update is needed '
                    'for this metadata field.'
                )

            elif status == 'Ready':
                if proposed == 'Set':
                    explanation = (
                        'Set the ' + friendly +
                        ' metadata field'
                    )
                elif proposed == 'Replace':
                    explanation = (
                        'Replace the existing ' +
                        friendly + ' metadata field'
                    )
                else:
                    explanation = (
                        'Update the ' + friendly +
                        ' metadata field'
                    )

                if ' (' in field and field.endswith(')'):
                    representation = field.rsplit(
                        ' (', 1
                    )[1][:-1]
                    explanation += ' in ' + representation

                value = (
                    str(config.get(key, ''))
                    if key else ''
                )

                if value:
                    if '{YEAR}' in value:
                        explanation += (
                            '. The {YEAR} placeholder will '
                            'be resolved using this image’s '
                            'capture year or the configured fallback'
                        )
                    else:
                        explanation += ' to: ' + value

                if target:
                    if target == source:
                        explanation += (
                            '. The reviewed target is the '
                            'original image.'
                        )
                    else:
                        explanation += (
                            '. A new copy will be created at '
                            + str(target) +
                            '. The original stays unchanged.'
                        )
                else:
                    explanation += '.'

            else:
                explanation = ''

            self.rights_issue.setText(explanation)
            self.rights_issue.setVisible(bool(explanation))

        def prepare_progressive_table(self, operation='convert'):
            if operation not in ('convert', 'webexport', 'strip'):
                raise ValueError('Unsupported progressive review operation')

            self.table.setColumnCount(5)
            self.table.setHorizontalHeaderLabels((
                'Original',
                'Planned',
                'Metadata found' if operation == 'strip' else 'Destination',
                'Action',
                'Status',
            ))

            if self._review_column_operation != operation:
                settings_name = {
                    'webexport': 'WebExportReview',
                    'convert': 'ConvertReview',
                    'strip': 'StripReviewV3',
                }[operation]

                defaults = (
                    [280, 240, 190, 170, 88]
                    if operation == 'strip'
                    else [340, 300, 180, 175, 100]
                )

                configure_review_columns(
                    self.table, settings_name, defaults,
                    adaptive=True,
                    compact_columns=(3, 4),
                )

                self._review_column_operation = operation

            self.table.setColumnHidden(
                2, operation != 'strip'
            )
            self.table.verticalHeader().hide()


        def begin_progressive_inspection(
            self, files, config, policy, operation='convert'
        ):
            self.cancel_thumbnails()
            self.table_controls.begin_population()

            self._progressive_items = []
            self._progressive_context = {
                'operation': operation,
                'config': dict(config),
            }

            entries = [
                {
                    'source': str(path),
                    'status': 'pending',
                    'warnings': [],
                    'rows': [],
                }
                for path in files
            ]

            # This is presentation-only state. The dialog's
            # authoritative approval plan remains unset.
            self.plan = {
                'operation': operation,
                'policy': policy,
                'total': len(files),
                'config': dict(config),
                'entries': entries,
            }

            self._conversion_rows = entries
            self.impact_details.setVisible(
                self.impact_details_button.isChecked()
            )

            control = self.table_controls.status

            if control.findData('pending') < 0:
                control.addItem('Pending', 'pending')

            self.table.setUpdatesEnabled(False)

            try:
                self.table.clearContents()
                self.prepare_progressive_table(operation)
                self.table.setRowCount(len(files))

                for index, path in enumerate(files):
                    items = []

                    for column, value in enumerate((
                        Path(path).name,
                        '',
                        '',
                        '',
                        'Pending',
                    )):
                        item = QTableWidgetItem(value)
                        item.setData(REVIEW_ENTRY_ROLE, index)
                        item.setData(REVIEW_STATUS_ROLE, 'pending')
                        item.setToolTip(str(path))

                        self.table.setItem(index, column, item)
                        items.append(item)

                    self.table.setRowHeight(index, 76)
                    self._progressive_items.append(tuple(items))

                    source_path = str(path)
                    items[0].setData(self._thumbnail_source_role, source_path)
                    self._thumbnail_scheduler.bind_item(source_path, items[0])
            finally:
                self.table.setUpdatesEnabled(True)

            self.table_controls.finish_population()

            if self.table.rowCount() and self.table.currentRow() < 0:
                self.table.selectRow(0)

            self.summary.setText(
                f'Inspecting images: 0 of {len(files):,} (0%)'
            )

            self.show_conversion_impacts()
            self.resume_thumbnails()

        def resume_progressive_review(
            self, files, config, operation,
        ):
            """Reuse existing rows and thumbnails for a new destination."""
            if self.plan is None:
                return False

            entries = self.plan.get('entries', [])

            if (
                len(entries) != len(files)
                or self.table.rowCount() != len(files)
                or self.plan.get('operation') != operation
                or any(
                    entry['source'] != str(path)
                    for entry, path in zip(entries, files)
                )
            ):
                return False

            items = [None] * len(files)

            for row in range(self.table.rowCount()):
                original = self.table.item(row, 0)

                if original is None:
                    return False

                index = original.data(REVIEW_ENTRY_ROLE)

                if (
                    type(index) is not int
                    or not 0 <= index < len(files)
                    or items[index] is not None
                ):
                    return False

                columns = tuple(
                    self.table.item(row, column)
                    for column in range(5)
                )

                if any(item is None for item in columns):
                    return False

                items[index] = columns

            if any(item is None for item in items):
                return False

            self._progressive_items = items
            self._progressive_context = {
                'operation': operation,
                'config': dict(config),
            }

            self.show_conversion_impacts()

            self.summary.setText(
                'Updating destination and output filenames…'
            )

            return True

        def progressive_entry_values(self, entry):
            """Map an inspected record to the shared review columns."""
            status = entry['status']
            context = self._progressive_context
            operation = context['operation']
            config = context['config']

            if operation == 'strip':
                return tuple(
                    format_plan_row(entry, config['mode'])
                )

            if status == 'change':
                planned = Path(entry['target']).name
                destination = str(Path(entry['target']).parent)
            elif status == 'skip':
                planned = '(no output)'
                destination = 'No output'
            else:
                planned = '(no output)'
                destination = 'No output'

            action = ''

            if status != 'error':
                if operation == 'convert':
                    action = conversion_action_text(
                        entry.get('input_format'),
                        config['format'],
                        config if status == 'change' else None,
                    )
                elif operation == 'webexport':
                    action = entry.get('action_text', '')

            return (
                Path(entry['source']).name,
                planned,
                destination,
                action,
                {
                    'change': 'Ready',
                    'skip': 'Skipped',
                    'error': 'Blocked',
                }[status],
            )

        def update_progressive_entries(self, updates):
            if self._progressive_items is None:
                return

            # Stable item references remain valid while sorting
            # changes their displayed row positions. Avoid toggling
            # sort/filter state on every batch when unsorted & unfiltered.
            needs_reconcile = (
                self.table_controls.sort_column >= 0
                or self.table_controls._has_hidden_rows
                or bool(self.table_controls.status.currentData())
            )
            if needs_reconcile:
                self.table_controls.begin_population()
            self.table.setUpdatesEnabled(False)

            try:
                from PySide6.QtGui import QBrush
                default_brush = QBrush()

                for index, entry in updates:
                    if not 0 <= index < len(self._progressive_items):
                        raise ValueError('Invalid inspection record index')

                    previous = self.plan['entries'][index]

                    if previous == entry:
                        continue

                    self.plan['entries'][index] = entry

                    items = self._progressive_items[index]
                    status = entry['status']

                    tooltip = '\n'.join(filter(None, [
                        entry['source'],
                        entry.get('error', ''),
                        entry.get('skip_reason', ''),
                        *entry.get('warnings', []),
                    ]))

                    for item, value in zip(
                        items, self.progressive_entry_values(entry)
                    ):
                        if item.text() != value:
                            item.setText(value)
                        if item.toolTip() != tooltip:
                            item.setToolTip(tooltip)
                        if item.data(REVIEW_STATUS_ROLE) != status:
                            item.setData(REVIEW_STATUS_ROLE, status)

                    for item in items:
                        item.setForeground(default_brush)
                        item.setBackground(default_brush)

            finally:
                self.table.setUpdatesEnabled(True)
                if needs_reconcile:
                    self.table_controls.finish_population()

            self.show_conversion_impacts()
            self.resume_thumbnails()

        def finish_progressive_inspection(self, plan):
            entries = plan['entries']

            if len(entries) != len(self._progressive_items):
                raise ValueError(
                    'Inspection inventory changed; review again.'
                )

            # Final cross-image validation may change provisional
            # statuses. Reconcile from the authoritative plan.
            self.update_progressive_entries(enumerate(entries))

            self.plan = plan
            self._conversion_rows = entries
            self._progressive_items = None
            self._progressive_context = None

            control = self.table_controls.status
            pending = control.findData('pending')

            if pending >= 0:
                if control.currentData() == 'pending':
                    control.setCurrentIndex(control.findData(''))

                control.removeItem(pending)

            self.table_controls.apply_filter()
            self.show_conversion_impacts()
            self.resume_thumbnails()

        def show_plan(self, plan):
            self.recipe_summary.set_recipe(
                plan.get('recipe')
                or plan.get('config', {}).get('recipe')
            )

            progressive = plan['operation'] in (
                'convert', 'webexport', 'strip'
            )

            if progressive:
                if (
                    self._progressive_items is None
                    or len(self._progressive_items) != len(plan['entries'])
                ):
                    self.begin_progressive_inspection(
                        [entry['source'] for entry in plan['entries']],
                        plan.get('config', {}),
                        plan['policy'],
                        plan['operation'],
                    )
                self.finish_progressive_inspection(plan)
            else:
                self.plan = plan
                self.cancel_thumbnails()
                self.table_controls.begin_population()
                self.table.clearContents()

            operation = plan['operation']
            entries = plan['entries']

            self.rights_issue.clear()
            self.rights_issue.hide()

            self._conversion_rows = (
                entries if plan['operation'] in ('convert', 'webexport')
                else []
            )
            self.impact_details.setVisible(
                plan['operation'] in ('convert', 'webexport')
                and self.impact_details_button.isChecked()
            )

            ready = sum(
                e['status'] == 'change' for e in entries
            )
            skipped = sum(
                e['status'] == 'skip' for e in entries
            )
            blocked = sum(
                e['status'] == 'error' for e in entries
            )
            warnings = sum(
                bool(e['warnings']) for e in entries
            )

            labels = {
                'rename': 'Rename Images',
                'convert': 'Convert Format',
                'webexport': 'Web Export',
                'copyright': 'Set creator/copyright/usage',
                'strip': 'Remove Metadata',
                'date': 'Image Capture Dates',
                'location': 'Image Location Tools',
            }

            name = labels[operation]

            if operation == 'location':
                from kim_location import TITLES
                name = TITLES[plan['config']['kind']]

            elif operation == 'date':
                name = {
                    'set': 'Set Image Capture Date',
                    'shift': 'Adjust Image Capture Date',
                    'exif-to-file': 'Set File Date from Image Capture Date',
                    'file-to-exif': 'Set Image Capture Date',
                    'set-file': 'Set File Modification Date',
                    'reference-to-exif': 'Set Image Capture Date',
                    'reference-to-file': 'Set File Modification Date',
                }[plan['config']['kind']]

            elif operation == 'convert':
                fmt = plan['config']['format'].lower()
                display_format = {
                    'webp': 'WebP',
                    'heic': 'HEIC',
                    'heif': 'HEIF',
                    'avif': 'AVIF',
                    'jpeg': 'JPEG',
                    'jpg': 'JPEG',
                    'tif': 'TIFF',
                    'tiff': 'TIFF',
                    'jp2': 'JPEG 2000',
                    'jxl': 'JPEG XL',
                }.get(fmt, fmt.upper())
                name = 'Convert to ' + display_format

            elif operation == 'webexport':
                name += ' - ' + plan['config']['format'].upper()

            elif operation == 'strip':
                name += ' - ' + STRIP_MODE_LABELS[plan['config']['mode']]

            if operation == 'strip':
                parts = [f'{ready} Ready']
                if skipped:
                    parts.append(f'{skipped} Skipped')
                if warnings:
                    parts.append(f'{warnings} Warning' + ('s' if warnings != 1 else ''))
                if blocked:
                    parts.append(f'{blocked} Blocked')
                policy_note = (
                    'Originals untouched.'
                    if plan['policy'] == 'create'
                    else 'Selected originals will be replaced.'
                )
                summary = '; '.join(parts) + '. ' + policy_note
            else:
                if plan['policy'] == 'create':
                    policy = (
                        'Create renamed copies'
                        if operation == 'rename'
                        else 'Create new files (originals untouched)'
                    )
                else:
                    policy = (
                        'Rename selected originals'
                        if operation == 'rename'
                        else 'Explicitly approved replacement'
                    )

                counts = [
                    f'Selected: {plan["total"]}',
                    f'Ready: {ready}',
                ]

                for label, count in (
                    ('Skipped', skipped),
                    ('Warnings', warnings),
                    ('Blocked', blocked),
                ):
                    if count:
                        counts.append(f'{label}: {count}')

                summary = (
                    (
                        name
                        if operation in ('convert', 'webexport')
                        and plan['policy'] == 'create'
                        else f'{name}: {policy}'
                    )
                    + '\n'
                    + '   '.join(counts)
                )

                if not ready and not blocked:
                    summary += (
                        '\nNo selected files require this operation.'
                    )

                partial_convert = (
                    operation in ('convert', 'webexport')
                    and plan['policy'] == 'create'
                )

                if partial_convert and (blocked or skipped):
                    summary += '\nOnly ready images will be processed.'

            if operation in ('rename', 'convert'):
                parts = [f'{ready} Ready']

                if skipped:
                    parts.append(f'{skipped} Skipped')

                if warnings:
                    parts.append(
                        f'{warnings} Warning'
                        + ('s' if warnings != 1 else '')
                    )

                if blocked:
                    parts.append(f'{blocked} Blocked')

                policy_note = (
                    'Originals untouched.'
                    if plan['policy'] == 'create'
                    else 'Selected originals will be changed.'
                )

                summary = '; '.join(parts) + '. ' + policy_note

                if operation == 'convert':
                    summary = name + chr(10) + summary

                if operation == 'convert' and (blocked or skipped):
                    summary += chr(10) + 'Only ready images will be processed.'

                self.summary.setMinimumHeight(0)
                self.summary.setMaximumHeight(16777215)
                self.summary.setSizePolicy(
                    QSizePolicy.Preferred,
                    QSizePolicy.Maximum,
                )
                self.summary.setAlignment(Qt.AlignLeft | Qt.AlignTop)

            self.summary.setText(summary)

            if progressive:
                self.show_conversion_impacts()
                return

            if operation == 'rename':
                headings = (
                    'Current',
                    'Proposed',
                    'Destination',
                    'Status',
                )

            elif operation == 'convert':
                headings = (
                    'Original',
                    'Planned',
                    'Destination',
                    'Action',
                    'Status',
                )

            elif operation == 'strip':
                headings = (
                    'Original',
                    'Planned',
                    'Metadata found',
                    'Action',
                    'Status',
                )

            elif operation == 'copyright':
                headings = (
                    'Filename',
                    'Field',
                    'Current',
                    'Proposed',
                    'Status',
                )

            else:
                headings = (
                    'Current filename',
                    'Field or category',
                    'Current value',
                    'Proposed change',
                    'Status',
                )

            self.table.setColumnCount(len(headings))
            self.table.setHorizontalHeaderLabels(headings)

            self.table.setColumnHidden(
                2, operation in ('convert', 'webexport')
            )


            self.table.setRowCount(
                len(entries)
                if operation == 'strip'
                else sum(
                    max(
                        1,
                        sum(
                            bool(plan['config'].get(key))
                            for key in ('creator', 'notice', 'rights')
                        ),
                    )
                    if operation == 'copyright'
                    and entry['status'] == 'error'
                    else len(entry['rows'])
                    for entry in entries
                )
            )

            ordinary_column_names = {
                'rename': ('RenameReviewV2', [280, 190, 175, 90], (3,)),
                'date': ('DateReviewV2', [280, 150, 190, 230, 90], (4,)),
                'strip': ('StripReviewV3', [280, 240, 190, 170, 90], (4,)),
                'copyright': ('CopyrightReviewV1', [260, 240, 110, 110, 90], (4,)),
                'convert': ('ConvertReview', [280, 230, 200, 95, 90], (3, 4)),
            }

            ordinary_spec = ordinary_column_names.get(operation)

            if ordinary_spec:
                from kim_review_ui import (
                    configure_image_review_table,
                )

                settings_name, default_widths, compact_cols = ordinary_spec

                configure_image_review_table(
                    self.table,
                    settings_name,
                    default_widths,
                    compact_columns=compact_cols,
                )

            row = 0

            for entry_index, entry in enumerate(entries):
                status = entry['status']

                status_label = {
                    'change': 'Ready',
                    'skip': 'Skipped',
                    'error': 'Blocked',
                }[status]

                if operation == 'copyright':
                    tooltip = '\n'.join(filter(None, [
                        entry['source'],
                        entry.get('error', ''),
                        entry.get('skip_reason', ''),
                        *entry['warnings'],
                    ]))
                else:
                    tooltip = '\n'.join(filter(None, [
                        entry['source'],
                        entry.get('error', ''),
                        entry.get('skip_reason', ''),
                        *entry['warnings'],
                        *(
                            ' | '.join(
                                str(value)
                                for value in values
                            )
                            for values in entry['rows']
                        ),
                    ]))

                if operation in ('strip', 'copyright') and entry['status'] == 'change':
                    tooltip += '\nOutput file: ' + entry['target']

                if operation == 'strip':
                    rows = [
                        format_plan_row(
                            entry,
                            plan['config']['mode'],
                        )
                    ]

                elif operation == 'rename':
                    rows = [
                        [
                            values[0],
                            values[1],
                            values[2],
                            status_label,
                        ]
                        for values in entry['rows']
                    ]

                elif operation == 'convert':
                    # Simplify display text, not the approved plan.
                    # Full diagnostics remain available in the tooltip
                    # and selected-image details.
                    output_format = plan['config']['format'].upper()
                    input_format = str(
                        entry.get('input_format') or 'Image'
                    ).upper()
                    action_text = (
                        f'{input_format} - {output_format}'
                    )
                    if status == 'change':
                        action_text += conversion_encoder_suffix(plan['config'])
                    rows = [
                        [
                            values[0],
                            values[1],
                            'No output' if status == 'skip'
                            else values[2],
                            action_text if status != 'error'
                            else values[3],
                            status_label,
                        ]
                        for values in entry['rows']
                    ]

                elif operation == 'copyright':
                    rows = []

                    if status == 'error':
                        requested = [
                            ('creator', 'Creator'),
                            ('notice', 'Copyright'),
                            ('rights', 'Usage terms'),
                        ]

                        for key, field_name in requested:
                            if plan['config'].get(key):
                                rows.append([
                                    Path(entry['source']).name,
                                    field_name,
                                    '',
                                    '',
                                    'Blocked',
                                ])

                        if not rows:
                            rows.append([
                                Path(entry['source']).name,
                                'Rights metadata',
                                '',
                                '',
                                'Blocked',
                            ])
                    else:
                        for values in entry['rows']:
                            original_field = str(values[1])

                            field_name = original_field.split(
                                ' (', 1
                            )[0]

                            tag = (
                                original_field.split(' (', 1)[1]
                                .rstrip(')')
                                if ' (' in original_field
                                else ''
                            )

                            current = (
                                'Absent'
                                if values[2] == '(absent)'
                                else 'Present'
                            )

                            planned_state = str(values[4])

                            if planned_state in (
                                'Already correct',
                                'Preserve unchanged',
                            ):
                                planned = 'Unchanged'
                            elif planned_state == 'Set / replace':
                                planned = (
                                    'Set'
                                    if current == 'Absent'
                                    else 'Replace'
                                )
                            else:
                                raise ValueError(
                                    'Unexpected rights plan state: '
                                    + planned_state
                                )

                            if tag:
                                field_name += ' (' + tag + ')'

                            rows.append([
                                str(values[0]),
                                field_name,
                                current,
                                planned,
                                status_label,
                            ])
                else:
                    rows = [
                        list(values)
                        for values in entry['rows']
                    ]

                for values in rows:
                    if (
                        operation not in (
                            'rename', 'convert', 'strip',
                            'copyright'
                        )
                        and entry['warnings']
                    ):
                        values[-1] += (
                            '\n' + '\n'.join(entry['warnings'])
                        )

                    for column, value in enumerate(values):
                        item = QTableWidgetItem(str(value))
                        item.setToolTip(str(value) + chr(10) + tooltip)
                        item.setData(REVIEW_ENTRY_ROLE, entry_index)
                        item.setData(REVIEW_STATUS_ROLE, status)

                        if operation == 'copyright':
                            item.setData(
                                Qt.UserRole + 2,
                                entry['source'],
                            )

                        if operation == 'copyright':
                            item.setData(
                                Qt.UserRole,
                                entry.get('error', '')
                                if status == 'error'
                                else '',
                            )

                        self.table.setItem(
                            row, column, item
                        )

                    self.table.setRowHeight(
                        row,
                        76 if operation in (
                            'strip', 'convert'
                        ) else 30,
                    )

                    review_row_style(
                        self.table,
                        row,
                        status == 'skip' and operation != 'strip',
                    )

                    if operation in ('strip', 'convert'):
                        source_item = self.table.item(row, 0)
                        if source_item is not None:
                            source_item.setData(
                                self._thumbnail_source_role,
                                entry['source'],
                            )
                            self._thumbnail_scheduler.bind_item(
                                entry['source'], source_item
                            )

                    if operation == 'convert':
                        self._conversion_rows.append(entry)

                    row += 1

            fit_review_table(self.table)

            if operation == 'copyright' and self.table.rowCount():
                first_blocked = next(
                    (
                        index
                        for index in range(self.table.rowCount())
                        if self.table.item(index, 4)
                        and self.table.item(index, 4).text()
                        == 'Blocked'
                    ),
                    0,
                )
                self.table.selectRow(first_blocked)
                self.show_rights_issue()

            if operation == 'convert' and self._conversion_rows:
                self.table.selectRow(0)
                self.show_conversion_impacts()

            self.table_controls.finish_population()

            if operation == 'strip':
                distinct_statuses = {e['status'] for e in entries}
                multiple_statuses = len(distinct_statuses) > 1

                if not multiple_statuses:
                    self.table_controls.status.setCurrentIndex(0)

                self.table_controls.setVisible(True)
                self.table_controls.status.setEnabled(multiple_statuses)

                self.impact_details_button.setChecked(False)
                self.impact_details_button.setText('Show details')
                self.show_strip_details()

                self.table.setMinimumHeight(150)
                self.table.setMaximumHeight(16777215)
                self.table.setSizePolicy(
                    QSizePolicy.Expanding,
                    QSizePolicy.Expanding,
                )

                self.layout().setSpacing(6)

                adaptive = getattr(self.table, '_adaptive_columns', None)
                if adaptive is not None:
                    adaptive.fit()

            if operation in ('strip', 'convert'):
                self.resume_thumbnails()



    class RightsReviewTree(QWidget):
        """Group reviewed rights assignments without modifying the plan."""

        def __init__(self, parent=None):
            super().__init__(parent)

            from PySide6.QtWidgets import (
                QTreeWidget, QTreeWidgetItem,
            )

            self.item_type = QTreeWidgetItem
            layout = QVBoxLayout(self)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(4)

            controls = QHBoxLayout()
            controls.addWidget(QLabel('Show:'))

            self.filter = QComboBox()

            for label, state in (
                ('All images', ''),
                ('Ready images', 'change'),
                ('Unchanged images', 'skip'),
                ('Blocked images', 'error'),
            ):
                self.filter.addItem(label, state)

            controls.addWidget(self.filter, 1)
            layout.addLayout(controls)

            self.tree = QTreeWidget(self)
            self.tree.setColumnCount(4)
            self.tree.setHeaderLabels([
                'Image / field',
                'Current',
                'Proposed',
                'Status',
            ])

            self.tree.setRootIsDecorated(True)
            self.tree.setAlternatingRowColors(True)
            self.tree.setUniformRowHeights(True)
            self.tree.setWordWrap(False)
            self.tree.setMinimumHeight(180)

            self.tree.setHorizontalScrollMode(
                QAbstractItemView.ScrollPerPixel
            )
            self.tree.setVerticalScrollMode(
                QAbstractItemView.ScrollPerPixel
            )
            self.tree.setSizePolicy(
                QSizePolicy.Expanding,
                QSizePolicy.Expanding,
            )

            header = self.tree.header()
            header.setStretchLastSection(False)
            header.setSectionResizeMode(
                QHeaderView.Interactive
            )

            self.tree.setColumnWidth(0, 300)
            self.tree.setColumnWidth(1, 220)
            self.tree.setColumnWidth(2, 330)
            self.tree.setColumnWidth(3, 110)

            header.setSectionResizeMode(
                2, QHeaderView.Stretch
            )

            layout.addWidget(self.tree, 1)

            self.filter.currentIndexChanged.connect(
                self.apply_filter
            )

        def clear(self):
            self.tree.clear()

        def add_item(self, parent, values):
            item = self.item_type(
                [str(value) for value in values]
            )

            if parent is None:
                self.tree.addTopLevelItem(item)
            else:
                parent.addChild(item)

            for column, value in enumerate(values):
                item.setToolTip(column, str(value))

            return item

        def apply_filter(self, *_):
            state = self.filter.currentData()

            for index in range(
                self.tree.topLevelItemCount()
            ):
                item = self.tree.topLevelItem(index)
                item.setHidden(
                    bool(state)
                    and item.data(0, Qt.UserRole) != state
                )

        @staticmethod
        def summarize(values):
            distinct = list(dict.fromkeys(values))

            if not distinct:
                return ''

            if len(distinct) == 1:
                return distinct[0]

            return 'Mixed values'

        def show_plan(self, plan):
            self.tree.setUpdatesEnabled(False)

            try:
                self.clear()

                entries = plan['entries']

                for entry in entries:
                    source = entry['source']
                    target = entry.get('target')
                    state = entry['status']

                    status = {
                        'change': 'Ready',
                        'skip': 'Unchanged',
                        'error': 'Blocked',
                    }.get(state, state)

                    image = self.add_item(None, (
                        Path(source).name,
                        '',
                        '',
                        status,
                    ))

                    image.setData(0, Qt.UserRole, state)
                    image.setToolTip(0, source)

                    font = image.font(0)
                    font.setBold(True)
                    image.setFont(0, font)

                    if target:
                        output = self.add_item(image, (
                            'Output',
                            '',
                            Path(target).name,
                            '',
                        ))
                        output.setToolTip(2, target)

                    groups = {}

                    for row in entry.get('rows', ()):
                        if len(row) != 5:
                            raise ValueError(
                                'Unexpected rights review row.'
                            )

                        _, label, current, proposed, action = row

                        field, separator, representation = (
                            label.rpartition(' (')
                        )

                        if (
                            not separator
                            or not representation.endswith(')')
                        ):
                            field = label
                            representation = label
                        else:
                            representation = representation[:-1]

                        field = {
                            'Creator / Artist': 'Creator',
                            'Copyright Notice': 'Copyright',
                            'Usage Rights': 'Usage terms',
                        }.get(field, field)

                        groups.setdefault(field, []).append((
                            representation,
                            current,
                            proposed,
                            action,
                        ))

                    for field, representations in groups.items():
                        current = self.summarize([
                            value[1]
                            for value in representations
                        ])

                        proposed = self.summarize([
                            value[2]
                            for value in representations
                        ])

                        action = (
                            'Set / replace'
                            if any(
                                value[3] == 'Set / replace'
                                for value in representations
                            )
                            else 'Unchanged'
                        )

                        group = self.add_item(image, (
                            f'{field} ({len(representations)})',
                            current,
                            proposed,
                            action,
                        ))

                        for representation in representations:
                            self.add_item(
                                group, representation
                            )

                    if entry.get('error'):
                        error = entry['error']

                        self.add_item(image, (
                            'Blocked reason',
                            '',
                            error,
                            'Blocked',
                        ))

                        image.setToolTip(3, error)

                    for warning in entry.get('warnings', ()):
                        self.add_item(image, (
                            'Warning',
                            '',
                            warning,
                            '',
                        ))

                    image.setExpanded(
                        len(entries) == 1
                        or state == 'error'
                    )

                self.apply_filter()

            finally:
                self.tree.setUpdatesEnabled(True)


    class PlanWorker(QThread):
        progress=Signal(int,int,str)
        entries_ready=Signal(object)
        def __init__(self,operation,policy,files,config,seeds,parent,conversion_cache=None):
            super().__init__(parent)
            self.arguments=(operation,policy,files,config,seeds)
            self.plan=None
            self.error=None
            self.conversion_cache = dict(conversion_cache or {})

        def run(self):
            batch = []
            last_emit = time.monotonic()

            def flush():
                nonlocal last_emit

                if batch and not self.isInterruptionRequested():
                    self.entries_ready.emit(tuple(batch))
                    batch.clear()
                    last_emit = time.monotonic()

            def entry_ready(index, entry):
                batch.append((index, entry))

                if (
                    len(batch) >= 32
                    or time.monotonic() - last_emit >= 0.08
                ):
                    flush()

            progressive = self.arguments[0] in (
                'convert', 'webexport', 'strip'
            )

            try:
                self.plan=build_plan(
                    *self.arguments,
                    progress=(
                        (lambda *_: None)
                        if progressive else self.progress.emit
                    ),
                    cancelled=self.isInterruptionRequested,
                    conversion_cache=self.conversion_cache,
                    entry_ready=entry_ready if progressive else None,
                )

                flush()
            except Exception as exc:
                self.error=str(exc)

    class PreviewDialog(QDialog):
        def __init__(self, spec, parent=None, *, original_cache=None):
            super().__init__(parent)

            self.spec = spec = copy.deepcopy(spec)
            self.webexport_final_review = (
                spec['operation'] == 'webexport'
                and spec.get('webexport_final_review', False)
            )
            self.source_identities = {}
            self.plan = None
            self.failure = None
            self.worker = None
            self.closing = False
            self.pending = False
            self.destination_lifecycle = None
            self.destination_entry = None
            self.destination_controls = None
            self.back_button = None
            self.metadata_exclusion = None
            self.excluded_entries = []
            self.webexport_comparison = None
            self.webexport_preview = None
            self.webexport_splitter = None

            if spec['operation'] in ('convert', 'webexport') and spec.get('seeds'):
                self.default_convert_seeds = [
                    str(Path(source).parent / Path(seed).name)
                    for source, seed in zip(
                        spec['files'], spec['seeds']
                    )
                ]
            else:
                self.default_convert_seeds = []

            review_titles = {
                'rename': 'Rename images',
                'convert': 'Convert',
                'webexport': 'Web Export',
                'copyright': 'Set creator/copyright/usage',
                'strip': 'Remove Metadata',
                'date': 'Set dates',
            }

            if spec['operation'] == 'location':
                from kim_location import TITLES
                action_title = TITLES[
                    spec['config']['kind']
                ].rstrip('…')
            else:
                action_title = review_titles[spec['operation']]

            self.setWindowTitle(review_title(action_title))

            if (
                spec['operation'] == 'webexport'
                and not self.webexport_final_review
            ):
                self.setWindowTitle('KIMng - Web Export - Settings')

            layout = QVBoxLayout(self)
            self.mode_select = None

            if spec['operation'] == 'strip':
                controls = QHBoxLayout()
                controls.addWidget(QLabel('Metadata to remove'))

                self.mode_select = QComboBox()

                for mode in ('gps', 'ai', 'all'):
                    self.mode_select.addItem(STRIP_MODE_LABELS[mode], mode)

                selected = self.mode_select.findData(
                    spec['config']['mode']
                )
                self.mode_select.setCurrentIndex(
                    max(0, selected)
                )
                self.mode_select.setEnabled(not spec.get('fixed_strip_mode', False))

                controls.addWidget(
                    self.mode_select, 1
                )
                layout.addLayout(controls)

                current_mode = self.mode_select.currentData() or 'all'
                self.strip_mode_note = QLabel(
                    STRIP_MODE_SHORT_NOTES.get(current_mode, '')
                )
                self.strip_mode_note.setToolTip(
                    STRIP_MODE_EXPLANATIONS.get(current_mode, '')
                )
                self.strip_mode_note.setWordWrap(True)
                layout.addWidget(self.strip_mode_note)

                profile_name = spec.get('config', {}).get('privacy_profile_name', '')
                if profile_name and profile_name != 'Preserve metadata':
                    self.privacy_profile_note = QLabel(
                        f'Initial removal mode proposed by: {profile_name}. '
                        'The selected removal mode determines what is removed.'
                    )
                    self.privacy_profile_note.setWordWrap(True)
                    layout.addWidget(self.privacy_profile_note)

            self.view = PreviewView(original_cache=original_cache)
            self.recipe_editor = None

            if (
                spec.get('config', {}).get('recipe')
                and not self.webexport_final_review
            ):
                self.view.recipe_summary.enable_recipe_editing(
                    self.edit_review_recipe
                )

            if spec['operation'] in ('convert', 'webexport'):
                table = self.view.table
                details = self.view.impact_details
                inventory_layout = self.view.layout()

                table.verticalHeader().hide()

                table.setMinimumHeight(230)
                table.setSizePolicy(
                    QSizePolicy.Expanding,
                    QSizePolicy.Expanding,
                )
                table.setVerticalScrollMode(
                    QAbstractItemView.ScrollPerPixel
                )

                details.setMinimumHeight(85)
                details.setMaximumHeight(145)
                details.setSizePolicy(
                    QSizePolicy.Expanding,
                    QSizePolicy.Fixed,
                )

                inventory_layout.setStretchFactor(table, 1)
                inventory_layout.setStretchFactor(details, 0)

                if spec['operation'] == 'webexport':
                    from PySide6.QtCore import QSettings
                    from PySide6.QtWidgets import QSplitter
                    from kim_review_ui import (
                        ImageReviewComparison,
                        RecipeReviewPreview,
                    )

                    self.webexport_comparison = ImageReviewComparison(self.view)
                    self.webexport_comparison.setMinimumHeight(180)
                    self.webexport_comparison.clear('Select an image')

                    table_index = inventory_layout.indexOf(table)
                    inventory_layout.removeWidget(table)

                    splitter = QSplitter(Qt.Vertical, self.view)
                    splitter.setChildrenCollapsible(False)
                    table.setMinimumHeight(160)
                    splitter.addWidget(table)
                    splitter.addWidget(self.webexport_comparison)
                    splitter.setStretchFactor(0, 1)
                    splitter.setStretchFactor(1, 1)
                    splitter.setSizes([280, 260])

                    saved_split = QSettings('KIMng', 'KIMng').value(
                        'WebExportReviewSplitterV1'
                    )
                    if saved_split:
                        try:
                            splitter.restoreState(saved_split)
                        except (TypeError, ValueError):
                            pass
                    # Guard against previously saved unusable preview allocations.
                    split_sizes = splitter.sizes()
                    if len(split_sizes) == 2 and sum(split_sizes) >= 360:
                        top_h, bottom_h = split_sizes
                        if bottom_h < 180 or top_h < 160:
                            half = sum(split_sizes) // 2
                            splitter.setSizes([max(160, half), max(180, sum(split_sizes) - max(160, half))])

                    inventory_layout.insertWidget(table_index, splitter, 1)
                    self.webexport_splitter = splitter
                    self.finished.connect(
                        lambda _: QSettings('KIMng', 'KIMng').setValue(
                            'WebExportReviewSplitterV1',
                            splitter.saveState(),
                        )
                    )

                    self.webexport_preview = RecipeReviewPreview(
                        self, self.webexport_comparison
                    )
                    table.itemSelectionChanged.connect(
                        self.update_webexport_preview
                    )

                self.view.impact_details_button.show()
                details.hide()

            self.view.recipe_summary.set_recipe(
                spec['config'].get('recipe')
            )

            if spec['operation'] in ('convert', 'webexport'):
                self.view.prepare_progressive_table(
                    spec['operation']
                )

            self.rights_tree = None

            if spec['operation'] == 'copyright':
                self.view.table.hide()
                self.view.table_controls.hide()
                self.view.rights_issue.hide()

                self.rights_tree = RightsReviewTree(self.view)

                self.view.layout().insertWidget(
                    1, self.rights_tree, 1
                )

                self.view.setSizePolicy(
                    QSizePolicy.Expanding,
                    QSizePolicy.Expanding,
                )

                layout.addWidget(self.view, 1)

                remember_dialog_size(
                    self,
                    'GroupedRightsReview',
                    QSize(1000, 540),
                )
            elif spec['operation'] in ('convert', 'webexport'):
                layout.addWidget(self.view, 1)
                self.view.summary.setSizePolicy(
                    QSizePolicy.Preferred, QSizePolicy.Fixed
                )
                self.view.summary.setAlignment(
                    Qt.AlignLeft | Qt.AlignTop
                )
                self.view.layout().setStretchFactor(self.view.table, 1)
            else:
                layout.addWidget(self.view)

            # Convert uses inventory-only review. The shared
            # comparison implementation remains available
            # without constructing an unused widget or cache.

            self.destination_status = None

            if (
                spec['operation'] == 'rename'
                or (spec['operation'] in ('convert', 'webexport', 'strip', 'copyright')
                    and spec['policy'] == 'create')
            ):
                seed_parents = {str(Path(seed).parent) for seed in spec['seeds'] or ()}
                initial = ''
                if len(seed_parents) == 1 and any(
                    Path(seed).parent != Path(source).parent
                    for source, seed in zip(spec['files'], spec['seeds'])
                ):
                    initial = next(iter(seed_parents))

                if spec['operation'] in ('webexport', 'rename', 'strip', 'copyright'):
                    initial = spec['config'].get('directory', '')

                self.destination_controls = DestinationControls(
                    initial,
                    str(Path(spec['files'][0]).parent),
                    {
                        'webexport': 'Choose Web Export destination',
                        'rename': 'Choose Rename destination',
                        'convert': 'Choose Convert destination',
                        'strip': 'Choose Remove Metadata destination',
                        'copyright': 'Choose creator and copyright destination',
                    }[spec['operation']],
                    preserve_alias=spec['operation'] in ('convert', 'webexport', 'strip', 'copyright'),
                )
                self.destination_entry = self.destination_controls.entry
                self.destination_status = self.destination_controls.feedback
                layout.addWidget(self.destination_controls)
                from kim_review_ui import (
                    DestinationReviewLifecycle,
                )

                self.destination_lifecycle = (
                    DestinationReviewLifecycle(
                        self.destination_controls,
                        self,
                        invalidate=self.invalidate_convert_destination,
                        replan=self.apply_convert_destination,
                        unchanged=self.restore_convert_destination,
                    )
                )

            if spec.get('allow_metadata_exclusion') or (spec['operation'] == 'rename' and spec['config']['method'] == 'exifdate'):
                from PySide6.QtWidgets import QCheckBox
                self.metadata_exclusion = QCheckBox('Apply changes to ready images and exclude blocked images')
                self.metadata_exclusion.toggled.connect(self.refresh_approval)
                self.metadata_exclusion.hide()
                layout.addWidget(self.metadata_exclusion)

            button_row = QHBoxLayout()
            can_return = (
                self.webexport_final_review
                or spec.get('metadata_settings', False)
                or (
                    spec['operation'] == 'convert'
                    and spec['config'].get('return_to_settings') == 'true'
                )
            )
            self.apply, self.buttons, self.back_button = review_buttons(
                button_row, self.accept, self.reject,
                back=self.back_to_convert_settings if can_return else None,
            )
            self.apply.setEnabled(False)

            layout.addLayout(button_row)

            if (
                spec['operation'] == 'webexport'
                and not self.webexport_final_review
            ):
                self.apply.setText('Review Changes…')

            if (
                spec['operation'] == 'strip'
                and not spec.get('fixed_strip_mode', False)
            ):
                self.apply.setText('Review Changes…')
                self.setWindowTitle('KIMng - Remove Metadata')

            if self.mode_select is not None:
                self.mode_select.currentIndexChanged.connect(
                    self.mode_changed
                )

            if self.spec['operation'] in ('convert', 'webexport'):
                from kim_review_ui import (
                    remember_image_review_size,
                )

                remember_image_review_size(
                    self,
                    'WebExportReviewAdaptive'
                    if self.spec['operation'] == 'webexport'
                    else 'ConvertReviewAdaptive',
                    self.view.table,
                )
            if self.spec['operation'] in ('convert', 'webexport'):
                column_settings = (
                    'WebExportReview'
                    if self.spec['operation'] == 'webexport'
                    else 'ConvertReview'
                )

                self.finished.connect(
                    lambda _: save_review_columns(
                        self.view.table, column_settings
                    )
                )

            # Other ordinary image reviews use the same
            # geometry and column persistence as Convert.
            ordinary_review_names = {
                'rename': 'RenameReviewV2',
                'date': 'DateReviewV2',
                'strip': 'StripReviewV3',
                'copyright': 'CopyrightReviewV1',
            }

            ordinary_settings_name = ordinary_review_names.get(
                self.spec['operation']
            )

            if ordinary_settings_name:
                remember_dialog_size(
                    self,
                    ordinary_settings_name,
                    QSize(960, 460),
                )

                self.finished.connect(
                    lambda _: save_review_columns(
                        self.view.table,
                        ordinary_settings_name,
                    )
                )

            self.conversion_cache = {}
            self.initial_plan_pending = True
            self.view.summary.setText(
                'Preparing selected images…'
            )

            if self.destination_entry is not None:
                self.destination_controls.setEnabled(False)


        def paintEvent(self, event):
            super().paintEvent(event)

            if self.initial_plan_pending:
                self.initial_plan_pending = False
                QTimer.singleShot(0, self.start_initial_plan)


        def start_initial_plan(self):
            if self.closing or self.worker or not self.isVisible():
                return

            if self.destination_entry is not None:
                self.destination_controls.setEnabled(True)

            self.start_plan()

        @property
        def destination_dirty(self):
            return self.destination_lifecycle is not None and self.destination_lifecycle.dirty

        def invalidate_convert_destination(self, *_):
            if self.destination_entry is None:
                return

            self.apply.setEnabled(False)
            if self.webexport_preview is not None:
                self.webexport_preview.clear('Updating preview…')

            self.destination_status.setText(
                'Updating destination review…'
            )
        def restore_convert_destination(self):
            self.apply_convert_destination(
                self.destination_entry.text().strip()
            )

        def apply_convert_destination(self, directory):
            self.destination_controls.set_current(directory)

            if self.spec['operation'] in ('webexport', 'rename', 'strip', 'copyright'):
                self.spec['config']['directory'] = directory

            if self.spec['operation'] in ('convert', 'webexport'):
                self.spec['seeds'] = (
                    [str(Path(directory) / Path(seed).name) for seed in self.default_convert_seeds]
                    if directory else list(self.default_convert_seeds)
                )

            self.plan = None
            self.apply.setEnabled(False)
            if self.webexport_preview is not None:
                self.webexport_preview.clear('Updating preview…')

            if self.worker is not None:
                self.pending = True
                self.worker.requestInterruption()
            else:
                self.start_plan()

        def back_to_convert_settings(self):
            if self.worker is not None:
                return

            if self.spec['operation'] == 'webexport':
                self.spec['config']['directory'] = (
                    self.destination_controls.entry.text().strip()
                )

            self.done(131)

        def requested_outputs(self):
            config = copy.deepcopy(self.spec['config'])
            seeds = self.spec['seeds']

            if self.mode_select is not None:
                mode = self.mode_select.currentData()
                config['mode'] = mode
                seeds = self.spec['strip_seeds'][mode]

            if (
                self.spec['operation'] in ('strip', 'copyright')
                and self.spec['policy'] == 'create' and config.get('directory')
            ):
                seeds = [str(Path(config['directory']) / Path(seed).name) for seed in seeds]

            return config, seeds

        def start_plan(self):

            self.plan = None
            self.failure = None
            self.apply.setEnabled(False)
            if self.webexport_preview is not None:
                self.webexport_preview.clear('Updating preview…')

            if self.rights_tree is not None:
                self.rights_tree.clear()

            config, seeds = self.requested_outputs()

            if self.spec['operation'] in ('convert', 'webexport', 'strip'):
                reuse_review_table = (
                    bool(self.conversion_cache)
                    and self.view.resume_progressive_review(
                        self.spec['files'],
                        config,
                        self.spec['operation'],
                    )
                )

                if not reuse_review_table:
                    self.view.begin_progressive_inspection(
                        self.spec['files'],
                        config,
                        self.spec['policy'],
                        self.spec['operation'],
                    )

            self.worker = PlanWorker(
                self.spec['operation'],
                self.spec['policy'],
                self.spec['files'],
                config,
                seeds,
                self,
                conversion_cache=self.conversion_cache,
            )

            stage = (
                'Checking planned destination for'
                if self.spec['operation'] == 'convert'
                and self.conversion_cache
                else 'Inspecting'
            )

            self.worker.progress.connect(
                lambda i, n, path:
                self.view.summary.setText(
                    f'{stage} image {i+1} of {n}: '
                    f'{Path(path).name}'
                )
            )

            self.worker.entries_ready.connect(
                self.receive_inspection_entries
            )

            self.worker.finished.connect(
                self.plan_finished
            )
            self.worker.start()

        def receive_inspection_entries(self, updates):
            if (
                self.sender() is not self.worker
                or self.closing
                or self.pending
                or self.destination_dirty
            ):
                return

            self.view.update_progressive_entries(updates)

            completed = updates[-1][0] + 1
            total = len(self.spec['files'])
            percent = int(completed * 100 / max(1, total))

            if self.spec['operation'] == 'webexport':
                cached_count = len(self.conversion_cache)

                if cached_count >= total:
                    stage = 'Checking destination'
                elif cached_count:
                    stage = (
                        'Updating destination and inspecting '
                        'remaining images'
                    )
                else:
                    stage = 'Inspecting images'
            else:
                stage = (
                    'Checking destination'
                    if self.conversion_cache
                    else 'Inspecting images'
                )

            self.view.summary.setText(
                f'{stage}: {completed:,} of {total:,} '
                f'({percent}%)'
            )

        def mode_changed(self, *_):
            self.apply.setEnabled(False)
            self.plan = None

            if hasattr(self, 'strip_mode_note') and self.mode_select is not None:
                mode = self.mode_select.currentData() or 'all'
                self.strip_mode_note.setText(
                    STRIP_MODE_SHORT_NOTES.get(mode, '')
                )
                self.strip_mode_note.setToolTip(
                    STRIP_MODE_EXPLANATIONS.get(mode, '')
                )

            self.view.cancel_thumbnails()
            self.view.table_controls.begin_population()
            self.view.table.setRowCount(0)
            self.view.summary.setText(
                'Inspecting selected images…'
            )

            if self.worker:
                self.pending = True
                self.worker.requestInterruption()
            else:
                self.start_plan()

        def plan_finished(self):
            worker, self.worker = self.worker, None

            try:
                if self.spec['operation'] in ('strip', 'copyright'):
                    # Keep only the latest completed observation per selected source.
                    latest = {key[0]: (key, observed) for key, observed in worker.conversion_cache.items()}
                    self.conversion_cache = dict(latest.values())
                if (
                    self.spec['operation'] == 'webexport'
                    and not self.closing
                ):
                    selected = {
                        os.path.abspath(path)
                        for path in self.spec['files']
                    }

                    self.conversion_cache = {
                        key: value
                        for key, value
                        in worker.conversion_cache.items()
                        if (
                            len(key) == 2
                            and key[0] == 'recipe-review'
                            and key[1] in selected
                        )
                    }

                if self.closing:
                    super().reject()

                elif self.pending:
                    if self.spec['operation'] == 'convert':
                        self.conversion_cache = dict(
                            worker.conversion_cache
                        )

                    self.pending = False
                    self.start_plan()

                elif self.destination_dirty:
                    return

                elif worker.error:
                    self.show_failure(worker.error)

                else:
                    self.plan = worker.plan

                    for entry in self.plan['entries']:
                        stamp = entry.get('identity')
                        if stamp and self.source_identities.setdefault(entry['source'], tuple(stamp)) != tuple(stamp):
                            raise ValueError('Source changed while the review was open: ' + entry['source'])

                    if self.plan['operation'] == 'convert':
                        # Retain only observations belonging to the
                        # currently qualified selection. Do not grow
                        # the cache across obsolete source identities.
                        identities = {
                            (
                                entry['source'],
                                tuple(entry['identity']),
                            )
                            for entry in self.plan['entries']
                            if entry.get('identity')
                        }

                        self.conversion_cache = {
                            source: cached
                            for source, cached in worker.conversion_cache.items()
                            if (source, cached.identity) in identities
                        }

                    if self.rights_tree is not None:
                        self.rights_tree.show_plan(self.plan)

                        entries = self.plan['entries']

                        ready = sum(
                            entry['status'] == 'change'
                            for entry in entries
                        )
                        skipped = sum(
                            entry['status'] == 'skip'
                            for entry in entries
                        )
                        blocked = sum(
                            entry['status'] == 'error'
                            for entry in entries
                        )

                        self.view.summary.setText(
                            'Review creator, copyright and usage changes.\n'
                            f'{len(entries)} images · '
                            f'{ready} ready · '
                            f'{skipped} unchanged · '
                            f'{blocked} blocked'
                        )
                    else:
                        self.view.show_plan(self.plan)
                        if self.webexport_preview is not None:
                            self.update_webexport_preview()

                    errors = [
                        entry['error']
                        for entry in self.plan['entries']
                        if entry['status'] == 'error'
                    ]

                    if self.metadata_exclusion is not None:
                        self.metadata_exclusion.setChecked(False)
                        self.metadata_exclusion.setVisible(bool(errors) and all(
                            self.excludable(entry) for entry in self.plan['entries'] if entry['status'] == 'error'
                        ))
                    self.refresh_approval()

                    if errors:
                        # Per-image blocking reasons belong to the
                        # completed review, not workflow failure state.
                        print(
                            'Preview Changes: '
                            + '\\n'.join(dict.fromkeys(errors)),
                            file=sys.stderr,
                        )

                    width = 880 if self.mode_select else 1050
                    extra = 178 if self.mode_select else 125

                    if self.spec['operation'] not in (
                        'copyright', 'convert',
                        'webexport', 'strip'
                    ):
                        self.resize(
                            width,
                            min(
                                785,
                                max(
                                    245,
                                    self.view.table.height() + extra,
                                ),
                            ),
                        )
                    if self.spec['operation'] in (
                        'convert', 'webexport'
                    ):
                        self.view.table.setMaximumHeight(16777215)
                        self.view.table.setSizePolicy(
                            QSizePolicy.Expanding, QSizePolicy.Expanding
                        )
                        if self.webexport_splitter is not None:
                            self.view.layout().setStretchFactor(
                                self.webexport_splitter, 1
                            )
                        else:
                            self.view.layout().setStretchFactor(
                                self.view.table, 1
                            )

                        header = self.view.table.horizontalHeaderItem(3)
                        if header is not None and header.text() == 'Action':
                            for row in range(self.view.table.rowCount()):
                                action = self.view.table.item(row, 3)
                                if action is not None:
                                    action.setText(
                                        action.text().replace(' - ', ' → ')
                                    )

                        clamp_review_geometry(self)

            except Exception as exc:
                self.show_failure(str(exc))

            finally:
                worker.deleteLater()



        def update_webexport_preview(self):
            if self.webexport_preview is None:
                return
            if (
                not self.plan
                or self.worker
                or self.pending
                or self.destination_dirty
                or 'recipe_rows' not in self.plan
            ):
                self.webexport_preview.clear('Updating preview…')
                return

            item = self.view.table.item(self.view.table.currentRow(), 0)
            if item is None:
                self.webexport_preview.clear('Select an image')
                return

            entry_index = item.data(REVIEW_ENTRY_ROLE)
            entries = self.plan.get('entries', ())
            rows = self.plan.get('recipe_rows', ())
            if (
                not isinstance(entry_index, int)
                or not 0 <= entry_index < len(entries)
                or not 0 <= entry_index < len(rows)
            ):
                self.webexport_preview.clear('Select an image')
                return

            entry = entries[entry_index]
            row = rows[entry_index]
            props = row.properties or {}

            def _dims(w_key, h_key):
                w, h = props.get(w_key), props.get(h_key)
                return (int(w), int(h)) if w and h else None

            orig_dims = (
                _dims('original_display_width', 'original_display_height')
                or _dims('source_width', 'source_height')
            )
            planned_dims = _dims('width', 'height')
            fmt = (row.format or '').upper()

            if entry['status'] == 'change' and row.approved is not None:
                self.webexport_preview.request(
                    row,
                    orig_dims=orig_dims,
                    planned_dims=planned_dims,
                    fmt=fmt,
                )
            else:
                reason = (
                    entry.get('error')
                    or entry.get('skip_reason')
                    or 'No planned output'
                )
                self.webexport_preview.request(
                    row,
                    original_only_reason=reason,
                    orig_dims=orig_dims,
                    planned_dims=None,
                    fmt=fmt,
                    source_path=entry.get('source', ''),
                    expected_identity=entry.get('identity'),
                )

        def show_failure(self, message):
            self.plan = None
            self.failure = message
            self.apply.setEnabled(False)
            if self.webexport_preview is not None:
                self.webexport_preview.clear('Preview unavailable')

            self.view.summary.setText(
                'Preview Changes could not be planned. '
                'No images were changed.\n'
                + message
                + '\nCancel and review a fresh plan.'
            )

            print(
                'Preview Changes: ' + message,
                file=sys.stderr,
            )

        def excludable(self, entry):
            return exclusion_eligible(self.spec['operation'], self.spec['config'], entry)

        def approved_review(self):
            if (not self.plan or self.worker or self.pending or self.closing or self.destination_dirty
                    or self.recipe_editor is not None):
                raise ValueError('Review is incomplete.')
            op, policy = self.spec['operation'], self.spec['policy']
            config, seeds = self.requested_outputs()
            sources = self.spec['files']
            if op in ('convert', 'webexport') and policy == 'create':
                reviewed_inventory(self.plan, op, policy, dict(config, policy=policy), sources)
                return convert_approval_plan(self.plan) if op == 'convert' else approve_recipe_review(dict(self.plan))
            blocked = [entry for entry in self.plan['entries'] if entry['status'] == 'error']
            excluded = ()
            if self.metadata_exclusion is not None and self.metadata_exclusion.isChecked():
                if not all(self.excludable(entry) for entry in blocked):
                    raise ValueError('A blocked image requires a fresh review.')
                excluded = [entry['source'] for entry in blocked]
            return approve_reviewed_subset(self.plan, op, policy, config, sources, excluded, seeds=seeds)

        def review_readiness(self):
            if (
                not self.plan
                or self.worker
                or self.pending
                or self.closing
                or self.destination_dirty
                or self.recipe_editor is not None
            ):
                raise ValueError('Review is incomplete.')

            operation = self.spec['operation']
            policy = self.spec['policy']
            config, _seeds = self.requested_outputs()

            blocked = reviewed_inventory(
                self.plan,
                operation,
                policy,
                dict(config, policy=policy),
                self.spec['files'],
            )

            if operation in ('convert', 'webexport') and policy == 'create':
                expected_rows = len(self.plan['entries'])
                if (
                    self.view.plan is not self.plan
                    or self.view.table.rowCount() != expected_rows
                    or len(self.view._conversion_rows) != expected_rows
                ):
                    raise ValueError('Review inventory is incomplete.')
                return

            if blocked and (
                self.metadata_exclusion is None
                or not self.metadata_exclusion.isChecked()
                or not all(self.excludable(entry) for entry in blocked)
            ):
                raise ValueError('Review the blocked images before applying changes.')

        def refresh_approval(self, *_):
            try:
                self.review_readiness()
            except (KeyError, TypeError, ValueError) as exc:
                self.apply.setEnabled(False)
                self.apply.setToolTip(str(exc))
            else:
                from kim_review_ui import set_review_actionable

                set_review_actionable(self.apply, True)
                self.apply.setToolTip('')

        def accept(self):
            import os
            import sys
            import time

            timing = (
                os.environ.get('KIMNG_METADATA_TIMING') == '1'
                and self.spec['operation'] in (
                    'copyright', 'strip', 'date'
                )
            )
            started = time.perf_counter()

            try:
                approved = self.approved_review()

                if timing:
                    print(
                        'KIMNG_TIMING review approval: '
                        f'{time.perf_counter() - started:.3f}s',
                        file=sys.stderr,
                        flush=True,
                    )

                if (
                    self.spec['operation'] == 'strip'
                    and not self.spec.get('fixed_strip_mode', False)
                ):
                    def revalidate():
                        current = self.approved_review()

                        if current != approved:
                            raise ValueError('The reviewed plan changed.')

                        _verify_plan(approved)

                    action = (
                        'Remove Metadata: '
                        + STRIP_MODE_LABELS[approved['config']['mode']]
                    )

                    result = confirm_frozen_review(
                        self, approved, action, revalidate
                    )

                    if result == 131:
                        return

                    if result != QDialog.Accepted:
                        return

                if (
                    self.spec['operation'] == 'webexport'
                    and not self.webexport_final_review
                ):
                    final_spec = copy.deepcopy(self.spec)
                    final_spec['webexport_final_review'] = True

                    preview = self.webexport_preview
                    preview.clear()

                    if preview.worker is not None:
                        preview.worker.discard(wait=True)
                        preview.worker = None

                    final = PreviewDialog(
                        final_spec,
                        self,
                        original_cache=self.view._original_cache,
                    )

                    final.conversion_cache = dict(
                        self.conversion_cache
                    )
                    final.source_identities = dict(
                        self.source_identities
                    )
                    final.webexport_preview.cache.update(
                        preview.cache
                    )

                    final.resize(self.size())

                    result = final.exec()

                    self.conversion_cache = dict(
                        final.conversion_cache
                    )

                    if result != QDialog.Accepted:
                        directory = final.spec['config'].get(
                            'directory', ''
                        )

                        final.deleteLater()

                        if directory != self.spec['config'].get(
                            'directory', ''
                        ):
                            self.apply_convert_destination(directory)
                        else:
                            self.update_webexport_preview()
                            self.refresh_approval()

                        return

                    approved = final.plan
                    final.deleteLater()

                self.plan = approved
                self.excluded_entries = self.plan.get('excluded_entries', [])

            except Exception as exc:
                self.show_failure(str(exc))
                return

            super().accept()


        def edit_review_recipe(self):
            import copy
            import uuid

            from PySide6.QtWidgets import QMessageBox
            from kim_recipe_params import validate_authored
            from kim_recipe_dialog import make_editor_dialog

            if self.closing:
                return

            if self.recipe_editor is not None:
                self.recipe_editor.raise_()
                self.recipe_editor.activateWindow()
                return

            if (
                self.worker is not None
                or self.plan is None
                or self.destination_dirty
            ):
                QMessageBox.information(
                    self,
                    'Edit Recipe',
                    'Complete the current inspection before '
                    'editing the Recipe.',
                )
                return

            current = self.spec['config'].get('recipe')

            if not current:
                return

            draft = copy.deepcopy(current)

            # Preserve the exact resolved schema-4 operations.
            # Assign an independent User ID so the editor does
            # not select or modify the generic built-in Recipe.
            draft['id'] = 'user-' + uuid.uuid4().hex

            draft['name'] = (
                current['name'][:95] + ' copy'
            )

            draft.pop('folder', None)
            draft['dolphin_shortcut'] = False

            try:
                draft = validate_authored(draft)

                editor = make_editor_dialog(
                    self,
                    from_run=True,
                    files=list(self.spec['files']),
                    recipe=draft,
                )

            except (OSError, ValueError) as exc:
                QMessageBox.warning(
                    self, 'Edit Recipe', str(exc)
                )
                return

            self.recipe_editor = editor

            self.view.recipe_summary.edit_button.setEnabled(
                False
            )

            self.apply.setEnabled(False)

            if self.destination_controls is not None:
                self.destination_controls.setEnabled(False)

            # This editor is an editing handoff, not another
            # independent image-publication route.
            for attribute in (
                'choose_other_button',
                'run_selected_button',
                'choose_images_button',
            ):
                control = getattr(editor, attribute, None)

                if control is not None:
                    control.hide()
                    control.setEnabled(False)

            editor.finished.connect(
                self.review_recipe_editor_finished
            )

            editor.open()

        def review_recipe_editor_finished(self, result):
            from PySide6.QtWidgets import QMessageBox
            from kim_recipe_core import lookup_recipe
            from kim_recipe_params import (
                is_parameterized,
                resolve_recipe,
            )

            editor = self.recipe_editor
            self.recipe_editor = None

            if editor is None:
                return

            saved_id = getattr(
                editor.widget,
                'saved_recipe_id',
                None,
            )

            editor.deleteLater()

            self.view.recipe_summary.edit_button.setEnabled(
                True
            )

            if self.destination_controls is not None:
                self.destination_controls.setEnabled(True)

            changed = False

            if (
                result == QDialog.Accepted
                and saved_id
                and not self.closing
            ):
                try:
                    authored = lookup_recipe(saved_id)

                    if is_parameterized(authored):
                        raise ValueError(
                            'This Recipe requires parameter settings. '
                            'Run it through Recipes instead.'
                        )

                    concrete = resolve_recipe(authored)

                    conversion = next(
                        (
                            step for step in concrete['steps']
                            if step['op'] == 'image.convert'
                            and step.get('enabled', True)
                        ),
                        None,
                    )

                    if (
                        concrete['media'] != 'image'
                        or conversion is None
                    ):
                        raise ValueError(
                            'The edited Recipe requires an '
                            'enabled image conversion operation.'
                        )

                    answer = QMessageBox.question(
                        self,
                        'Use edited Recipe?',
                        'Use the saved Recipe for these images?\n\n'
                        'Review Changes will inspect the new outputs.',
                        QMessageBox.Yes | QMessageBox.No,
                        QMessageBox.Yes,
                    )

                    if answer == QMessageBox.Yes:
                        self.spec['config']['recipe'] = concrete

                        self.spec['config']['format'] = (
                            conversion['format']
                        )

                        # Keep the current review destination.
                        # Do not reuse observations from the
                        # previously reviewed Recipe.
                        self.conversion_cache.clear()
                        self.plan = None

                        self.apply.setEnabled(False)

                        self.view.recipe_summary.set_recipe(
                            concrete
                        )

                        changed = True
                        self.start_plan()

                except (OSError, ValueError) as exc:
                    QMessageBox.warning(
                        self, 'Use edited Recipe', str(exc)
                    )

            if not changed and not self.closing:
                if self.plan is not None:
                    self.view.show_plan(self.plan)
                    self.refresh_approval()

        def done(self, result):

            self.closing = True
            self.view.shutdown_thumbnails()
            super().done(result)

        def reject(self):
            self.view.cancel_thumbnails()
            self.closing = True
            self.initial_plan_pending = False

            if self.worker:
                self.worker.requestInterruption()
                self.apply.setEnabled(False)
            else:
                super().reject()

        def closeEvent(self, event):
            if self.worker:
                self.reject()
                event.ignore()
            else:

                event.accept()




    return PreviewView,PlanWorker,PreviewDialog
