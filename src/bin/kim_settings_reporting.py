"""Shared graphical and plaintext diagnostic presentation."""

import re
from html import escape

from PySide6.QtCore import QUrl
from PySide6.QtGui import QIcon, QPalette


FORMAT_CAPABILITY_ROW = re.compile(
    r"(\S+)\s+Read:\s+(Yes|No)\s+Write:\s+(Yes|No)"
)


def diagnostic_sections(report, *, plaintext=False):
    lines = report.splitlines()
    sections = []
    current = None
    title = "KIMng system information"
    index = 0

    while index < len(lines):
        text = lines[index].strip()
        separator = r"[-=]{3,}" if plaintext else r"-{3,}"

        if not text or text == title or re.fullmatch(separator, text):
            index += 1
            continue

        if (
            index + 1 < len(lines)
            and re.fullmatch(r"-{3,}", lines[index + 1].strip())
        ):
            current = []
            sections.append((text, current))
            index += 2
            continue

        if current is None:
            current = []
            sections.append(("Overview", current))

        current.append(text)
        index += 1

    return sections

def format_support_report(report):
    """Produce portable, readable plaintext without table delimiters."""
    title = "KIMng system information"
    sections = diagnostic_sections(report, plaintext=True)

    output = [title, "=" * len(title)]

    for heading, entries in sections:
        output.extend(("", heading, ""))

        if heading == "Format capabilities":
            for entry in entries:
                match = FORMAT_CAPABILITY_ROW.fullmatch(entry)

                if match:
                    name, read, write = match.groups()

                    read_text = (
                        "available" if read == "Yes"
                        else "unavailable"
                    )
                    write_text = (
                        "available" if write == "Yes"
                        else "unavailable"
                    )

                    output.append(
                        f"  {name + ':':7} "
                        f"Read {read_text}; write {write_text}"
                    )
                else:
                    output.append("  " + entry)

            continue

        pairs = [
            entry.partition(": ")
            for entry in entries
        ]

        width = min(
            36,
            max(
                (
                    len(key) + 1
                    for key, separator, value in pairs
                    if separator
                ),
                default=0,
            ),
        )

        for key, separator, value in pairs:
            if separator:
                output.append(
                    f"  {key + ':':<{width}}  {value}"
                )
            else:
                output.append("  " + key)

    return "\n".join(output).rstrip() + "\n"

def render_system_information(browser, report):
    browser.document().setDefaultFont(browser.font())
    """Present existing diagnostic data using native Qt theme colors."""
    from PySide6.QtGui import QTextDocument

    palette = browser.palette()

    foreground = palette.color(QPalette.Text).name()
    background = palette.color(QPalette.Base).name()
    alternate = palette.color(QPalette.AlternateBase).name()
    muted = palette.color(QPalette.PlaceholderText).name()
    border = palette.color(QPalette.Mid).name()

    section_icons = {
        "System and build information": "computer",
        "Configuration": "preferences-system",
        "Runtime tools": "applications-system",
        "Required dependencies": "applications-system",
        "Optional dependencies": "preferences-desktop",
        "Installation integrity": "security-high",
        "Specialized capabilities": "applications-graphics",
        "Additional desktop tools": "preferences-desktop",
        "Format capabilities": "image-x-generic",
        "Dolphin integration": "system-file-manager",
        "Storage and caches": "drive-harddisk",
        "Storage": "drive-harddisk",
        "Privacy": "security-high",
    }

    def theme_icon(name, size=18):
        icon = QIcon.fromTheme(name)

        if icon.isNull():
            return ""

        image = icon.pixmap(size, size).toImage()
        url = QUrl(f"kimng-icon:/{name}-{size}")

        browser.document().addResource(
            QTextDocument.ImageResource,
            url,
            image,
        )

        return (
            f'<img src="{url.toString()}" '
            f'width="{size}" height="{size}"/>'
        )

    def status_icon(available):
        return theme_icon(
            "dialog-ok-apply" if available
            else "dialog-information",
            15,
        )

    sections = diagnostic_sections(report)

    html = [
        "<html><head>",
        '<meta charset="utf-8"/>',
        "<style>",
        f"body {{ color: {foreground}; "
        f"background-color: {background}; }}",
        f"h3 {{ color: {foreground}; "
        "font-size: 13pt; font-weight: 600; "
        "margin-top: 18px; margin-bottom: 7px; }",
        f".note {{ color: {muted}; "
        "margin-top: 5px; margin-bottom: 5px; }",
        f".key {{ color: {muted}; }}",
        f".value {{ color: {foreground}; font-weight: 600; }}",
        f"th {{ background-color: {alternate}; "
        "font-weight: 600; }",
        "</style></head><body>",
    ]

    def paragraph(text):
        html.append(
            f'<p class="note">{escape(text)}</p>'
        )

    def begin_table():
        html.append(
            '<table width="100%" cellspacing="0" '
            'cellpadding="6">'
        )

    def property_row(key, value, index, icon=""):
        bg = alternate if index % 2 == 0 else background

        html.append(
            f'<tr bgcolor="{bg}">'
            '<td width="36%" class="key">'
            f'{icon} {escape(key)}</td>'
            '<td class="value">'
            f'{escape(value)}</td>'
            '</tr>'
        )

    for heading, entries in sections:
        if heading == "Storage and caches":
            heading = "Storage"
            entries = [
                line for line in entries
                if not line.startswith((
                    "Persistent map cache:",
                    "No persistent map cache",
                    "Map cache",
                    "Cache location",
                ))
            ]

        icon = theme_icon(
            section_icons.get(
                heading,
                "dialog-information",
            )
        )

        html.append(
            f'<h3>{icon} {escape(heading)}</h3>'
        )

        html.append(
            f'<hr style="color: {border};"/>'
        )

        if heading == "Format capabilities":
            formats = []
            notes = []

            for line in entries:
                match = FORMAT_CAPABILITY_ROW.fullmatch(line)

                if match:
                    formats.append(match.groups())
                else:
                    notes.append(line)

            if formats:
                begin_table()

                html.append(
                    '<tr>'
                    '<th width="30%" align="left">Format</th>'
                    '<th width="35%">Read</th>'
                    '<th width="35%">Write</th>'
                    '</tr>'
                )

                for index, (name, read, write) in enumerate(formats):
                    bg = (
                        alternate
                        if index % 2 == 0
                        else background
                    )

                    html.append(
                        f'<tr bgcolor="{bg}">'
                        f'<td><b>{escape(name)}</b></td>'
                    )

                    for value in (read, write):
                        available = value == "Yes"

                        label = (
                            "Available"
                            if available
                            else "Unavailable"
                        )

                        color = (
                            foreground if available else muted
                        )

                        html.append(
                            f'<td align="center" '
                            f'style="color: {color};">'
                            f'{status_icon(available)} '
                            f'{label}</td>'
                        )

                    html.append("</tr>")

                html.append("</table>")

            for note in notes:
                paragraph(note)

            continue

        table_open = False
        row_index = 0

        for line in entries:
            key, separator, value = line.partition(": ")

            if not separator:
                if table_open:
                    html.append("</table>")
                    table_open = False

                paragraph(line)
                continue

            if not table_open:
                begin_table()
                table_open = True

            icon = ""

            if heading == "Specialized capabilities":
                status, separator, detail = value.partition("; ")

                if status == "Available":
                    icon = theme_icon("dialog-ok-apply")
                elif status in ("Blocked", "Unavailable"):
                    icon = theme_icon("dialog-warning")
                else:
                    icon = theme_icon("dialog-information")

            elif heading in (
                "Runtime tools",
                "Additional desktop tools",
                "Required dependencies",
                "Optional dependencies",
            ):
                icon = status_icon(
                    value != "not found"
                    and not value.startswith("Unavailable")
                )

            property_row(
                key,
                value,
                row_index,
                icon,
            )

            row_index += 1

        if table_open:
            html.append("</table>")

    html.append("</body></html>")

    browser.setHtml("".join(html))
    browser.document().setDocumentMargin(10)
    browser.verticalScrollBar().setValue(0)
