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
