"""Evidence-first comparison of catalog leads to local people.

No identity scores, merges, automatic claims, network requests or generated ancestry.
Only supplied names and directly cited source facts are considered. Catalog
metadata is not a birth, death, marriage or parentage record.
"""
from __future__ import annotations

from collections.abc import Mapping
import unicodedata

MAX_NAME_LENGTH = 256
# Scripts written without spaces between words, and Hangul, where particles are attached to the name. The limits of
# a name cannot be seen there. Beginnings of the Unicode character names.
NO_WORD_LIMITS = ("CJK", "IDEOGRAPHIC", "HIRAGANA", "KATAKANA", "HALFWIDTH KATAKANA", "BOPOMOFO", "HANGUL",
                  "HALFWIDTH HANGUL", "THAI", "LAO", "KHMER", "MYANMAR", "TIBETAN", "YI SYLLABLE")


def _clean(value: object) -> str:
    return " ".join(value.strip().split()) if isinstance(value, str) else ""


def _fold(value: str) -> str:
    return unicodedata.normalize("NFC", _clean(value)).casefold()


def _is_word(char: str) -> bool:
    # U+02BC is an apostrophe that Unicode calls a letter; it ends a word like the other apostrophes.
    return unicodedata.category(char)[0] in "LMN" and char != "\u02bc"


def _changes_letter(char: str) -> bool:
    """A mark that belongs to the letter before it; variation selectors only choose the shape of a character."""
    return unicodedata.category(char)[0] == "M" and "VARIATION SELECTOR" not in unicodedata.name(char, "")


def _mention(name: str, text: str) -> str | None:
    """"whole" if the name stands alone in the text, "unclear" if its script does not show where a name ends,
    None if it is absent or only inside other words (see _words_around)."""
    found = None
    at = text.find(name)
    while at >= 0:
        end = at + len(name)
        joined = unclear = False
        if end < len(text) and _changes_letter(text[end]):
            joined = True
        for edge, neighbour in ((name[0], text[at - 1:at]), (name[-1], text[end:end + 1])):
            if neighbour and _is_word(edge) and _is_word(neighbour):
                if unicodedata.name(edge, "").startswith(NO_WORD_LIMITS):
                    unclear = True
                elif not unicodedata.name(neighbour, "").startswith(NO_WORD_LIMITS):
                    joined = True
        if not joined and not unclear:
            return "whole"
        if not joined:
            found = "unclear"
        at = text.find(name, at + 1)
    return found


def _words_around(name: str, text: str) -> list[str]:
    """The words of the text that contain the name: an inflected form ("Иванова") or an unrelated word ("Annual").
    Only a person can tell which."""
    folded, wanted = _fold(text), _fold(name)
    words = unicodedata.normalize("NFC", _clean(text)).split(" ")
    found = []
    at = folded.find(wanted)
    while at >= 0:
        last = folded.count(" ", 0, at + len(wanted)) + 1
        found.append(" ".join(words[folded.count(" ", 0, at):last]).strip(".,;:!?()[]\"'«»“”„"))
        at = folded.find(wanted, at + 1)
    return list(dict.fromkeys(found))


def _person_names(person: Mapping) -> dict[str, bool]:
    """The names to compare, each with whether it is only another reading of one (see gedcom._readings)."""
    names = person.get("names", [])
    if not isinstance(names, list):
        raise ValueError("Person names must be a list")
    result: dict[str, bool] = {}
    for entry in names:
        if not isinstance(entry, Mapping):
            raise ValueError("Person name entry must be an object")
        value = _clean(entry.get("original"))
        if value and len(value) <= MAX_NAME_LENGTH:
            result[value] = False
        # A transliteration is compared only when it was supplied in the case;
        # it must not be synthesized from a surname or guessed Hanja/Nom.
        supplied = _clean(entry.get("transliteration"))
        if supplied and len(supplied) <= MAX_NAME_LENGTH:
            result[supplied] = False
        readings = entry.get("other_readings", [])
        if not isinstance(readings, list):
            raise ValueError("Other readings of a person name must be a list")
        for reading in map(_clean, readings):
            if reading and len(reading) <= MAX_NAME_LENGTH:
                result.setdefault(reading, True)
    return result


def compare_catalog_lead(person: Mapping, record: Mapping,
                         *, cited_source_groups: list[str] | None = None) -> dict:
    """Return review signals only. No probabilistic or proven-identity label.

    `record` must use online.py's normalized lead contract. This comparison
    does not authenticate a source or resolve identity. A search result is not
    an independent witness just because it is a different web page.
    """
    if not isinstance(person, Mapping) or not isinstance(record, Mapping):
        raise ValueError("Person and record must be objects")
    person_id = person.get("id")
    record_id = record.get("record_id")
    source_id = record.get("source_id")
    if not isinstance(person_id, str) or not person_id.strip():
        raise ValueError("Person requires an ID")
    if not isinstance(record_id, str) or not record_id.strip():
        raise ValueError("Catalog lead requires a record ID")
    if not isinstance(source_id, str) or not source_id.strip():
        raise ValueError("Catalog lead requires a source ID")
    if record.get("kind") != "archival_catalog_lead":
        raise ValueError("Only normalized archival catalog leads can be compared")
    if record.get("identity_verified") is True:
        raise ValueError("Catalog leads cannot assert verified identity")
    names = _person_names(person)
    title = _clean(record.get("title_as_cataloged"))
    contributor = _clean(record.get("contributors_as_cataloged"))
    haystack = [title, contributor]
    signals = []
    for name, other_reading in names.items():
        literal = {_mention(name, candidate) for candidate in haystack} - {None}
        casefold = {_mention(_fold(name), _fold(candidate)) for candidate in haystack} - {None}
        if literal:
            signal = {"type": "literal_name_mention", "name_as_supplied": name,
                      "interpretation": "Catalog metadata contains the supplied name; person identity is unverified"}
        elif casefold:
            signal = {"type": "casefold_name_mention", "name_as_supplied": name,
                      "interpretation": "Case-insensitive catalog mention only; inspect original script"}
        else:
            inside = list(dict.fromkeys(word for field in haystack for word in _words_around(name, field)))
            if inside:
                more = f" and {len(inside) - 5} more" if len(inside) > 5 else ""
                signals.append({"type": "name_only_inside_longer_words", "name_as_supplied": name,
                                "interpretation": f"Not counted as a mention: '{name}' stands only inside "
                                                  f"{', '.join(inside[:5])}{more}. This may be another form of the "
                                                  "name or an unrelated word; read the catalog entry"})
            continue
        if "whole" not in (literal or casefold):
            signal["interpretation"] += ("; this script does not show where a name ends, so it may be part of a "
                                         "longer name or word")
        if other_reading:
            signal["interpretation"] += ("; this is another reading of the name, whose file does not show whether a "
                                         "space belongs there")
        signals.append(signal)
    if not signals:
        signals.append({"type": "name_not_present_in_catalog_fields",
                        "interpretation": "No literal supplied-name mention; search query relevance may be indirect"})
    if cited_source_groups is not None and (not isinstance(cited_source_groups, list)
                                            or any(not isinstance(x, str) for x in cited_source_groups)):
        raise ValueError("Source groups must be a list of strings")
    return {
        "person_id": person_id,
        "provider_id": record.get("provider_id"),
        "record_id": record_id,
        "source_id": source_id,
        "signals": signals,
        "catalog_date": record.get("date_as_cataloged"),
        "catalog_place": record.get("location_as_cataloged"),
        "existing_independent_source_groups": sorted(set(cited_source_groups or [])),
        "new_independent_source_count": 0,
        "identity_verified": False,
        "claim_created": False,
        "merge_performed": False,
        "review_required": True,
        "notice": ("Archive catalog descriptions are research leads, not proof of the same person, "
                   "life events, kinship, or independent primary evidence. Review the original "
                   "record, its date, place, provenance and duplicate editions manually."),
    }