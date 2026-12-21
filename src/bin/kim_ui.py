"""Small shared Qt controls. Importing this module never starts an application."""
from kim_dialog_buttons import style_button_box
from kim_translation import N_, tr
from PySide6.QtCore import QDate, QLocale, QTime, Qt, Signal, QEvent
from PySide6.QtWidgets import (QWidget, QDialog, QVBoxLayout, QHBoxLayout, QLineEdit,
    QPushButton, QToolButton, QCalendarWidget, QTimeEdit, QComboBox,
    QSpinBox, QDoubleSpinBox, QButtonGroup, QLabel, QDialogButtonBox, QFormLayout)





HELP = {
    'extensions': (
        N_('Check extensions'),
        N_(
            "KIMng identifies formats from file content, not filename "
            "extensions. Search or filter the results to find specific "
            "images. Review Changes includes every extension mismatch, "
            "regardless of the current filter. Corrected copies keep "
            "the original image content. Original files are not "
            "overwritten. Unknown formats are not necessarily corrupt."
        ),
    ),
    'capture': (N_('Image Capture Date'), N_("The date and time the image was taken, stored inside the image as metadata. This is different from the file's modification date.")),
    'timezone': (N_('Camera Timezone'), N_("The timezone where the image was taken. If you don't know it, choose Unknown. KIMng won't guess based on your computer's timezone.")),
    'dates': (N_('Date Fields / All Dates'), N_("Choose which dates inside the image to update. This doesn't change the file's modification date unless you also select that operation.")),
    'settings': (N_('Reset from Settings'), N_('Use the value from KIMng Settings instead of a custom recipe value. Future changes in Settings will automatically apply to this recipe.')),
    'color': (N_('Color Profile / sRGB'), N_('Color profiles tell applications how colors should appear. sRGB is a good choice for web sharing and general compatibility. KIMng converts colors using the original profile when available.')),
    'quality': (N_('Compression Quality'), N_('Higher quality generally preserves more detail but creates larger files. Lower quality generally makes smaller files but may lose detail. Results vary by image and format.')),
    'progressive': (N_('Progressive JPEG'), N_('Saves JPEG images in multiple passes, so a partially downloaded image can appear before the full file arrives. It does not change image dimensions or the selected quality. File size may change slightly.')),
    'optimize': (N_('Optimize JPEG Huffman Coding'), N_("Uses more efficient lossless coding of the JPEG's compressed data. It can reduce file size without changing the decoded image pixels or selected JPEG quality. It may take slightly longer to encode.")),
    'resize': (N_('Resize to Fit / Exact Dimensions'), N_('Resize to Fit keeps the original proportions within your chosen dimensions. Exact Dimensions forces the specified width and height, which can stretch the image.')),
    'strip': (N_('Remove All Metadata'), N_('Removes embedded information such as camera details, dates, GPS, copyright and color profiles. Use the more specific removal options if you want to keep other information.')),
    'output': (N_('Output Filename / Location'), N_('KIMng saves new files without replacing existing ones. If a filename is taken, it adds a number. The final name is checked again when saving.')),
    'psd': (N_('PSD Compatibility'), N_("KIMng uses Photoshop's saved composite when available, or ImageMagick's best-effort reconstruction. Complex layers and effects may look different. Your original PSD is never modified.")),
}


def information_panel(widget, *, compact=False):
    """Shared palette-aware surface for read-only information."""
    widget.setAttribute(Qt.WA_StyledBackground, True)

    if not widget.objectName():
        widget.setObjectName("kimngInformationPanel")

    padding = "padding: 6px 9px;" if compact else ""

    widget.setStyleSheet(
        "#" + widget.objectName() + " {"
        " background-color: palette(alternate-base);"
        " border: 1px solid palette(midlight);"
        " border-radius: 6px;"
        + padding + "}"
    )

    return widget


def information_caption(label):
    """Use secondary emphasis for field names."""
    from PySide6.QtGui import QPalette

    font = label.font()
    font.setBold(False)
    label.setFont(font)
    label.setForegroundRole(QPalette.PlaceholderText)
    return label


def information_value(label, *, increase=2):
    """Emphasize a selectable value while respecting the desktop font."""
    from PySide6.QtGui import QFont

    font = label.font()

    if font.pointSizeF() > 0:
        font.setPointSizeF(font.pointSizeF() + increase)
    elif font.pixelSize() > 0:
        font.setPixelSize(font.pixelSize() + increase)

    font.setWeight(QFont.Weight.DemiBold)
    label.setFont(font)

    return label


def information_summary(label, *, increase=1):
    """Compact single-value card for existing read-only labels."""
    information_panel(label, compact=True)
    information_value(label, increase=increase)
    return label


def group_filter_button(title, callback, parent=None):
    """Native keyboard-accessible filter action."""
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QToolButton, QStyle

    button = QToolButton(parent)
    button.setAutoRaise(True)
    button.setFocusPolicy(Qt.StrongFocus)
    button.setIcon(QIcon.fromTheme(
        "view-filter",
        button.style().standardIcon(QStyle.SP_ArrowRight),
    ))
    button.setToolTip(title)
    button.setAccessibleName(title)
    button.clicked.connect(lambda checked=False: callback())
    return button


def information_heading(widget, *, increase=1):
    """Use the desktop font for headings and emphasized controls."""
    return information_value(widget, increase=increase)


def information_warning(label):
    """Readable validation feedback using the active desktop palette."""
    from PySide6.QtGui import QPalette

    label.setForegroundRole(QPalette.WindowText)
    label.setWordWrap(True)
    information_value(label, increase=0)
    return label


class MetricTile(QWidget):
    """Compact shared heading, optional icon and selectable value."""

    def __init__(self, title, icon_name="", parent=None, *, action=None):
        super().__init__(parent)

        from PySide6.QtGui import QIcon
        from PySide6.QtWidgets import QGridLayout, QSizePolicy, QStyle

        self.setObjectName("kimngMetricTile")
        information_panel(self)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)

        layout = QGridLayout(self)
        layout.setContentsMargins(12, 9, 12, 10)
        layout.setHorizontalSpacing(6)
        layout.setVerticalSpacing(4)
        layout.setColumnStretch(1, 1)

        self.icon = QLabel()
        self.icon.setVisible(False)
        layout.addWidget(self.icon, 0, 0, Qt.AlignVCenter)

        if icon_name:
            icon = QIcon.fromTheme(icon_name)
            if not icon.isNull():
                size = self.style().pixelMetric(QStyle.PM_SmallIconSize)
                self.icon.setPixmap(icon.pixmap(size, size))
                self.icon.setVisible(True)

        self.caption = QLabel(title)
        self.caption.setTextFormat(Qt.PlainText)
        self.caption.setWordWrap(True)
        self.caption.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        information_caption(self.caption)
        layout.addWidget(self.caption, 0, 1)

        if action is not None:
            self.filter_button = group_filter_button(
                "Show matching images: " + title, action, self
            )
            layout.addWidget(self.filter_button, 0, 2)

        self.value = QLabel()
        self.value.setTextFormat(Qt.PlainText)
        self.value.setWordWrap(True)
        self.value.setTextInteractionFlags(
            Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard
        )
        self.value.setAccessibleName(title)
        self.value.setSizePolicy(
            QSizePolicy.Ignored, QSizePolicy.Preferred
        )
        self.value.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        information_value(self.value)

        layout.addWidget(self.value, 1, 1, 1, 2)
        layout.setRowStretch(1, 1)

    def set_value(self, value):
        self.value.setText(str(value))
        self.value.setToolTip(str(value))


class HelpButton(QToolButton):
    """Click-only help: no tooltip, hover event, or auto-open behavior."""
    def __init__(self, topic, parent=None, context=None):
        super().__init__(parent)
        self.topic = topic
        self.explanation = (N_("Use the current value from KIMng Settings for this batch instead of your custom value. The preview shows the value that will be applied.") if topic=='settings' and context=='batch' else HELP[topic][1])
        self.setText('?'); self.setAutoRaise(True); self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName('Help: ' + tr(HELP[topic][0]))
        self.clicked.connect(self.open_help)
        self.help_dialog = None

    def open_help(self):
        if self.help_dialog is not None:
            self.help_dialog.raise_(); return
        dialog = QDialog(self); dialog.setWindowTitle(tr(HELP[self.topic][0]))
        layout = QVBoxLayout(dialog)
        label = QLabel(tr(self.explanation)); label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        layout.addWidget(label); buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(dialog.reject); layout.addWidget(buttons)
        dialog.resize(420, 150); self.help_dialog = dialog
        dialog.finished.connect(lambda *_: self.clear_help(dialog))
        dialog.open()

    def clear_help(self, dialog):
        self.help_dialog = None; dialog.deleteLater(); self.setFocus()


def with_help(widget, topic, context=None):
    from PySide6.QtWidgets import QCheckBox

    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(6)

    help_button = HelpButton(topic, context=context)

    if isinstance(widget, QCheckBox):
        layout.addWidget(widget, 0)
        layout.addWidget(help_button, 0)
        layout.addStretch(1)
    else:
        layout.addWidget(widget, 1)
        layout.addWidget(help_button, 0)

    return row


class EmptyDateInput(QWidget):
    """The text is the value; the calendar's navigation page is never a value.

    QDateEdit cannot express null without reserving a valid historical date.
    A separate calendar avoids that sentinel, including for keyboard selection.
    ISO entry is unambiguous; the calendar uses the user's locale and year menu.
    """
    dateChanged = Signal(QDate)

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self); layout.setContentsMargins(0,0,0,0)
        self.edit = QLineEdit(); self.edit.setPlaceholderText('Choose date… (YYYY-MM-DD)')
        self.edit.setClearButtonEnabled(True); self.edit.setAccessibleName('Image Capture Date, YYYY-MM-DD')
        layout.addWidget(self.edit)
        self.button = QPushButton('Calendar…'); self.button.clicked.connect(self.open_calendar); layout.addWidget(self.button)
        self.calendar = QCalendarWidget(); self.calendar.setMinimumDate(QDate(1,1,1)); self.calendar.setMaximumDate(QDate(9999,12,31))
        self.calendar.setLocale(QLocale()); self.calendar.setSelectionMode(QCalendarWidget.NoSelection)
        self.calendar.setCurrentPage(QDate.currentDate().year(),QDate.currentDate().month())
        self.popup = None
        self.calendar.focusProxy().installEventFilter(self)
        self.calendar.focusProxy().viewport().installEventFilter(self)
        self.edit.textChanged.connect(lambda *_: self.dateChanged.emit(self.date()))

    def eventFilter(self, watched, event):
        # Qt disables keyboard day navigation in NoSelection mode. Switch only
        # on an intentional day-selection gesture, never when opening/browsing
        # the calendar. Selection itself still does not change the stored text.
        if self.popup is not None and self.calendar.selectionMode()==QCalendarWidget.NoSelection:
            keyboard=(event.type()==QEvent.KeyPress and event.key() in
                (Qt.Key_Left,Qt.Key_Right,Qt.Key_Up,Qt.Key_Down,Qt.Key_PageUp,Qt.Key_PageDown,
                 Qt.Key_Home,Qt.Key_End,Qt.Key_Return,Qt.Key_Enter))
            if keyboard or event.type()==QEvent.MouseButtonPress:
                anchor=QDate(self.calendar.yearShown(),self.calendar.monthShown(),1)
                anchor=QDate(anchor.year(),anchor.month(),min(QDate.currentDate().day(),anchor.daysInMonth()))
                self.calendar.setSelectionMode(QCalendarWidget.SingleSelection)
                self.calendar.setSelectedDate(anchor)
        return super().eventFilter(watched,event)

    def date(self):
        return QDate.fromString(self.edit.text(), 'yyyy-MM-dd')

    def setDate(self, date):
        self.edit.setText(date.toString('yyyy-MM-dd') if date.isValid() else '')

    def clear(self):
        self.edit.clear()

    def calendarWidget(self):
        return self.calendar

    def open_calendar(self):
        if self.popup is not None: self.popup.raise_(); return
        chosen = self.date(); page = chosen if chosen.isValid() else QDate.currentDate()
        self.calendar.setSelectionMode(QCalendarWidget.SingleSelection if chosen.isValid() else QCalendarWidget.NoSelection)
        if chosen.isValid(): self.calendar.setSelectedDate(chosen)
        self.calendar.setCurrentPage(page.year(),page.month())
        dialog = QDialog(self); dialog.setWindowTitle('Choose Image Capture Date')
        layout = QVBoxLayout(dialog); layout.addWidget(self.calendar)
        # Empty navigation must not commit today's internally selected date.
        # Explicit click or keyboard activation is the only calendar commit.
        self.calendar.clicked.connect(self.choose_date)
        self.calendar.activated.connect(self.choose_date)
        buttons = QDialogButtonBox(QDialogButtonBox.Cancel | QDialogButtonBox.Reset)
        style_button_box(buttons)
        buttons.button(QDialogButtonBox.Reset).setText('Clear Date')
        buttons.button(QDialogButtonBox.Reset).clicked.connect(lambda: (self.clear(), dialog.reject()))
        buttons.rejected.connect(dialog.reject); layout.addWidget(buttons)
        self.popup = dialog
        dialog.finished.connect(self.close_calendar); dialog.open(); self.calendar.setFocus()

    def choose_date(self, date):
        self.setDate(date)
        if self.popup: self.popup.accept()

    def close_calendar(self, *_):
        self.calendar.clicked.disconnect(self.choose_date); self.calendar.activated.disconnect(self.choose_date)
        self.calendar.setParent(self)
        self.calendar.hide()
        popup, self.popup = self.popup, None
        popup.deleteLater(); self.button.setFocus()


class ClockFace(QWidget):
    """Interactive 12-hour clock with separate hour and minute selection."""
    timeSelected = Signal(QTime)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.selected = QTime(0, 0, 0)
        self.stage = "hour"
        self.setMinimumSize(230, 230)
        self.setMaximumSize(280, 280)
        self.setToolTip("Choose an hour, then a minute")

    def setTime(self, value):
        if value.isValid():
            self.selected = value
            self.update()

    def paintEvent(self, event):
        from math import pi, sin, cos
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QPainter, QPen, QColor, QFont

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.translate(self.width() / 2, self.height() / 2)

        radius = min(self.width(), self.height()) / 2 - 12
        ink = self.palette().color(self.foregroundRole())
        painter.setPen(QPen(ink, 2))
        painter.setBrush(Qt.NoBrush)
        painter.drawEllipse(QRectF(-radius, -radius, 2*radius, 2*radius))

        font = QFont(self.font())
        font.setPointSize(11)
        font.setBold(True)
        painter.setFont(font)

        for number in range(1, 13):
            angle = number * pi / 6 - pi / 2
            x = radius * .77 * cos(angle)
            y = radius * .77 * sin(angle)
            painter.drawText(
                QRectF(x-15, y-12, 30, 24),
                Qt.AlignCenter,
                str(number)
            )

        def hand(angle, length, thickness, color):
            painter.setPen(QPen(color, thickness, Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(
                0, 0,
                int(length * cos(angle)),
                int(length * sin(angle))
            )

        hour = (
            self.selected.hour() % 12
            + self.selected.minute() / 60
        )
        minute = (
            self.selected.minute()
            + self.selected.second() / 60
        )

        hand(hour*pi/6-pi/2, radius*.49, 5, ink)
        hand(minute*pi/30-pi/2, radius*.67, 3, ink)
        hand(
            self.selected.second()*pi/30-pi/2,
            radius*.70, 1.5, QColor("#d64d43")
        )

        painter.setBrush(ink)
        painter.setPen(Qt.NoPen)
        painter.drawEllipse(QRectF(-4, -4, 8, 8))
        painter.end()

    def mousePressEvent(self, event):
        from math import atan2, degrees

        if event.button() != Qt.LeftButton:
            return super().mousePressEvent(event)

        point = event.position()
        x = point.x() - self.width()/2
        y = point.y() - self.height()/2

        angle = (degrees(atan2(y, x)) + 90) % 360
        old = self.selected

        if self.stage == "hour":
            chosen = round(angle/30) % 12
            period = 12 if old.hour() >= 12 else 0
            hour = chosen + period
            if hour == 24:
                hour = 12
            updated = QTime(hour, old.minute(), old.second())
            self.stage = "minute"
            self.setToolTip("Choose the minute")
        else:
            minute = round(angle/6) % 60
            updated = QTime(old.hour(), minute, old.second())
            self.stage = "hour"
            self.setToolTip("Choose the hour")

        self.setTime(updated)
        self.timeSelected.emit(updated)
        event.accept()


def choose_capture_time(parent, initial):
    """A normal Qt time editor with a live analog display and Now button."""

    dialog = QDialog(parent)
    dialog.setWindowTitle("Choose Image Capture Time")
    dialog.setMinimumWidth(300)

    layout = QVBoxLayout(dialog)

    face = ClockFace(dialog)
    layout.addWidget(face, alignment=Qt.AlignHCenter)

    editor = QTimeEdit(initial)
    editor.setDisplayFormat("HH:mm:ss")
    editor.setMinimumHeight(38)
    editor.setAccessibleName("Image capture time, hours minutes seconds")

    layout.addWidget(editor)
    face.setTime(editor.time())
    editor.timeChanged.connect(face.setTime)
    face.timeSelected.connect(editor.setTime)

    now = QPushButton("Now")
    now.setToolTip("Use the current system time")
    layout.addWidget(now)

    now.clicked.connect(
        lambda: editor.setTime(QTime.currentTime())
    )

    buttons = QDialogButtonBox(
        QDialogButtonBox.Ok | QDialogButtonBox.Cancel
    )
    style_button_box(buttons)

    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)

    if dialog.exec() == QDialog.Accepted:
        return editor.time()

    return None


class CaptureDateInput(QWidget):
    """A nullable date with an ordinary whole-second clock, shared by both UIs."""
    changed = Signal(str)

    def __init__(self, value='', parent=None):
        super().__init__(parent)
        layout = QFormLayout(self); layout.setContentsMargins(0,0,0,0)
        self.date = EmptyDateInput()
        self.time = QTimeEdit(QTime(0,0,0))
        self.time.setDisplayFormat('HH:mm:ss')
        self.time.setAccessibleName('Image Capture Time')

        time_row = QWidget()
        time_layout = QHBoxLayout(time_row)
        time_layout.setContentsMargins(0,0,0,0)

        time_layout.addWidget(self.time, 1)

        self.clock_button = QPushButton('Clock…')
        self.clock_button.clicked.connect(self.open_clock)
        time_layout.addWidget(self.clock_button)

        layout.addRow('Image Capture Date',with_help(self.date,'capture'))
        layout.addRow('Time',time_row)
        if value:
            parts = value.replace('T',' ').split(' ',1)
            if len(parts) == 2:
                self.date.setDate(QDate.fromString(parts[0],'yyyy-MM-dd'))
                clock = QTime.fromString(parts[1].split('.',1)[0],'HH:mm:ss')
                if clock.isValid(): self.time.setTime(clock)
        self.date.dateChanged.connect(self.update_value)
        self.time.timeChanged.connect(self.update_value)

    def open_clock(self):
        value = choose_capture_time(self, self.time.time())
        if value is not None:
            self.time.setTime(value)

    def value(self):
        # The clock alone never supplies a date. An explicit date selection
        # supplies midnight without inventing any timezone or fractional part.
        if not self.date.edit.text(): return ''
        return self.date.edit.text() + ' ' + self.time.time().toString('HH:mm:ss')

    def update_value(self,*_):
        self.changed.emit(self.value())


class CaptureDateOptions(QWidget):
    """One collapsed advanced form and one source of timezone/scope UI rules."""
    zone_changed = Signal(str)
    fields_changed = Signal(str)

    def __init__(self, zone='unknown', fields='capture', embedded=False, parent=None):
        super().__init__(parent)
        layout=QVBoxLayout(self); layout.setContentsMargins(0,0,0,0)
        self.toggle=QToolButton(); self.toggle.setText('Advanced Options')
        self.toggle.setCheckable(True); self.toggle.setArrowType(Qt.RightArrow)
        self.toggle.setToolButtonStyle(Qt.ToolButtonTextBesideIcon); layout.addWidget(self.toggle)
        self.content=QWidget(); self.form=QFormLayout(self.content); layout.addWidget(self.content)
        self.zone=QComboBox()
        self.zone.addItem('Unknown','unknown')
        if embedded: self.zone.addItem('Keep embedded timezone','embedded')
        self.zone.addItem('UTC (+00:00)','UTC'); self.zone.addItem('Explicit offset','custom')
        self.offset=QLineEdit(); self.offset.setPlaceholderText('±HH:MM')
        self.fields=QComboBox(); self.fields.addItem('Image Capture Date only','capture'); self.fields.addItem('All embedded dates','all')
        self.form.addRow('Camera Timezone',with_help(self.zone,'timezone'))
        self.form.addRow('Explicit offset',self.offset)
        self.form.addRow('Date fields',with_help(self.fields,'dates'))
        self.set_zone(zone)
        self.fields.setCurrentIndex(max(0,self.fields.findData(fields)))
        self.content.hide()
        self.toggle.toggled.connect(self.expand)
        self.zone.currentIndexChanged.connect(self.update_zone)
        self.offset.textChanged.connect(lambda *_:self.zone_changed.emit(self.zone_value()))
        self.fields.currentIndexChanged.connect(lambda *_:self.fields_changed.emit(self.fields.currentData()))

    def expand(self, opened):
        self.content.setVisible(opened); self.toggle.setArrowType(Qt.DownArrow if opened else Qt.RightArrow)

    def set_zone(self, zone):
        index=self.zone.findData(zone or 'unknown')
        self.zone.setCurrentIndex(index if index >= 0 else self.zone.findData('custom'))
        self.offset.setText(zone if index < 0 else '')
        self.form.setRowVisible(self.offset,self.zone.currentData()=='custom')

    def zone_value(self):
        return self.offset.text() if self.zone.currentData()=='custom' else self.zone.currentData()

    def update_zone(self,*_):
        self.form.setRowVisible(self.offset,self.zone.currentData()=='custom')
        self.zone_changed.emit(self.zone_value())


class CaptureAdjustment(QWidget):
    changed = Signal(int)

    def __init__(self, value=0, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self); layout.setContentsMargins(0,0,0,0)
        self.sign = QComboBox(); self.sign.addItems(['Add','Subtract']); self.sign.setCurrentIndex(int(value < 0)); layout.addWidget(self.sign)
        self.parts = []; remaining = abs(value)
        for label,unit,maximum in [('days',86400,3652),('hours',3600,23),('minutes',60,59),('seconds',1,59)]:
            widget = QSpinBox(); widget.setRange(0,maximum); widget.setValue(remaining//unit); remaining %= unit
            widget.setSuffix(' '+label); widget.setAccessibleName('Adjust by '+label)
            self.parts.append((widget,unit)); layout.addWidget(widget); widget.valueChanged.connect(self.update_value)
        self.sign.currentIndexChanged.connect(self.update_value)

    def value(self):
        value = sum(w.value()*unit for w,unit in self.parts)
        return -value if self.sign.currentIndex() else value

    def update_value(self,*_): self.changed.emit(self.value())


class RotationInput(QWidget):
    changed = Signal(float)

    def __init__(self, value=0, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self); layout.setContentsMargins(0,0,0,0)
        bar = QHBoxLayout(); self.buttons = {}; self.group = QButtonGroup(self); self.group.setExclusive(True)
        self.degrees = QDoubleSpinBox(); self.degrees.setRange(-360,360); self.degrees.setDecimals(3)
        self.degrees.setSuffix('°'); self.degrees.setAccessibleName('Custom rotation degrees, positive turns right')
        self.degrees.setValue(value)
        for label,angle in [('90° Left',-90),('90° Right',90),('180°',180),('Custom',None)]:
            button = QPushButton(label); button.setCheckable(True); self.group.addButton(button); bar.addWidget(button); self.buttons[label] = button
            button.clicked.connect(lambda checked=False,a=angle: self.preset(a))
        layout.addLayout(bar); layout.addWidget(self.degrees)
        self.degrees.valueChanged.connect(self.value_changed); self.sync(value)

    def preset(self, angle):
        if angle is None: self.degrees.setFocus(); self.degrees.selectAll()
        else: self.degrees.setValue(angle)

    def sync(self,value):
        label = {-90:'90° Left',90:'90° Right',180:'180°'}.get(value,'Custom')
        self.buttons[label].setChecked(True)

    def value_changed(self,value): self.sync(value); self.changed.emit(value)



def edit_metadata_profile(combo, parent=None, *, create=False):
    """Edit the selected saved profile and refresh this selector."""
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QDialog, QMessageBox
    from kim_settings_dialog import create_dialog, runtime_root, development_root
    from kim_settings_file import read_metadata_profile_document
    from kim_metadata_profiles import available_metadata_profiles, builtin_metadata_profiles

    profile = combo.currentData()
    if profile is None and not create:
        return
    name = profile["name"] if profile is not None else None
    placeholder = combo.itemText(0) if combo.count() and combo.itemData(0) is None else None

    try:
        about = (development_root() or runtime_root()) / "ABOUT"
        dialog = create_dialog(
            str(about), metadata_profile="" if create else name, parent=parent
        )
    except (OSError, ValueError, RuntimeError) as exc:
        QMessageBox.warning(parent, "Unable to edit metadata profile", str(exc))
        return

    if create:
        QTimer.singleShot(0, dialog.metadata_profiles_tab.new_profile)
    elif any(item["name"] == name for item in builtin_metadata_profiles()):
        QTimer.singleShot(
            0, lambda: dialog.metadata_profiles_tab.new_profile(copy_from=name)
        )

    result = dialog.exec()
    selected = dialog.metadata_profiles_tab.selector.currentData()
    if create and result != QDialog.Accepted:
        selected = name
    dialog.deleteLater()

    try:
        profiles = available_metadata_profiles(read_metadata_profile_document())
    except (OSError, ValueError) as exc:
        combo.setEnabled(False)
        QMessageBox.warning(parent, "Unable to reload metadata profiles", str(exc))
        return

    names = {item["name"] for item in profiles}
    selected = selected if selected in names else name if name in names else None
    previous = combo.blockSignals(True)
    try:
        combo.clear()
        if placeholder is not None:
            combo.addItem(placeholder, None)
        index = 0
        for item in profiles:
            combo.addItem(item["name"], item)
            if item["name"] == selected:
                index = combo.count() - 1
        combo.setCurrentIndex(index if combo.count() else -1)
    finally:
        combo.blockSignals(previous)

    combo.currentIndexChanged.emit(combo.currentIndex())
