"""Word-list screening for offensive language in web search results.

Text is normalised (case, accents, look-alike characters), split into tokens and
each token is tested against the word lists in ``data/offensive_terms.json``.
A token is flagged only when it equals a listed term exactly; longer words that
merely contain a listed term are not flagged. See specs/019-trademark-web-result-masking.
"""

from __future__ import annotations

import json
import unicodedata
from functools import lru_cache
from pathlib import Path

_DATA_FILE = Path(__file__).resolve().parent / "data" / "offensive_terms.json"

_LOOKALIKES = str.maketrans(
    {
        "@": "a",
        "4": "a",
        "3": "e",
        "1": "i",
        "!": "i",
        "|": "i",
        "0": "o",
        "5": "s",
        "$": "s",
        "7": "t",
    }
)
_SYMBOLS = "@$!|"
_FILLERS = "*_#"
_WILDCARDS = "*_#@"
_MAX_WILDCARDS = 2
_MIN_FIXED_LETTERS = 2
_URL_SEPARATORS = str.maketrans({"_": " "})
_MIN_SEPARATED_RUN = 3


def _is_latin(char: str) -> bool:
    code = ord(char)
    return code < 0x2B0 or 0x1E00 <= code <= 0x1EFF


def _fold(text: str) -> str:
    """Lower-case and strip Latin accents; Devanagari marks are kept."""
    folded = unicodedata.normalize("NFKC", text).casefold()
    kept: list[str] = []
    previous_base = ""
    for char in unicodedata.normalize("NFD", folded):
        category = unicodedata.category(char)
        if category == "Mn" and previous_base and _is_latin(previous_base):
            continue
        if not category.startswith("M"):
            previous_base = char
        kept.append(char)
    return unicodedata.normalize("NFC", "".join(kept))


def normalise(text: str) -> str:
    """Lower-case, strip Latin accents and map look-alike characters."""
    if not text:
        return ""
    return _fold(text).translate(_LOOKALIKES)


def _tokenise(folded: str) -> list[str]:
    tokens: list[str] = []
    current: list[str] = []
    for char in folded:
        if unicodedata.category(char)[0] in "LNM" or char in _SYMBOLS or char in _FILLERS:
            current.append(char)
        elif current:
            tokens.append("".join(current))
            current = []
    if current:
        tokens.append("".join(current))
    return tokens


def _collapse(form: str, limit: int) -> str:
    """Reduce runs of the same character to at most ``limit`` characters."""
    out: list[str] = []
    for char in form:
        if len(out) >= limit and all(previous == char for previous in out[-limit:]):
            continue
        out.append(char)
    return "".join(out)


def _with_stretched(forms: set[str]) -> set[str]:
    expanded = set(forms)
    for form in forms:
        expanded.add(_collapse(form, 2))
        expanded.add(_collapse(form, 1))
    return expanded


def _variants(raw: str) -> list[str]:
    """Candidate forms of a raw token: look-alikes, dropped fillers, stretched letters."""
    if not any(char.isalpha() for char in raw):
        return []
    stripped = raw.strip(_SYMBOLS + _FILLERS)
    forms: set[str] = set()
    for source in (raw, stripped):
        forms.add(source.translate(_LOOKALIKES))
        forms.add("".join(char for char in source if char not in _WILDCARDS).translate(_LOOKALIKES))
    return [form for form in _with_stretched(forms) if form]


def _wildcard_matches(raw: str, terms: frozenset[str]) -> bool:
    """Each filler or @ stands for one unknown letter ("f*ck", "sh*t")."""
    wildcards = sum(1 for char in raw if char in _WILDCARDS)
    if not wildcards or wildcards > _MAX_WILDCARDS or not any(char.isalpha() for char in raw):
        return False
    pattern = [char if char in _WILDCARDS else char.translate(_LOOKALIKES) for char in raw]
    if len(pattern) - wildcards < _MIN_FIXED_LETTERS:
        return False
    return any(
        len(term) == len(pattern)
        and all(char in _WILDCARDS or char == actual for char, actual in zip(pattern, term, strict=True))
        for term in terms
    )


def _joined_single_letter_runs(tokens: list[str]) -> list[str]:
    joined: list[str] = []
    run: list[str] = []
    for token in [*tokens, ""]:
        if len(token) == 1 and token.isascii() and token.isalnum():
            run.append(token)
            continue
        text = "".join(run)
        if len(run) >= _MIN_SEPARATED_RUN and any(char.isalpha() for char in text):
            joined.append(text.translate(_LOOKALIKES))
        run = []
    return joined


@lru_cache(maxsize=1)
def _load_terms() -> frozenset[str]:
    raw = json.loads(_DATA_FILE.read_text(encoding="utf-8"))
    terms: set[str] = set()
    for entries in raw.get("terms", {}).values():
        terms.update(normalise(str(entry).strip()) for entry in entries)
    terms.discard("")
    return frozenset(terms)


def clear_cache() -> None:
    """Drop the cached word list (used by tests and after editing the file)."""
    _load_terms.cache_clear()


def is_offensive(text: str) -> bool:
    """True when any whole word of ``text`` is a listed term."""
    if not text:
        return False
    terms = _load_terms()
    raw_tokens = _tokenise(_fold(text))
    candidates = [form for raw in raw_tokens for form in _variants(raw)]
    candidates.extend(_joined_single_letter_runs(raw_tokens))
    if any(candidate in terms for candidate in candidates):
        return True
    return any(_wildcard_matches(raw, terms) for raw in raw_tokens)


def screen_result(title: str, snippet: str, url: str) -> bool:
    """True when the title, snippet or link address contains offensive language."""
    return any(
        is_offensive(part or "")
        for part in (title, snippet, (url or "").translate(_URL_SEPARATORS))
    )
