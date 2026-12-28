"""Native review and publication of qualified geographic observations."""

from pathlib import Path
import os

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from kim_collection_ui import AnalysisWorker, TableModel, make_table
from kim_dialog_buttons import style_button
from kim_journey_publication import (
    FORMATS,
    GeographicPrivacy,
    plan_geographic_export,
    write_geographic_export,
)


class GeographicExportDialog(QDialog):
    """Configure, review and publish one exact geographic output."""

    def __init__(
        self, observations, selected, track=None, parent=None,
        *, website=False, configuration_only=False,
    ):
        super().__init__(parent)

        self.observations = tuple(observations)
        self.selected = frozenset(selected)
        self.track = track
        self.website = website
        self.configuration_only = configuration_only

        self.worker = None
        self.plan = None
        self.closing = False
        self.published_path = None

        self.setWindowTitle(
            "KIMng - Create journey report"
            if website else "KIMng - Export geographic data"
        )
        self.resize(800, 660)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 12)
        layout.setSpacing(10)

        self.introduction = QLabel(
            "Choose the images, output format and geographic "
            "information to include. Original images are not modified "
            "or copied."
        )
        self.introduction.setWordWrap(True)
        layout.addWidget(self.introduction)

        self.configuration_panel = QWidget()
        self.configuration_layout = QVBoxLayout(
            self.configuration_panel
        )

        self.configuration_layout.setContentsMargins(
            0, 0, 0, 0
        )

        self.configuration_layout.setSpacing(9)
        layout.addWidget(self.configuration_panel)

        self.report_group = QGroupBox(
            "Report details" if website else "Export details"
        )

        self.configuration = QFormLayout(
            self.report_group
        )

        self.configuration_layout.addWidget(
            self.report_group
        )

        self.scope = QComboBox()

        self.scope.addItem(
            f"All displayed images ({len(self.observations):,} images)",
            "filtered",
        )

        selected_count = sum(
            observation.path in self.selected
            for observation in self.observations
        )

        if selected_count:
            self.scope.addItem(
                f"Selected images only ({selected_count:,})",
                "selected",
            )

        self.configuration.addRow("Images:", self.scope)

        self.format = QComboBox()

        if website:
            self.format.addItem("Website folder", "folder")
            self.format.addItem("Portable ZIP archive", "zip")
        else:
            for suffix, name in FORMATS.items():
                self.format.addItem(name, suffix)

            self.format.setCurrentIndex(
                self.format.findData(".geojson")
            )

        self.configuration.addRow("Format:", self.format)

        if website:
            self.report_title = QLineEdit("Image journey")
            self.configuration.addRow(
                "Journey title:", self.report_title
            )

            self.report_introduction = QPlainTextEdit()
            self.report_introduction.setMaximumHeight(72)
            self.report_introduction.setPlaceholderText(
                "Introduce your journey…"
            )
            self.configuration.addRow(
                "Introduction (optional):", self.report_introduction
            )


        self.presentation_controls = {}

        if website:
            self.presentation_group = QGroupBox(
                "Map and presentation"
            )

            presentation_layout = QGridLayout(
                self.presentation_group
            )

            for index, (key, title) in enumerate((
                ("show_map", "Journey map"),
                ("show_timeline", "Capture timeline"),
                ("show_itinerary", "Daily itinerary"),
                ("show_location_captions", "Location captions"),
                ("show_statistics", "Journey statistics"),
                ("show_elevation", "Elevation profile"),
            )):
                control = QCheckBox(title)
                control.setChecked(True)

                self.presentation_controls[key] = control

                presentation_layout.addWidget(
                    control, index // 2, index % 2
                )

            marker_label = QLabel("Map markers:")

            self.map_marker_style = QComboBox()

            for label, value in (
                ("Image previews", "previews"),
                ("Numbered locations", "numbered"),
                ("Simple markers", "simple"),
            ):
                self.map_marker_style.addItem(label, value)

            self.map_marker_style.setToolTip(
                "Choose how locations appear on published maps."
            )

            presentation_layout.addWidget(
                marker_label, 3, 0
            )

            presentation_layout.addWidget(
                self.map_marker_style, 3, 1
            )

            self.presentation_controls["show_map"].toggled.connect(
                self.map_marker_style.setEnabled
            )

            self.configuration_layout.addWidget(
                self.presentation_group
            )

        self.privacy_group = QGroupBox(
            "Privacy and information"
        )

        self.privacy_layout = QFormLayout(
            self.privacy_group
        )

        self.configuration_layout.addWidget(
            self.privacy_group
        )

        self.coordinates = QComboBox()
        self.coordinates.addItem("Approximate locations", "reduced")
        self.coordinates.addItem("Exact locations", "exact")

        if website:
            self.coordinates.addItem("Hide locations", "omit")
        self.privacy_layout.addRow(
            "Locations:", self.coordinates
        )

        self.precision = QSpinBox()
        self.precision.setRange(0, 4)
        self.precision.setValue(2)
        self.precision.setSuffix(" decimal places")
        self.precision.setToolTip(
            "Rounding reduces precision but does not guarantee anonymity. "
            "Other included information can still identify a location."
        )

        self.precision_row = QHBoxLayout()
        self.precision_row.addWidget(self.precision)

        self.precision_description = QLabel()
        self.precision_description.setWordWrap(True)

        self.precision_row.addWidget(
            self.precision_description, 1
        )

        self.privacy_layout.addRow(
            "Location precision:", self.precision_row
        )

        self.precision.valueChanged.connect(
            self.update_precision_description
        )

        self.update_precision_description()


        self.disclosures = {}
        disclosure_layout = QGridLayout()

        for key, title in (
            ("filenames", "Image filenames"),
            ("place_names", "Place names"),
            ("capture_dates", "Capture dates"),
            ("capture_times", "Capture times (UTC)"),
            ("altitude", "Elevation"),
            ("recorded_track", "GPX track"),
        ):
            control = QCheckBox(title)
            self.disclosures[key] = control
            index = len(self.disclosures) - 1

            disclosure_layout.addWidget(
                control, index // 2, index % 2
            )

        self.privacy_layout.addRow(
            "Include:", disclosure_layout
        )

        self.disclosures["capture_times"].setEnabled(False)
        self.disclosures["altitude"].setEnabled(False)
        self.disclosures["recorded_track"].setEnabled(False)

        row = QHBoxLayout()

        self.destination = QLineEdit()

        directories = {
            str(Path(item.path).parent)
            for item in self.observations
        }

        directory = (
            Path(next(iter(directories)))
            if len(directories) == 1 else Path.home()
        )

        self.destination.setText(
            str(directory / (
                "image-journey" if website else "image-journey.geojson"
            ))
        )
        self.destination.setAccessibleName("Output filename")

        row.addWidget(self.destination, 1)

        self.browse = QPushButton("Choose…")
        self.browse.clicked.connect(self.choose_destination)
        row.addWidget(self.browse)

        self.destination_group = QGroupBox(
            "Destination"
        )

        destination_layout = QFormLayout(
            self.destination_group
        )

        self.destination_label = QLabel(
            "Output directory:" if website else "Output file:"
        )

        destination_layout.addRow(
            self.destination_label, row
        )

        self.destination.setAccessibleName(
            self.destination_label.text().rstrip(":")
        )

        self.configuration_layout.addWidget(
            self.destination_group
        )

        self.warning = QLabel()
        self.warning.setWordWrap(True)
        self.warning.setTextFormat(Qt.PlainText)
        layout.addWidget(self.warning)

        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setAccessibleName("Reviewed geographic output")
        self.details.hide()
        layout.addWidget(self.details, 1)

        self.geographic_model = TableModel(
            (
                "Image", "Latitude", "Longitude",
                "Capture date", "Place",
            ),
            self,
        )

        self.geographic_table = make_table(
            self.geographic_model, self
        )

        self.geographic_table.hide()
        layout.addWidget(self.geographic_table, 2)


        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.hide()
        layout.addWidget(self.progress)

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.Cancel
        )

        self.back_button = self.buttons.addButton(
            "Back", QDialogButtonBox.ResetRole
        )
        self.back_button.hide()
        self.back_button.clicked.connect(
            self.back_to_configuration
        )

        self.review_button = self.buttons.addButton(
            "Review Changes…", QDialogButtonBox.ActionRole
        )
        self.review_button.clicked.connect(self.review)

        self.apply_button = self.buttons.addButton(
            "Apply", QDialogButtonBox.AcceptRole
        )
        self.apply_button.hide()
        self.apply_button.clicked.connect(self.publish)

        self.buttons.rejected.connect(self.reject)

        for button, role in (
            (self.review_button, "apply"),
            (self.apply_button, "apply"),
            (
                self.buttons.button(QDialogButtonBox.Cancel),
                "cancel",
            ),
        ):
            style_button(
                button, role, workflow_colors=True
            )

        layout.addWidget(self.buttons)

        self.controls = [
            self.scope,
            self.format,
            self.coordinates,
            self.precision,
            self.destination,
            self.browse,
            *self.disclosures.values(),
        ]

        self.format.currentIndexChanged.connect(
            self.format_changed
        )
        self.coordinates.currentIndexChanged.connect(
            self.update_configuration
        )
        self.scope.currentIndexChanged.connect(
            self.update_configuration
        )
        self.destination.textChanged.connect(
            self.update_configuration
        )

        for control in self.disclosures.values():
            control.toggled.connect(
                self.update_configuration
            )

        if website:
            self.introduction.setText(
                "Create a portable HTML journey using freshly encoded "
                "image derivatives. Review all geographic disclosure "
                "settings before publishing. Original metadata blocks "
                "are not copied into the website."
            )

            self.controls.extend([
                self.report_title,
                self.report_introduction,
            ])

        self.controls.extend(
            self.presentation_controls.values()
        )

        if website:
            self.controls.append(self.map_marker_style)

        if configuration_only:
            self.setWindowTitle("KIMng - Geographic content")
            self.introduction.setText(
                "Choose the geographic information to include in the "
                "website. These settings apply to maps, timelines, "
                "captions and chapter content."
            )

            self.report_group.hide()
            self.destination_group.hide()
            self.resize(650, 440)

            self.review_button.setText("OK")
            self.review_button.clicked.disconnect(self.review)
            self.review_button.clicked.connect(self.accept)

        self.update_configuration()

    def restore_geographic_configuration(
        self, privacy, options=None,
    ):
        """Restore publication choices without authorizing disclosure."""
        options = options or {}

        if privacy is None:
            self.coordinates.setCurrentIndex(
                self.coordinates.findData("omit")
            )
            return

        self.coordinates.setCurrentIndex(
            self.coordinates.findData(
                privacy.coordinates
            )
        )

        self.precision.setValue(privacy.precision)

        for key, control in self.disclosures.items():
            control.setChecked(
                getattr(privacy, key) and control.isEnabled()
            )

        for key, control in getattr(
            self, "presentation_controls", {}
        ).items():
            control.setChecked(options.get(key, True))

        if hasattr(self, "map_marker_style"):
            index = self.map_marker_style.findData(
                options.get("marker_style", "previews")
            )

            self.map_marker_style.setCurrentIndex(
                max(0, index)
            )

    def presentation_options(self):
        options = {
            key: control.isChecked()
            for key, control in self.presentation_controls.items()
        }

        if hasattr(self, "map_marker_style"):
            options["marker_style"] = (
                self.map_marker_style.currentData()
            )

        return options

    def geographic_configuration(self):
        options = self.presentation_options()

        privacy = (
            self.privacy()
            if any(
                control.isChecked()
                for control in self.presentation_controls.values()
            )
            else None
        )

        return privacy, options

    def chosen_observations(self):
        if self.scope.currentData() == "selected":
            return tuple(
                observation
                for observation in self.observations
                if observation.path in self.selected
            )

        return self.observations

    def privacy(self):
        return GeographicPrivacy(
            coordinates=self.coordinates.currentData(),
            precision=self.precision.value(),
            **{
                key: control.isChecked()
                for key, control in self.disclosures.items()
            },
        )

    def update_precision_description(self, *_):
        from kim_location_ui import distance, preferred_units

        metres = 111320 * 10 ** (-self.precision.value())
        units = preferred_units()

        if units == "imperial":
            description = f"About {distance(metres, units)}"
        elif metres >= 1000:
            description = f"About {metres / 1000:,.1f} km"
        else:
            description = f"About {metres:,.0f} m"

        self.precision_description.setText(
            description + " north–south"
        )

        self.precision_description.setToolTip(
            "Longitude precision varies with latitude. "
            "Approximate locations do not guarantee anonymity."
        )

    def format_changed(self, *_):
        self.destination_label.setText(
            "Output directory:"
            if self.website and self.format.currentData() == "folder"
            else "Output file:"
        )

        self.destination.setAccessibleName(
            self.destination_label.text().rstrip(":")
        )

        text = self.destination.text().strip()

        if text:
            suffix = self.format.currentData()

            if self.website:
                suffix = ".zip" if suffix == "zip" else ""

            self.destination.setText(
                str(Path(text).with_suffix(suffix))
            )

        self.update_configuration()

    def choose_destination(self):
        suffix = self.format.currentData()

        if self.website:
            if suffix == "folder":
                parent = QFileDialog.getExistingDirectory(
                    self,
                    "Choose journey report parent directory",
                    str(Path(self.destination.text()).parent),
                )

                if parent:
                    self.destination.setText(
                        str(Path(parent) / "image-journey")
                    )
            else:
                target, _ = QFileDialog.getSaveFileName(
                    self,
                    "Choose journey report archive",
                    self.destination.text(),
                    "ZIP archive (*.zip)",
                    options=QFileDialog.DontConfirmOverwrite,
                )

                if target:
                    self.destination.setText(
                        str(Path(target).with_suffix(".zip"))
                    )

            return

        target, _ = QFileDialog.getSaveFileName(
            self,
            "Choose geographic output",
            self.destination.text(),
            f"{FORMATS[suffix]} (*{suffix})",
            options=QFileDialog.DontConfirmOverwrite,
        )

        if target:
            path = Path(target)

            if path.suffix.casefold() != suffix:
                path = path.with_suffix(suffix)

            self.destination.setText(str(path))

    def update_configuration(self, *_):
        if self.worker is not None or self.plan is not None:
            return

        exact = self.coordinates.currentData() == "exact"

        approximate = (
            self.coordinates.currentData() == "reduced"
        )

        self.precision.setEnabled(approximate)
        self.precision_description.setVisible(approximate)

        for key, enabled in (
            ("altitude", exact),
            ("recorded_track", exact and self.track is not None),
            (
                "capture_times",
                self.disclosures["capture_dates"].isChecked(),
            ),
        ):
            control = self.disclosures[key]

            if not enabled and control.isChecked():
                control.blockSignals(True)
                control.setChecked(False)
                control.blockSignals(False)

            control.setEnabled(enabled)

        if self.configuration_only:
            self.warning.clear()
            self.review_button.setEnabled(True)
            return

        text = self.destination.text().strip()

        problem = ""

        if not text:
            problem = "Choose an output filename."
        elif not Path(text).is_absolute():
            problem = "Choose an absolute output path."
        elif (
            not self.website
            and Path(text).suffix.casefold() != self.format.currentData()
        ):
            problem = "The filename extension must match the selected format."
        elif (
            self.website
            and self.format.currentData() == "zip"
            and Path(text).suffix.casefold() != ".zip"
        ):
            problem = "Choose a ZIP archive filename."
        elif self.website and not self.chosen_observations():
            problem = "Select at least one image for the journey report."
        elif os.path.lexists(text):
            problem = "The selected output already exists."
        elif not self.chosen_observations() and not (
            self.disclosures["recorded_track"].isChecked()
        ):
            problem = "Select images or a GPX track."

        self.warning.setText(problem)
        self.review_button.setEnabled(not problem)

    def start_worker(self, function, completed):
        if self.worker is not None:
            return

        worker = AnalysisWorker(function, self)
        self.worker = worker

        worker.ready.connect(completed)
        worker.failed.connect(self.failed)
        worker.finished.connect(self.worker_finished)

        for control in self.controls:
            control.setEnabled(False)

        self.review_button.setEnabled(False)
        self.apply_button.setEnabled(False)
        self.back_button.setEnabled(False)

        self.progress.show()
        worker.start()

    def review(self):
        if self.worker is not None or self.plan is not None:
            return

        privacy = self.privacy()
        observations = self.chosen_observations()
        target = self.destination.text().strip()

        track = (
            self.track
            if privacy.recorded_track else None
        )

        if self.website:
            from kim_journey_html import make_journey_document

            title = self.report_title.text()
            introduction = self.report_introduction.toPlainText()
            output_format = self.format.currentData()

            presentation_options = self.presentation_options()

            self.warning.setText(
                "Preparing journey publication…"
            )

            self.start_worker(
                lambda: make_journey_document(
                    observations, privacy,
                    title, introduction,
                    track=track,
                    output_format=output_format,
                    presentation_options=presentation_options,
                ),
                self.website_ready,
            )

            return

        self.warning.setText(
            "Preparing and validating geographic records…"
        )

        self.start_worker(
            lambda: plan_geographic_export(
                observations, privacy, target, track
            ),
            self.review_ready,
        )

    def website_ready(self, document):
        if not self.closing:
            self.website_document = document

    def open_website_review(self):
        if self.closing:
            return

        from kim_story_publish import StoryReviewDialog

        dialog = StoryReviewDialog(
            self.website_document,
            self.destination.text().strip(),
            self,
        )

        dialog.exec()

        result = dialog.publication_path
        dialog.deleteLater()

        if result:
            self.published_path = result
            self.accept()
            return

        self.website_document = None

        for control in self.controls:
            control.setEnabled(True)

        self.update_configuration()

    def review_ready(self, plan):
        if self.closing:
            return

        self.plan = plan
        dataset = plan.dataset
        policy = dataset.privacy

        lines = [
            "Output file:",
            plan.target,
            "",
            "Format: " + FORMATS[
                Path(plan.target).suffix.casefold()
            ],
            f"Geographic image records: {dataset.mapped:,}",
            (
                "Images without exportable coordinates: "
                f"{len(dataset.images) - dataset.mapped:,}"
            ),
            f"Inspection failures excluded: {dataset.excluded:,}",
            (
                "Coordinates: exact"
                if policy.coordinates == "exact"
                else f"Coordinates: {policy.precision} decimal places"
            ),
            "",
            "Included information:",
        ]

        for key, label in (
            ("filenames", "Image filenames"),
            ("place_names", "Place names"),
            ("capture_dates", "Capture dates"),
            ("capture_times", "Capture times (UTC)"),
            ("altitude", "Elevation"),
            ("recorded_track", "GPX track"),
        ):
            lines.append(
                f"{label}: "
                + ("Included" if getattr(policy, key) else "Omitted")
            )

        if dataset.track:
            lines.extend([
                "",
                f"Track segments: {len(dataset.track.segments):,}",
                (
                    "Track points: "
                    f"{sum(len(segment) for segment in dataset.track.segments):,}"
                ),
            ])

        lines.extend([
            "",
            "No image files or original metadata blocks will be copied.",
            "Existing output files will not be replaced.",
            "",
            "Geographic records:",
        ])

        self.geographic_model.replace([
            (
                image.name,
                str(image.position[0]),
                str(image.position[1]),
                image.capture_day or "",
                image.place or "",
            )
            for image in dataset.images
            if image.position is not None
        ])

        self.geographic_table.show()

        self.details.setPlainText("\n".join(lines))
        self.configuration_panel.hide()
        self.details.show()

        self.setWindowTitle(
            "KIMng - Export geographic data - Review Changes"
        )

        self.warning.setText(
            "Review the destination and information disclosure before applying."
        )

        self.review_button.hide()
        self.apply_button.show()
        self.back_button.show()

    def back_to_configuration(self):
        if self.worker is not None:
            return

        self.plan = None

        self.configuration_panel.show()
        self.details.clear()
        self.details.hide()
        self.geographic_model.replace([])
        self.geographic_table.hide()

        self.review_button.show()
        self.apply_button.hide()
        self.back_button.hide()

        self.setWindowTitle(
            "KIMng - Export geographic data"
        )

        for control in self.controls:
            control.setEnabled(True)

        self.update_configuration()

    def publish(self):
        if self.plan is None or self.worker is not None:
            return

        approved = self.plan

        self.warning.setText(
            "Publishing the reviewed geographic output…"
        )

        self.start_worker(
            lambda: write_geographic_export(approved),
            self.publication_ready,
        )

    def publication_ready(self, target):
        self.published_path = target

    def failed(self, message):
        if not self.closing:
            self.warning.setText(str(message))

    def worker_finished(self):
        worker = self.worker
        self.worker = None

        if worker is not None:
            worker.wait()
            worker.deleteLater()

        self.progress.hide()

        if self.published_path is not None:
            self.accept()
            return

        if self.closing:
            self.reject()
            return

        if self.website and getattr(
            self, "website_document", None
        ) is not None:
            QTimer.singleShot(0, self.open_website_review)
            return

        if self.plan is not None:
            self.apply_button.setEnabled(True)
            self.back_button.setEnabled(True)
        else:
            for control in self.controls:
                control.setEnabled(True)

            self.update_configuration()

    def reject(self):
        if self.worker is not None:
            self.closing = True
            self.worker.cancelled.set()

            self.warning.setText(
                "Cancelling background work…"
            )

            self.buttons.setEnabled(False)
            return

        super().reject()

    def closeEvent(self, event):
        if self.worker is not None:
            self.reject()
            event.ignore()
            return

        super().closeEvent(event)
