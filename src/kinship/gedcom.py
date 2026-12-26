"""Conservative, local-only GEDCOM 5.5.1 to evidence-case import.

This is a deliberately bounded interchange subset. A GEDCOM tree is a *lead*,
not independent proof of ancestry. Sources are citations supplied by the file,
not documents opened or authenticated by this importer.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
import hashlib
from itertools import product
import re
import unicodedata

from kinship.audit import audit_case
from kinship.matching import NO_WORD_LIMITS

MAX_BYTES = 512_000
MAX_LINES = 25_000
MAX_RECORDS = 2_000  # of people, and of families
_LINE = re.compile(r"^(\d+) (?:(@[^@\s]+@) )?([A-Za-z0-9_]+)(?: (.*))?$")
_XREF = re.compile(r"^@[^@\s]+@$", re.ASCII)


@dataclass
class Record:
    level: int
    tag: str
    value: str = ""
    xref: str | None = None
    children: list["Record"] = field(default_factory=list)


def _children(record: Record, tag: str) -> list[Record]:
    return [item for item in record.children if item.tag == tag]


def _first(record: Record, tag: str) -> Record | None:
    return next((item for item in record.children if item.tag == tag), None)


def _text(record: Record | None) -> str:
    if not record:
        return ""
    content = record.value
    for item in record.children:
        if item.tag == "CONT":
            content += "\n" + item.value
        elif item.tag == "CONC":
            content += item.value
    return content.strip().replace("@@", "@")  # GEDCOM writes an at sign in a text twice


def _edge(chars: Iterable[str]) -> str:
    """The first character that stands for itself: not an invisible mark, and not an accent that belongs to a letter."""
    return next((char for char in chars if unicodedata.category(char) != "Cf" and unicodedata.category(char)[0] != "M"), "")


def _readings(raw: str) -> tuple[str, list[str], bool]:
    """The name without its slashes, its other readings, and whether the file leaves open which of them is right.

    A slash without a space does not show whether a word ends there: Name/Surname/, but also Mac/Tarn/, d'/Orme/ and
    Kees/'t Hart/. No rule about signs can tell. So a space is put in only between two letters or digits, everything else
    stays joined as the file has it, and the other reading is kept beside it for search and comparison.
    """
    parts = [part for part in raw.split("/") if _edge(part)]
    ways: list[tuple[str, ...]] = []  # what can stand at each slash; the first is shown
    unclear = False
    for before, after in zip(parts, parts[1:]):
        left, right = _edge(reversed(before)), _edge(after)
        if left.isspace() or right.isspace() or left in "([" or right in ",;)]":
            ways.append(("",))  # the space is there, or no name has one there
        elif not all(unicodedata.category(char) in {"Lu", "Ll", "Lt", "Lo", "Nd", "Nl", "No"} for char in (left, right)):
            ways.append(("", " "))
            unclear = True
        elif all(unicodedata.name(char, "").startswith(NO_WORD_LIMITS) for char in (left, right)):
            ways.append(("", " "))  # Chinese and Korean names are written without a space; this is not in doubt
        else:
            ways.append((" ", ""))
            unclear = True

    def read(chosen: Iterable[str]) -> str:
        return " ".join("".join(piece for pair in zip(("", *chosen), parts) for piece in pair).split())

    shown = read(way[0] for way in ways)
    if all(len(way) == 1 for way in ways):
        return shown, [], False
    # A name has two slashes. A broken one with many gets only the opposite reading, not every combination.
    chosen = product(*ways) if len(ways) <= 4 else [tuple(way[-1] for way in ways)]
    others = [text for reading in map(read, chosen) for text in (
        reading, " ".join("".join(char for char in reading if unicodedata.category(char) != "Cf").split()))]
    return shown, [text for text in dict.fromkeys(others) if text != shown], unclear


def _name_words(raw: str) -> tuple[list[str], list[str]]:
    """The words outside the slashes, and the words between them, which are the surname."""
    parts = raw.split("/")
    return " ".join(parts[:1] + parts[2:]).split(), " ".join(parts[1:2]).split()


def _records(text: str) -> list[Record]:
    if not isinstance(text, str):
        raise ValueError("GEDCOM input must be UTF-8 text")
    if len(text.encode("utf-8")) > MAX_BYTES:
        raise ValueError("GEDCOM input is too large (512 KB limit)")
    if "\x00" in text:
        raise ValueError("GEDCOM input contains a NUL byte")
    # Not splitlines(): it also cuts at characters such as U+2028, which can stand inside a text.
    lines = re.split(r"\r\n|\r|\n", text.lstrip("\ufeff"))
    if not lines[-1]:  # the empty rest after the last line end
        lines.pop()
    if len(lines) > MAX_LINES:
        raise ValueError(f"Too many GEDCOM lines (the limit is {MAX_LINES:,})")
    roots: list[Record] = []
    stack: list[Record] = []
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        if len(line) > 16_000:
            raise ValueError(f"GEDCOM line {number} exceeds the safety limit")
        matched = _LINE.fullmatch(line)
        if not matched:
            raise ValueError(f"Invalid GEDCOM structure at line {number}")
        level = int(matched.group(1))
        if level > 12:
            raise ValueError("GEDCOM nesting is too deep")
        tag = matched.group(3).upper()
        xref = matched.group(2)
        if xref and level != 0:
            raise ValueError(f"Unexpected record ID at line {number}")
        record = Record(level, tag, matched.group(4) or "", xref)
        while stack and stack[-1].level >= level:
            stack.pop()
        if level == 0:
            roots.append(record)
        elif not stack or stack[-1].level != level - 1:
            raise ValueError(f"Invalid level transition at line {number}")
        else:
            stack[-1].children.append(record)
        stack.append(record)
    if not roots or roots[0].tag != "HEAD" or roots[-1].tag != "TRLR":
        raise ValueError("GEDCOM must begin with HEAD and end with TRLR")
    if len([r for r in roots if r.tag == "HEAD"]) != 1 or len([r for r in roots if r.tag == "TRLR"]) != 1:
        raise ValueError("GEDCOM HEAD/TRLR records must be unique")
    head = roots[0]
    gedc = _first(head, "GEDC")
    version = _text(_first(gedc, "VERS")) if gedc else ""
    if version != "5.5.1":
        raise ValueError(f"Only GEDCOM 5.5.1 is supported; found {version or 'unidentified version'}")
    charset = _text(_first(head, "CHAR")).upper().replace("-", "")
    if charset and charset not in {"UTF8", "ASCII"}:
        raise ValueError(f"Unsupported GEDCOM character set {charset}; export as UTF-8 first")
    if charset == "ASCII" and not text.isascii():
        raise ValueError("GEDCOM declares ASCII but contains non-ASCII characters")
    return roots[1:-1]


def _left_out(records: list[Record], used: set[int]) -> list[str]:
    """Notes on every line of the file, except its header, that no part of the case was made from.

    Only the topmost such line is counted; it stands for the lines under it. An empty SOUR names no source and is
    counted by itself, wherever it stands.
    """
    whole: Counter[str] = Counter()
    lines: dict[str, Counter[str]] = {}
    empty_citations = 0

    def look(node: Record, path: str, found: Counter[str]) -> None:
        nonlocal empty_citations
        for child in node.children:
            if id(child) in used:
                if child.tag in {"BIRT", "DEAT"} and child.value.strip().upper() not in {"", "Y"}:
                    found[f"text on a {child.tag} line"] += 1
                look(child, path + child.tag + ".", found)
            elif child.tag == "SOUR" and not _text(child):
                empty_citations += 1
            else:
                found[path + child.tag] += 1

    for record in records:
        if id(record) in used:
            look(record, "", lines.setdefault(record.tag, Counter()))
        else:
            whole[record.tag] += 1

    def listed(counts: Counter[str]) -> str:
        return ", ".join(f"{count} {tag}" for tag, count in counts.most_common())

    notes = []
    if empty_citations:
        notes.append(f"Left out {empty_citations} source citation{'s' if empty_citations > 1 else ''} without a "
                     "source; a claim with such a citation stays a hypothesis")
    if whole:
        notes.append(f"Left out whole records: {listed(whole)}"
                     + ("; a tag that begins with _ is data of the program that wrote the file"
                        if any(tag.startswith("_") for tag in whole) else ""))
    for tag, kind in (("INDI", "people"), ("FAM", "families"), ("SOUR", "sources")):
        if lines.get(tag):
            notes.append(f"Left out of the records of {kind} ({tag}), each with the lines under it: "
                         f"{listed(lines[tag])}")
    return notes


def import_gedcom(text: str, *, case_id: str, question: str, region: str = "vietnam") -> dict:
    """Import source references and family structures without claiming proof.

    Returns a case with visibility=private, even for historical source GEDCOMs.
    Unsupported facts and media are intentionally not imported; import_metadata.warnings counts them all.
    """
    if not isinstance(case_id, str) or not case_id.strip() or len(case_id) > 100:
        raise ValueError("A nonempty case_id (max 100 characters) is required")
    if not isinstance(question, str) or not question.strip() or len(question) > 2000:
        raise ValueError("A nonempty research question (max 2000 characters) is required")
    from kinship.profiles import get_profile
    get_profile(region)
    records = _records(text)
    record_by_xref: dict[str, Record] = {}
    for item in records:
        if item.tag.startswith("_"):  # a program's own data, which 5.5.1 allows; other programs may skip it
            continue
        if item.tag not in {"INDI", "FAM", "SOUR", "SUBM", "SUBN", "NOTE", "OBJE", "REPO"}:
            raise ValueError(f"Unsupported top-level record type {item.tag}")
        if item.tag in {"INDI", "FAM", "SOUR"}:
            if not item.xref or not _XREF.fullmatch(item.xref):
                raise ValueError(f"{item.tag} record needs a unique pointer")
            if item.xref in record_by_xref:
                raise ValueError(f"Duplicate GEDCOM pointer {item.xref}")
            record_by_xref[item.xref] = item
    people_records = [r for r in records if r.tag == "INDI"]
    families = [r for r in records if r.tag == "FAM"]
    if max(len(people_records), len(families)) > MAX_RECORDS:
        raise ValueError(f"Too many records for the local import: {len(people_records):,} people and {len(families):,} "
                         f"famil{'y' if len(families) == 1 else 'ies'}; the limit is {MAX_RECORDS:,} of each")
    person_ids = {r.xref: "GD-P" + str(index) for index, r in enumerate(people_records, 1)}
    artifacts: list[dict] = []
    citations: dict[tuple[str, str], str] = {}
    nameless: list[str] = []
    crowded: list[str] = []  # families with more than two adults
    unclear_names: list[str] = []  # people with a name that can be read in more than one way
    used: set[int] = set()  # id() of each record and line that the case is made from; the rest goes into the notes

    def use(*nodes: Record) -> None:
        used.update(id(node) for node in nodes)

    def use_text(node: Record) -> None:
        use(node, *_children(node, "CONT"), *_children(node, "CONC"))

    def cite(node: Record) -> tuple[str, bool]:
        pointer = node.value.strip()
        page_line = _first(node, "PAGE")
        page = _text(page_line)
        use(node)
        if page_line:
            use_text(page_line)
        if _XREF.fullmatch(pointer):
            source = record_by_xref.get(pointer)
            if source is None or source.tag != "SOUR":
                raise ValueError(f"Missing GEDCOM source record {pointer}")
            title_line = next((line for line in (_first(source, "TITL"), _first(source, "ABBR")) if _text(line)), None)
            title = _text(title_line)
            use(source)
            if title_line:
                use_text(title_line)
            label = title or f"Unidentified GEDCOM source {pointer} (needs citation review)"
            group = "GEDCOM-SOURCE:" + pointer
            traceable = bool(title)
        else:
            use_text(node)  # only here: a citation that points to a record is made from that record
            label = pointer = _text(node)
            group = "GEDCOM-INLINE:" + hashlib.sha256(pointer.encode("utf-8")).hexdigest()[:20]
            traceable = True
        key = (group, page)
        if key not in citations:
            aid = "GD-A" + str(len(artifacts) + 1)
            citations[key] = aid
            artifacts.append({"id": aid, "citation": label + ("; PAGE " + page if page else ""),
                              "independence_group": group, "access": "unknown", "gedcom_source_pointer": pointer,
                              "notes": "GEDCOM citation only; underlying document was not inspected"})
        return citations[key], traceable

    def sources(node: Record) -> tuple[list[str], bool]:
        nodes = _children(node, "SOUR")
        refs = [cite(n) for n in nodes if _text(n)]
        return (list(dict.fromkeys(a for a, _ in refs)),
                bool(refs) and len(refs) == len(nodes) and all(known for _, known in refs))

    people: list[dict] = []
    claims: list[dict] = []

    for record in people_records:
        use(record)
        names = []
        for item in _children(record, "NAME"):
            use_text(item)
            raw = _text(item)
            display, other_readings, unclear = _readings(raw)
            given, surname = _name_words(raw)
            if display:
                names.append({"original": display, "gedcom_raw": raw})
                if other_readings:
                    names[-1]["other_readings"] = other_readings
                if unclear and str(record.xref) not in unclear_names[-1:]:
                    unclear_names.append(str(record.xref))
            for part in item.children:  # these repeat the name; one that says more or something else is left out
                words = {"SURN": surname, "SPFX": surname, "GIVN": given, "NPFX": given, "NSFX": given}.get(part.tag)
                if words is not None and set(_text(part).split()) <= set(words):
                    use_text(part)
        if not names:
            names = [{"original": "Unnamed individual (" + str(record.xref) + ")"}]
            nameless.append(str(record.xref))
        # 5.5.1: an event is stated by a date or a place with a value, or by a Y; a DEAT line alone says nothing.
        deaths = [event for event in _children(record, "DEAT") if event.value.strip().upper() == "Y"
                  or any(_text(line) for line in _children(event, "DATE") + _children(event, "PLAC"))]
        sex_line = _first(record, "SEX")
        sex = _text(sex_line).upper()
        person = {"id": person_ids[record.xref], "names": names,
                  "living": False if deaths else None, "gedcom_xref": record.xref}
        if sex in {"M", "F", "U"}:
            person["sex"] = sex
            use_text(sex_line)
        people.append(person)
        for tag, values in (("BIRT", (("DATE", "birth_date"), ("PLAC", "birth_place"))),
                            ("DEAT", (("DATE", "death_date"), ("PLAC", "other")))):
            for event in deaths if tag == "DEAT" else _children(record, tag):
                use(event)
                stated = any(_text(line) for fact_tag, _ in values for line in _children(event, fact_tag))
                cited, traceable = sources(event) if stated else ([], False)  # no claim, nothing a source could stand for
                for fact_tag, fact_type in values:
                    for fact in _children(event, fact_tag):
                        literal = _text(fact)
                        use_text(fact)
                        if not literal:
                            continue
                        claims.append({"id": "GD-C" + str(len(claims) + 1),
                                       "subject_id": person_ids[record.xref], "type": fact_type,
                                       "literal_value": ("Death place: " + literal if tag == "DEAT" and fact_tag == "PLAC" else literal),
                                       "status": "single-source" if cited and traceable else "hypothesis",
                                       "artifact_ids": cited, "notes": "Imported GEDCOM fact; verify against originals"})
    memberships: set[tuple[str, str, str]] = set()
    for fam in families:
        use(fam)
        parents = []
        for role in ("HUSB", "WIFE"):
            for item in _children(fam, role):
                if item.value not in person_ids:
                    raise ValueError(f"Family {fam.xref} refers to missing parent {item.value}")
                if (person_ids[item.value], role) in parents:
                    continue  # the same line again; it is counted as left out
                use(item)
                parents.append((person_ids[item.value], role))
                memberships.add((item.value, "FAMS", str(fam.xref)))
        children = []
        for item in _children(fam, "CHIL"):
            if item.value not in person_ids:
                raise ValueError(f"Family {fam.xref} refers to missing child {item.value}")
            if person_ids[item.value] in children:
                continue
            use(item)
            children.append(person_ids[item.value])
            memberships.add((item.value, "FAMC", str(fam.xref)))
        if not (parents and children) and len(parents) != 2:  # no link, so its lines and sources are left out
            used.difference_update(id(line) for line in fam.children)
            continue
        if len(parents) > 2:
            crowded.append(str(fam.xref))
        family_sources, _ = sources(fam)
        for parent_id, role in parents:
            for child_id in children:
                claims.append({"id": "GD-C" + str(len(claims) + 1), "subject_id": parent_id,
                               "object_id": child_id, "type": "parent_of", "status": "hypothesis",
                               "artifact_ids": family_sources, "notes": "Imported GEDCOM family link; genetic/legal parentage not established",
                               "gedcom_family": fam.xref, "gedcom_parent_role": role})
        if len(parents) == 2:
            claims.append({"id": "GD-C" + str(len(claims) + 1),
                           "subject_id": parents[0][0], "object_id": parents[1][0], "type": "spouse_of",
                           "status": "hypothesis", "artifact_ids": family_sources,
                           "notes": "GEDCOM family structure; marriage and dates not independently verified",
                           "gedcom_family": fam.xref})

    for record in people_records:  # FAMS and FAMC repeat what the family record says; one that does not is left out
        use(*(line for line in record.children if (record.xref, line.tag, line.value) in memberships))
    notes = _left_out(records, used)

    def first(pointers: list[str]) -> str:
        return ", ".join(pointers[:20]) + (f" and {len(pointers) - 20} more" if len(pointers) > 20 else "")

    if crowded:
        notes.append(f"{len(crowded)} {'family has' if len(crowded) == 1 else 'families have'} more than two HUSB and WIFE "
                     "lines; they are read as parents, but no couple is: " + first(crowded))
    if unclear_names:
        notes.append(f"{len(unclear_names)} {'person has' if len(unclear_names) == 1 else 'people have'} a name without a "
                     "space at a slash, so the file leaves open whether a word ends there; it is shown in one way, and "
                     "search and catalog comparison use the other way too: " + first(unclear_names))
    if nameless:
        notes.append(f"{len(nameless)} {'person has' if len(nameless) == 1 else 'people have'} no name in the file: "
                     + first(nameless))
    case = {"schema_version": "0.1", "case_id": case_id.strip(), "visibility": "private",
            "research_question": question.strip(), "regions": [region],
            "people": people, "artifacts": artifacts, "claims": claims, "search_log": [],
            "import_metadata": {"format": "GEDCOM 5.5.1", "source": "user-supplied local file",
                                "note": "Relationships are unverified hypotheses; citations are GEDCOM assertions, not archival authentication",
                                "warnings": notes}}
    audit = audit_case(case)
    if not audit.ok:
        raise ValueError("Imported GEDCOM has invalid or cyclic links: " + ", ".join(sorted({f.code for f in audit.findings if f.level == "error"})))
    return case
