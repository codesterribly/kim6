"""Encode a literal executable path for a Desktop Entry Exec value.

This is Desktop Entry syntax, never a shell command or a replacement string.
"""


DIRECT_MODULES = frozenset({
    "kim_composition.py",
    "kim_compress.py",
    "kim_convert.py",
    "kim_date_dialog.py",
    "kim_extensions_dialog.py",
    "kim_gallery_chooser.py",
    "kim_icon_dialog.py",
    "kim_image_ops_dialog.py",
    "kim_location_dialog.py",
    "kim_metadata_launch.py",
    "kim_metadata_workflow.py",
    "kim_pdf_extract.py",
    "kim_pdf_pages.py",
    "kim_recipe_core.py",
    "kim_rename.py",
    "kim_resize.py",
    "kim_transform.py",
    "kim_video_audio.py",
    "kim_video_convert.py",
    "kim_video_frames.py",
    "kim_video_gif.py",
})


def exec_argument(text):
    if any(ord(c) < 32 or 127 <= ord(c) < 160 for c in text):
        raise ValueError('Control character in dispatcher path')
    # Field codes are expanded once, after argument unquoting.
    literal = text.replace('%', '%%')
    quoted = '"' + ''.join('\\' + c if c in '\\"`$' else c for c in literal) + '"'
    # The Desktop Entry string layer is decoded BEFORE Exec argument quoting.
    return quoted.replace('\\', '\\\\')


if __name__ == '__main__':
    import sys
    if len(sys.argv) != 2:
        sys.exit('Usage: kim_desktop_exec.py EXECUTABLE_PATH')
    try:
        print(exec_argument(sys.argv[1]))
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(2)
