# GEDCOM 5.5.1 import (v0.3, bounded beta)

**File input is local-only.** GEDCOM is a genealogy *exchange format*, not a historical source and not proof of identity. The import builds a new **private** case and marks all relationships as **hypothesis** even when the original family file includes `SOUR` citations. Source mentions are not a substitute for examining the original image or archive entry.

## Supported subset

- UTF-8 GEDCOM **5.5.1** (with `HEAD / GEDC / VERS 5.5.1` and `TRLR`), plus ASCII-declared files containing only ASCII.
- `INDI`: multiple `NAME` values with preserved slash-delimited raw spelling; `SEX` when explicitly present; `DEAT` Y/date/place determines deceased status; otherwise living status **unknown**, never guessed from year of birth. A `DEAT` line without a Y, and without a date or place that has a value, does not say that the person died; it is left out and counted. `gedcom_raw` keeps the name as the file has it.
- **Limit, names without a space at a slash:** such a name does not show whether a word ends there. `Name/Surname/` and `Kees/'t Hart/` mean two words, `Mac/Tarn/`, `d'/Orme/` and `Vane-/Field/` one. The import does not guess from the signs. It shows a space only between two letters or digits (not in Chinese, Japanese, Korean and other scripts written without spaces) and otherwise joins the parts as the file has them, so `Mac/Tarn/` is shown as "Mac Tarn" and `J./Holt/` as "J.Holt". The other reading is kept beside the shown one as `other_readings`; the search in the case and the catalog comparison use both, the person's page shows both, and a note under `import_metadata.warnings` names the people.
- `BIRT / DATE / PLAC`, `DEAT / DATE / PLAC`: exact literal values are preserved. Event-level `SOUR` and `PAGE` become source references; if no citation exists, the fact remains `hypothesis`.
- `FAM / HUSB / WIFE / CHIL`: explicit family claims only; their legal, adoptive or biological status remains **unresolved**. Relationships are never treated as verified just because the imported document shows them.
- `SOUR / TITL / ABBR` and inline citations; copies/pages from one `SOUR` record retain the **same independence group**. An inline citation is read over all its `CONC` and `CONT` lines. Such lines under a citation that points to a `SOUR` record are left out and counted.
- Limits: 512 KB, 25,000 lines, 2,000 people and 2,000 families. A larger file is refused as a whole. The page sends the imported case back to the local server, which takes 1.2 MB, so there the limit can be lower: in a test with invented people who had a date, a place and a family each, 1,000 people worked and 2,000 were refused. The command line has no such second limit.
- Untouched case JSON is the canonical project representation. GEDCOM content is not saved by the local server; you can choose to store imported case JSON yourself outside the public repository.

## Files from real programs

On 2026-12-24, on Windows 11, 23 public sample files were imported in memory. For each accepted file the number of people and of parent-child links was compared with a separate count of the lines of the file, and was the same. Names, dates and sources were not compared one by one. `tests/test_gedcom_programs.py` repeats the header, encoding and special records of eight programs with invented people and names the source of each format.

| Written by | GEDCOM, encoding | Result |
|---|---|---|
| Gramps 5.1 | 5.5.1, UTF-8 | Works |
| webtrees 1.7 | 5.5.1, UTF-8 | Works |
| MyHeritage online export (2019, 2020) | 5.5.1, UTF-8 with and without BOM | Works |
| Reunion 14 | 5.5.1, UTF-8, old Mac line ends | Works |
| Brother's Keeper 7.5, GeneWeb 7, Heredis 2022 | 5.5.1, UTF-8 | Works |
| RootsMagic 6 and 7 | 5.5.1, UTF-8 with BOM | Works; its own `_EVDEF` records are left out and counted |
| Legacy 8 and 9 | 5.5.1, UTF-8 with and without BOM | Works; its own `_PLAC_DEFN` and `_EVENT_DEFN` records are left out and counted |
| Family Tree Maker for Mac 22 | 5.5.1, UTF-8 | Works; the submission record (`SUBN`) is not used |
| Ancestry.com (2024, 2025) | 5.5.1, UTF-8 | Works; a `SOUR` line that names no source is left out and counted, and its claim stays a hypothesis |
| Family Tree Maker for Mac 22, Gramps 3.3 | 5.5 | Refused: only 5.5.1 is supported. Export as 5.5.1 if the program offers it |
| Legacy 8 | 5.5.1, declared as ANSI | Refused: export as UTF-8 |
| Any program | UTF-16, ANSI or ANSEL bytes (invented file) | Refused: export as UTF-8 |

"Works" means that the people, their names, births, deaths and family links are read. Everything else is left out: marriages with their dates and sources, occupations, notes, media, a program's own tags.

What was left out is counted by its tag under `import_metadata.warnings` in the case, for example `23 OCCU, 17 DSCR` for people or `268 MARR` for families. One count stands for the line and all lines under it, so a source cited only for a marriage is part of `MARR`. The text itself is not repeated there, and the header of the file is not listed. A family of one parent without children, or of children without a parent, gives no link; its `HUSB`, `WIFE` or `CHIL` lines and its sources are counted too. A family with more than two `HUSB` and `WIFE` lines gives parent links but no couple, and a note names it. `GIVN`, `SURN` and the other parts of a name are counted if they say more than the `NAME` line, for example which word is the surname when that line has no slashes. A source of a birth or death without a date or place is counted, because no claim could cite it. `FAMS` and `FAMC` lines are counted only if the family record does not say the same. The command line prints the notes, and the page says how many there are. Records of an unknown kind without the leading underscore are still refused.

## Not supported yet

- GEDCOM 7, GEDZIP, ANSEL and other legacy encodings. Export old genealogical files as UTF-8 GEDCOM 5.5.1 in your source application first.
- GEDCOM export (planned), full custom event tags, adoptions/pedigree interpretation, alternate calendars, Unicode transliteration, repositories, OBJE media, and multi-line source metadata beyond basic continuation.
- Automated source authentication, remote archive searches, identity matching, duplicate merging, or scans/OCR.

**IMPORTANT:** Residence, addresses, emails, media, and phone details are deliberately not mapped into the resulting case. Check the source GEDCOM before uploading to any outside service; Global Kinship's parser is local but this does not change how the *source app* handled its data.

## CLI

```bash
PYTHONPATH=src python -m kinship import-gedcom \
  path/to/family.ged --region vietnam --case-id my-private-case \
  --question "What is the evidence for this household?" \
  --out private/family-case.json

PYTHONPATH=src python -m kinship graph private/family-case.json
```

The importer fails closed on broken pointers, duplicate IDs, cycles, invalid charset/versions, and oversized input. Existing output files are never overwritten. Keep imported family files under `private/` or another folder excluded from public version control.

## Privacy / no automatic kinship proof

The app does not fetch archives or publish source files. A passing structural audit only means internal references are consistent. It **does not** mean a family's assertions are historically true. Verify each birth, marriage, parent-child relation, migration event and name against original records; document conflicting evidence rather than silently changing relationships.

GEDCOM specification links: [FamilySearch GEDCOM specifications](https://gedcom.io/specs/) and [GEDCOM 5.5.1](https://gedcom.io/specifications/gedcom551.pdf).
