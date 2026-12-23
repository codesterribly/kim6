"""Shared KDE/Breeze action-button presentation.

Presentation only. Does not alter button roles, signals,
approval gates, or publication behavior.
"""

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPalette, QPen, QPixmap
from PySide6.QtWidgets import QDialogButtonBox, QStyle


_ICONS = {
    "back": ("go-previous", QStyle.SP_ArrowLeft),
    "review": ("dialog-ok-apply", QStyle.SP_DialogApplyButton),
    "apply": ("dialog-ok-apply", QStyle.SP_DialogApplyButton),
    "cancel": ("dialog-cancel", QStyle.SP_DialogCancelButton),
}


def button_kind(label):
    value = str(label).replace("&", "").strip().casefold()
    value = value.replace("...", "…")

    if value in ("back", "back to options"):
        return "back"

    if value in (
        "review changes…",
        "review changes",
        "review outputs…",
        "continue to review",
    ):
        return "review"

    if (value in ("apply changes", "apply")
            or value.startswith("apply changes to ")):
        return "apply"

    if value == "cancel":
        return "cancel"

    return None


def style_button(button, kind=None, *, workflow_colors=False):
    """Set an action icon without modifying text or behavior."""
    if button is None:
        return

    kind = kind or button_kind(button.text())
    entry = _ICONS.get(kind)

    if entry is None:
        return

    theme_name, fallback = entry
    icon = QIcon.fromTheme(theme_name)

    if icon.isNull():
        icon = button.style().standardIcon(fallback)

    if workflow_colors and kind != "back":
        # Breeze's dialog-cancel is a prohibition sign. The close glyph is
        # the unboxed X used with the workflow action colors.
        dark = button.palette().color(QPalette.ColorRole.Button).lightness() < 128
        if kind == "cancel":
            color = QColor("#f56875" if dark else "#bb2737")
        else:
            color = QColor("#49cf84" if dark else "#14864c")
        if kind == "cancel":
            icon = QIcon()
            for edge in (16, 24, 32, 48):
                pixmap = QPixmap(edge, edge)
                pixmap.fill(Qt.GlobalColor.transparent)
                painter = QPainter(pixmap)
                painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                pen = QPen(color, max(2.0, edge / 8))
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                painter.setPen(pen)
                low = round(edge * .25)
                high = round(edge * .75)
                painter.drawLine(low, low, high, high)
                painter.drawLine(low, high, high, low)
                painter.end()
                icon.addPixmap(pixmap)
            button.setIcon(icon)
            return

        tinted = QIcon()
        for edge in (16, 24, 32, 48):
            pixmap = icon.pixmap(edge, edge)
            if not pixmap.isNull():
                painter = QPainter(pixmap)
                painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
                painter.fillRect(pixmap.rect(), color)
                painter.end()
                tinted.addPixmap(pixmap)
        if not tinted.isNull():
            icon = tinted

    if not icon.isNull():
        button.setIcon(icon)



def tint_button_icon(button, role):
    """Tint an existing icon without changing its shape."""
    icon = button.icon()
    if icon.isNull():
        return
    dark = button.palette().color(QPalette.ColorRole.Button).lightness() < 128
    colors = {
        "positive": ("#49cf84", "#14864c"),
        "negative": ("#f56875", "#bb2737"),
        "neutral": ("#75baff", "#2469ad"),
    }
    color = QColor(colors[role][0 if dark else 1])
    tinted = QIcon()
    for edge in (16, 24, 32, 48):
        pixmap = icon.pixmap(edge, edge)
        if pixmap.isNull():
            continue
        painter = QPainter(pixmap)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
        painter.fillRect(pixmap.rect(), color)
        painter.end()
        tinted.addPixmap(pixmap)
    if not tinted.isNull():
        button.setIcon(tinted)


def style_button_box(box, *, workflow_colors=True):
    """Style standard roles already present in a button box."""
    for standard in (
        QDialogButtonBox.Ok,
        QDialogButtonBox.Apply,
        QDialogButtonBox.Cancel,
        QDialogButtonBox.Close,
    ):
        button = box.button(standard)
        if button is not None:
            kind = button_kind(button.text())

            if standard in (QDialogButtonBox.Cancel, QDialogButtonBox.Close):
                kind = "cancel"
            elif standard in (
                QDialogButtonBox.Ok,
                QDialogButtonBox.Apply,
            ) and kind is None:
                kind = "apply"

            style_button(button, kind, workflow_colors=workflow_colors)


def configure_review_button(button):
    """Standard configuration-to-review action presentation."""
    button.setText("Review Changes…")
    style_button(
        button,
        "review",
        workflow_colors=True,
    )
