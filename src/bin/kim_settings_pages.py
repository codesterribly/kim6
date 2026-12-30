"""Informational pages for the KIMng Settings dialog."""

import os
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QScrollArea,
    QFrame, QLabel, QGroupBox, QFormLayout,
    QTextBrowser, QTextEdit,
)

from kim_translation import tr


def build_information_pages(
    dialog, tabs, about_path, *,
    build_information, settings_page_heading,
    guide_browser_button,
):
    """Construct and register informational Settings pages."""
    about_tab = QWidget()
    about_layout = QVBoxLayout(about_tab)

    about_scroll = QScrollArea()
    about_scroll.setWidgetResizable(True)
    about_scroll.setFrameShape(QFrame.NoFrame)
    about_scroll.setAlignment(Qt.AlignLeft | Qt.AlignTop)

    about_content = QWidget()
    about_content.setMaximumWidth(820)

    content_layout = QVBoxLayout(about_content)
    content_layout.setSpacing(14)

    resource_root = Path(about_path).resolve().parent

    def about_resource(relative):
        for base in (
            resource_root,
            resource_root.parent,
            resource_root.parent.parent,
        ):
            candidate = base / relative

            if candidate.is_file():
                return candidate

        return resource_root / relative

    header = QHBoxLayout()
    header.setSpacing(20)

    logo = QLabel()
    logo.setAlignment(Qt.AlignCenter)
    logo.setFixedSize(112, 112)

    # Use the existing raster branding asset because QtSvg
    # does not support every element in the approved source SVG.
    logo_path = about_resource("docs/images/kimng-brand-icon.png")

    if logo_path.is_file():
        icon = QIcon(str(logo_path))

        if not icon.isNull():
            logo.setPixmap(icon.pixmap(100, 100))

    header.addWidget(logo)

    identity = QVBoxLayout()

    name = QLabel("KIMng")
    font = name.font()
    font.setBold(True)
    font.setPointSizeF(max(font.pointSizeF(), 10) * 2.3)
    name.setFont(font)
    identity.addWidget(name)

    tagline = QLabel(tr("Image tools, right where you need them."))
    tagline.setWordWrap(True)
    identity.addWidget(tagline)
    identity.addWidget(QLabel(tr("For KDE Plasma 6 and Dolphin")))

    header.addLayout(identity, 1)
    content_layout.addLayout(header)

    description = QLabel(
        tr(
            "Image processing, conversion, organization, metadata "
            "and reusable workflows integrated directly into Dolphin."
        )
    )
    description.setWordWrap(True)
    content_layout.addWidget(description)

    build_group = QGroupBox(tr("Build information"))
    build_form = QFormLayout(build_group)
    build = build_information()

    for label, key in (
        (tr("Release status:"), "release"),
        (tr("Git revision:"), "revision"),
        (tr("Source status:"), "checkout"),
        (tr("Build ID:"), "build"),
    ):
        value = QLabel(build[key])
        value.setTextFormat(Qt.PlainText)
        value.setWordWrap(True)
        value.setTextInteractionFlags(Qt.TextSelectableByMouse)
        build_form.addRow(label, value)

    content_layout.addWidget(build_group)

    project_group = QGroupBox(tr("Project"))
    project_layout = QVBoxLayout(project_group)

    for url, label in (
        (
            "https://github.com/codesterribly/kim6",
            tr("KIMng source code and project updates"),
        ),
        (
            "https://github.com/KIM-6/kim6",
            tr("Original KIM6 project"),
        ),
    ):
        link = QLabel(f'<a href="{url}">{label}</a>')
        link.setOpenExternalLinks(True)
        project_layout.addWidget(link)

    project_layout.addWidget(
        QLabel(tr("Free and open-source software."))
    )
    content_layout.addWidget(project_group)

    credits_group = QGroupBox(tr("Contributors and acknowledgments"))
    credits_layout = QVBoxLayout(credits_group)

    credits = Path(about_path).read_text(
        encoding="utf-8"
    ).partition("\nProject updates:")[0].strip()

    credits_label = QLabel(credits)
    credits_label.setTextFormat(Qt.PlainText)
    credits_label.setWordWrap(True)
    credits_label.setTextInteractionFlags(Qt.TextSelectableByMouse)

    credits_layout.addWidget(credits_label)
    content_layout.addWidget(credits_group)
    content_layout.addStretch()

    about_scroll.setWidget(about_content)
    about_layout.addWidget(about_scroll, 1)
    tabs.addTab(about_tab, tr("About"))

    news_tab = QWidget()
    news_layout = QVBoxLayout(news_tab)

    news_layout.addWidget(settings_page_heading(
        tr("What's new"),
        tr("Changes documented for this KIMng development build."),
    ))

    news_view = QTextBrowser()
    news_view.setMaximumWidth(900)
    news_view.setFrameShape(QFrame.NoFrame)
    news_view.setOpenLinks(False)
    news_view.setOpenExternalLinks(False)

    changelog = about_resource("CHANGELOG.md")

    if changelog.is_file():
        try:
            news_view.setMarkdown(
                changelog.read_text(encoding="utf-8", errors="replace")
            )
        except OSError as error:
            news_view.setPlainText(
                tr("Installed release notes could not be read: {error}").format(
                    error=error
                )
            )
    else:
        news_view.setPlainText(tr("Installed release notes are unavailable."))

    news_layout.addWidget(news_view, 1)
    tabs.addTab(news_tab, tr("What's new"))


    # License and manual tabs supplement the existing menu actions.

    license_path = about_resource("LICENSE.md")
    manual_path = about_resource("docs/index.html")

    license_tab = QWidget()
    license_layout = QVBoxLayout(license_tab)
    license_view = QTextEdit()
    license_view.setReadOnly(True)

    if license_path.is_file():
        try:
            license_view.setPlainText(
                license_path.read_text(encoding="utf-8", errors="replace")
            )
        except OSError as error:
            license_view.setPlainText(
                tr("Installed license could not be read: {error}").format(
                    error=error
                )
            )
    else:
        license_view.setPlainText(tr("Installed license not found."))

    license_layout.addWidget(license_view)
    tabs.addTab(license_tab, tr("License"))

    manual_tab = QWidget()
    manual_layout = QVBoxLayout(manual_tab)
    manual_layout.addWidget(settings_page_heading(
        tr("User guide"),
        tr("Open the installed KIMng User Guide in your default web browser."),
    ))

    manual_exists = manual_path.is_file()
    manual_readable = manual_exists and os.access(manual_path, os.R_OK)

    manual_status = QLabel(
        tr("The illustrated HTML User Guide opens in your default browser.")
        if manual_readable
        else tr("Installed HTML User Guide not found.")
        if not manual_exists
        else tr("Installed HTML User Guide cannot be read.")
    )
    manual_status.setWordWrap(True)
    manual_layout.addWidget(manual_status)

    open_guide_button = guide_browser_button(
        dialog,
        None,
        QUrl.fromLocalFile(str(manual_path)),
        enabled=manual_readable,
    )
    open_guide_button.setObjectName("manualOpenGuide")
    open_guide_button.setIcon(QIcon.fromTheme("help-contents"))
    open_guide_button.setText(tr("Open User Guide…"))

    manual_controls = QHBoxLayout()
    manual_controls.addWidget(open_guide_button)
    manual_controls.addStretch()
    manual_layout.addLayout(manual_controls)
    manual_layout.addStretch()

    tabs.addTab(manual_tab, tr("User guide"))


    return about_tab, news_tab, license_tab, manual_tab
