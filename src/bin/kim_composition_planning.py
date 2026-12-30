"""Headless composition settings validation and geometry planning.

Contains pure configuration constants, validation, and layout planning for
PDF Album, Print PDF, Contact Sheet, Collage, and HTML Gallery without Qt,
subprocess execution, or publication dependencies.
"""

from __future__ import annotations

import random
import re
import shutil

PDF_LAYOUTS = {
    "album": {
        "1": (1, 1, 575, 820, 595, 842),
        "2": (1, 1, 820, 575, 842, 595),
        "3": (1, 2, 380, 285, 842, 595),
        "4": (2, 1, 285, 427, 595, 842),
        "5": (2, 2, 410, 280, 842, 595),
        "6": (3, 2, 185, 277, 595, 842),
        "7": (3, 4, 270, 135, 842, 595),
        "8": (4, 4, 200, 135, 842, 595),
    },
    "print": {
        "1": (2, 2, 368, 255, 842, 595),
        "2": (1, 2, 283, 425, 842, 1191),
        "3": (1, 2, 326, 425, 842, 1191),
        "4": (1, 2, 369, 510, 842, 1191),
        "5": (1, 1, 709, 567, 842, 595),
        "6": (3, 2, 160, 300, 595, 842),
        "7": (4, 5, 110, 150, 595, 842),
    },
}


def validate_pdf_settings(operation, settings, source_count):
    """Reject invalid or incomplete reviewed PDF configuration."""
    if operation not in PDF_LAYOUTS:
        raise ValueError("Invalid PDF composition operation.")

    if settings.get("layout") not in PDF_LAYOUTS[operation]:
        raise ValueError("Invalid PDF layout.")

    if source_count < 1:
        raise ValueError("No approved images.")

    if operation == "print":
        if set(settings) != {"layout"}:
            raise ValueError("Unexpected Print configuration.")
        return

    if source_count > 200:
        raise ValueError("PDF Album supports up to 200 images.")

    if set(settings) != {
        "layout", "caption_mode", "capture_date",
        "camera_lens", "captions",
    }:
        raise ValueError("Incomplete PDF Album configuration.")

    if settings["caption_mode"] not in (
        "none", "embedded", "filename", "custom"
    ):
        raise ValueError("Invalid caption source.")

    for key in ("capture_date", "camera_lens"):
        if type(settings[key]) is not bool:
            raise ValueError("Invalid annotation setting.")

    captions = settings["captions"]

    if (
        not isinstance(captions, (list, tuple))
        or len(captions) != source_count
        or any(
            not isinstance(value, str)
            or "\0" in value
            or len(value) > 16384
            for value in captions
        )
    ):
        raise ValueError("Invalid ordered caption inventory.")


CONTACT_DEFAULTS = {
    "paper": "letter",
    "orientation": "portrait",
    "grid": "auto",
    "labels": "both",
    "fit": "fit",
    "background": "white",
    "dpi": "300",
    "title": "Contact Sheet",
    "font_size": "auto",
    "label_placement": "below",
}

CONTACT_CHOICES = {
    "paper": ("letter", "a4"),
    "orientation": ("portrait", "landscape"),
    "grid": ("auto", "3x4", "4x5", "5x7"),
    "labels": (
        "number", "filename", "both", "none",
        "capture", "camera", "embedded",
    ),
    "fit": ("fit", "fill"),
    "background": ("white", "black"),
    "dpi": ("150", "300"),
    "font_size": ("auto", "small", "medium", "large"),
    "label_placement": ("above", "below"),
}


def validate_contact_settings(settings):
    if set(settings) != set(CONTACT_DEFAULTS):
        raise ValueError("Invalid Contact Sheet configuration.")

    for name, choices in CONTACT_CHOICES.items():
        if settings[name] not in choices:
            raise ValueError(
                f"Invalid Contact Sheet setting: {name}"
            )

    title = settings["title"]

    if (
        not isinstance(title, str)
        or len(title) > 150
        or any(char in title for char in "\r\n\0")
    ):
        raise ValueError("Invalid Contact Sheet heading.")

    if settings["labels"] in ("capture", "camera", "embedded"):
        if not shutil.which("exiftool"):
            raise ValueError(
                "ExifTool is required for metadata-derived captions."
            )


def contact_dimensions(settings):
    """Derive raster dimensions from verified PDF point geometry."""
    dpi = int(settings["dpi"])

    pdf_width, pdf_height = (
        (612, 792)
        if settings["paper"] == "letter"
        else (595, 842)
    )

    if settings["orientation"] == "landscape":
        pdf_width, pdf_height = pdf_height, pdf_width

    width = (pdf_width * dpi + 71) // 72
    height = (pdf_height * dpi + 71) // 72

    return width, height, pdf_width, pdf_height


def contact_page_plans(dimensions, settings, width, height):
    from kim_annotations import automatic_contactsheet_plan

    dpi = int(settings["dpi"])

    if settings["grid"] == "auto":
        return automatic_contactsheet_plan(
            dimensions, width, height, dpi,
            settings["labels"],
            settings["font_size"],
            settings["fit"],
        )

    columns, rows = map(int, settings["grid"].split("x"))

    tile_width = (width - dpi // 2) // columns - dpi // 10
    tile_height = (height - dpi) // rows - dpi // 5

    if min(tile_width, tile_height) < 60:
        raise ValueError("Contact Sheet cells are too small.")

    medium = max(12, min(40, dpi // 9))

    pixels = {
        "auto": min(
            dpi * 4 // (9 * columns),
            tile_height // 5,
        ),
        "small": medium * 4 // 5,
        "medium": medium,
        "large": medium * 5 // 4,
    }[settings["font_size"]]

    label_height = tile_height // 4
    pixels = max(4, min(pixels, label_height * 3 // 5))

    capacity = columns * rows

    return [
        (
            first, min(first + capacity, len(dimensions)),
            columns, rows,
            tile_width, tile_height,
            label_height, pixels,
            0, 0, 0, 0,
        )
        for first in range(0, len(dimensions), capacity)
    ]


COLLAGE_LAYOUTS = ("grid", "mosaic", "hero", "filmstrip", "scattered")

COLLAGE_MAX_IMAGES = 200
COLLAGE_MAX_SPACING = 100

COLLAGE_FRAME_GEOMETRY = {
    "none": (0, 0),
    "thin": (5, 0),
    "polaroid": (14, 28),
}


def collage_slots(settings, count):
    canvas = settings["canvas"]

    if not re.fullmatch(r"[1-9][0-9]{2,3}x[1-9][0-9]{2,3}", canvas):
        raise ValueError(
            "Enter canvas dimensions as WIDTHxHEIGHT, "
            "with each dimension between 100 and 8192 pixels."
        )

    width, height = map(int, canvas.split("x"))
    gap = settings["gap"]
    layout = settings["layout"]

    if max(width, height) > 8192:
        raise ValueError(
            "Canvas dimensions cannot exceed 8192 pixels."
        )

    if not 1 <= count <= COLLAGE_MAX_IMAGES:
        raise ValueError(
            f"Select between 1 and {COLLAGE_MAX_IMAGES} images."
        )

    if not 0 <= gap <= COLLAGE_MAX_SPACING:
        raise ValueError(
            f"Spacing must be between 0 and "
            f"{COLLAGE_MAX_SPACING} pixels."
        )

    if layout not in COLLAGE_LAYOUTS:
        raise ValueError("Select a supported collage layout.")

    if settings["fit"] not in ("fit", "fill"):
        raise ValueError("Select a supported image placement.")

    if settings["frame"] not in COLLAGE_FRAME_GEOMETRY:
        raise ValueError("Select a supported image border.")

    if type(settings["shadow"]) is not bool:
        raise ValueError("Invalid drop-shadow setting.")

    if (
        not re.fullmatch(
            r"[A-Za-z0-9#(),._%+ -]{1,64}",
            settings["background"],
        )
        or ".." in settings["background"]
    ):
        raise ValueError(
            "Enter a valid background color."
        )

    if count == 1:
        layout = "grid"

    if layout == "grid":
        cols = 1
        while cols * cols * 2 < count * 3:
            cols += 1
        cols = min(cols, count)
        rows = (count + cols - 1) // cols
    elif layout == "mosaic":
        cols, rows = 2, (count + 2) // 3
    elif layout == "hero":
        cols = 1 if count <= 2 else 2
        rows = max(1, (count - 1 + cols - 1) // cols)
    else:
        cols = min(4, count)
        rows = (count + cols - 1) // cols

    border, bottom = COLLAGE_FRAME_GEOMETRY[settings["frame"]]

    slots = []

    for index in range(count):
        row, col = divmod(index, cols)

        if layout == "scattered":
            cw, ch = width // cols, height // rows
            sw = cw * 94 // 100 - gap
            sh = ch * 94 // 100 - gap
            x = width * 4 // 100 + col * cw * 87 // 100
            y = height * 5 // 100 + row * ch * 87 // 100

        elif layout in ("grid", "filmstrip"):
            sw = (width - gap * (cols + 1)) // cols
            sh = (height - gap * (rows + 1)) // rows
            x = gap + col * (sw + gap)
            y = gap + row * (sh + gap)

        elif layout == "mosaic":
            row, col = divmod(index, 3)
            ch = (height - gap * (rows + 1)) // rows
            y = gap + row * (ch + gap)

            if count - row * 3 == 1:
                x, sw, sh = gap, width - 2 * gap, ch
            elif col == 0:
                x, sw, sh = gap, (width - 3 * gap) * 2 // 3, ch
            else:
                sw = width - 3 * gap - (width - 3 * gap) * 2 // 3
                x = width - gap - sw
                sh = ch if count - row * 3 == 2 else (ch - gap) // 2
                if col == 2:
                    y += sh + gap

        else:
            if index == 0:
                x, y = gap, gap
                sw = (width - 3 * gap) * 3 // 5
                sh = height - 2 * gap
            else:
                row, col = divmod(index - 1, cols)
                cw = (width - 3 * gap) * 2 // 5
                sw = (cw - (cols - 1) * gap) // cols
                sh = (height - gap * (rows + 1)) // rows
                x = width - gap - cw + col * (sw + gap)
                y = gap + row * (sh + gap)

        if sw <= 2 * border or sh <= 2 * border + bottom:
            raise ValueError(
                f"The selected canvas cannot fit {count} images "
                "with this layout, spacing and border. "
                "Increase the canvas size, reduce spacing, "
                "change the layout or choose fewer images."
            )

        slots.append((x, y, sw, sh))

    return tuple(slots)


def freeze_collage_settings(settings, count):
    settings = dict(settings)
    settings["slots"] = collage_slots(settings, count)
    rng = random.SystemRandom()
    scattered = settings["layout"] == "scattered" and count > 1

    settings["angles"] = tuple(
        rng.randint(-15, 15) if scattered else 0
        for _ in range(count)
    )

    return settings


def validate_gallery_settings(settings, count):
    if not 1 <= count <= 200:
        raise ValueError("Select between 1 and 200 gallery images.")

    if settings["theme"] not in ("dark", "light"):
        raise ValueError("Invalid gallery theme.")

    if settings["resolution"] not in (1920, 3840):
        raise ValueError("Invalid gallery resolution.")

    if not 1 <= settings["columns"] <= 100:
        raise ValueError("Invalid gallery column count.")

    if len(settings["captions"]) != count:
        raise ValueError("Invalid gallery caption inventory.")

    for text in (
        settings["title"],
        settings["author"],
        *settings["captions"],
    ):
        if not isinstance(text, str) or "\0" in text:
            raise ValueError("Invalid gallery text.")
