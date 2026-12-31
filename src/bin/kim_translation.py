"""Shared gettext helpers without graphical dependencies.

Supports singular, plural, context, and contextual plural lookups with
cached catalog loading, environment-variable override handling, and
safe English fallback.
"""
from __future__ import annotations

import gettext
import os
from pathlib import Path

DOMAIN = "kimng"
_RTL_PREFIXES = frozenset({"ar", "fa", "he", "iw", "ps", "sd", "ug", "ur", "yi"})
_CATALOG_CACHE: dict[tuple[str, tuple[str, ...]], gettext.NullTranslations] = {}


_DEFAULT_LOCALEDIR = str(Path(__file__).resolve().parent.parent / "locale")


def _localedir() -> str:
    override = os.environ.get("TEXTDOMAINDIR")
    if override:
        return override
    return _DEFAULT_LOCALEDIR


def _active_languages() -> tuple[str, ...]:
    languages: list[str] = []
    env_lang = os.environ.get("LANGUAGE")
    if env_lang:
        languages.extend(part for part in env_lang.split(":") if part)
    for var in ("LC_ALL", "LC_MESSAGES", "LANG"):
        val = os.environ.get(var)
        if val:
            languages.append(val)
            break
    return tuple(languages)


def _catalog() -> gettext.NullTranslations:
    localedir = _localedir()
    languages = _active_languages()
    key = (localedir, languages)
    cached = _CATALOG_CACHE.get(key)
    if cached is not None:
        return cached
    if not languages or languages[0] in ("C", "POSIX"):
        catalog: gettext.NullTranslations = gettext.NullTranslations()
    else:
        catalog = gettext.translation(
            DOMAIN,
            localedir=localedir,
            languages=list(languages),
            fallback=True,
        )
    if len(_CATALOG_CACHE) < 32:
        _CATALOG_CACHE[key] = catalog
    return catalog


def current_locale() -> str:
    """Return the active display locale identifier without mutating process locale."""
    languages = _active_languages()
    return languages[0] if languages else "C"


def is_rtl_locale(locale: str | None = None) -> bool:
    """Return whether the given or active locale uses a right-to-left script."""
    code = (current_locale() if locale is None else locale).split("_", 1)[0].split("-", 1)[0].split(".", 1)[0].casefold()
    return code in _RTL_PREFIXES


def tr(text: str) -> str:
    """Translate a singular UI message."""
    return _catalog().gettext(text)


def trn(singular: str, plural: str, n: int) -> str:
    """Translate a pluralized UI message according to active catalog rules."""
    return _catalog().ngettext(singular, plural, n)


def trc(context: str, text: str) -> str:
    """Translate a singular UI message disambiguated by translator context."""
    return _catalog().pgettext(context, text)


def trnc(context: str, singular: str, plural: str, n: int) -> str:
    """Translate a pluralized UI message disambiguated by translator context."""
    return _catalog().npgettext(context, singular, plural, n)


def N_(text: str) -> str:
    """Mark deferred help messages for gettext extraction."""
    return text


_LOCALE_SEPARATORS: dict[str, tuple[str, str]] = {
    "de": (".", ","),
    "es": (".", ","),
    "it": (".", ","),
    "pt": (".", ","),
    "fr": ("\u00a0", ","),
}


def _locale_separators(locale: str | None = None) -> tuple[str, str]:
    raw = current_locale() if locale is None else locale
    lang = raw.split("_", 1)[0].split("-", 1)[0].split(".", 1)[0].casefold()
    return _LOCALE_SEPARATORS.get(lang, (",", "."))


def format_number(value: int | float, decimals: int = 0, *, locale: str | None = None) -> str:
    """Format a number for human display without mutating process locale.

    Never pass the returned string back into calculations, sorting keys,
    or interchange formats.
    """
    thousands, decimal = _locale_separators(locale)
    formatted = f"{value:,.{decimals}f}"
    if thousands == "," and decimal == ".":
        return formatted
    return formatted.replace(",", "\x00").replace(".", decimal).replace("\x00", thousands)


def format_percent(value: int | float, decimals: int = 1, *, locale: str | None = None) -> str:
    """Format a percentage (0-100) for human display."""
    return format_number(value, decimals, locale=locale) + "%"


def format_duration(seconds: int | float, *, locale: str | None = None) -> str:
    """Format a non-negative duration in seconds for human display."""
    total = max(0, int(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return tr("{hours} h {minutes} min").format(hours=hours, minutes=minutes)
    if minutes:
        return tr("{minutes} min {seconds} s").format(minutes=minutes, seconds=secs)
    return tr("{seconds} s").format(seconds=secs)
