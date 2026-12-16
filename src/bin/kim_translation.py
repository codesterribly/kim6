"""Shared gettext helpers without graphical dependencies."""

def tr(text):
    import gettext
    import os
    from pathlib import Path
    return gettext.translation('kimng',localedir=os.environ.get('TEXTDOMAINDIR') or
        Path(__file__).resolve().parent.parent/'locale',fallback=True).gettext(text)


def N_(text):
    """Mark deferred help messages for gettext extraction."""
    return text
