"""Synthetic-only GEDCOM interchange tests."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from kinship.audit import audit_case
from kinship.gedcom import import_gedcom
from kinship.graph import relationship_graph
from kinship.matching import compare_catalog_lead
from kinship.research import search_case

DOC = """0 HEAD
1 SOUR FAKE
1 GEDC
2 VERS 5.5.1
2 FORM LINEAGE-LINKED
1 CHAR UTF-8
0 @I1@ INDI
1 NAME Nguyễn Văn /An/
1 SEX M
1 BIRT
2 DATE 4 FEB 1901
2 PLAC Hà Nội
2 SOUR @S1@
3 PAGE Page 12
1 DEAT Y
0 @I2@ INDI
1 NAME 김 /하늘/
1 SEX F
1 BIRT
2 DATE 1905
0 @I3@ INDI
1 NAME Aleksandr /Petrov/
0 @F1@ FAM
1 HUSB @I1@
1 WIFE @I2@
1 CHIL @I3@
1 SOUR @S1@
0 @S1@ SOUR
1 TITL Fictional register, volume 1
0 TRLR
"""


def imported(text=DOC):
    return import_gedcom(text, case_id="synthetic-gedcom", question="Which source records indicate kinship?", region="vietnam")


class GedcomTests(unittest.TestCase):
    def test_valid_tree_and_nonproof_relationships(self):
        case = imported()
        self.assertTrue(audit_case(case).ok)
        self.assertEqual(len(case["people"]), 3)
        self.assertEqual(len([c for c in case["claims"] if c["type"] == "parent_of"]), 2)
        self.assertEqual(len([c for c in case["claims"] if c["type"] == "spouse_of"]), 1)
        self.assertTrue(all(c["status"] == "hypothesis" for c in case["claims"] if c["type"] in ("parent_of", "spouse_of")))
        self.assertEqual(case["visibility"], "private")
        self.assertEqual(case["people"][0]["names"][0]["original"], "Nguyễn Văn An")
        self.assertEqual(case["people"][1]["names"][0]["original"], "김 하늘")
        self.assertEqual(case["people"][2]["living"], None)
        self.assertEqual(case["people"][0]["living"], False)

    def test_source_page_shares_origin_and_does_not_double_count(self):
        case = imported()
        self.assertEqual(len(case["artifacts"]), 2)
        self.assertEqual(len({a["independence_group"] for a in case["artifacts"]}), 1)
        self.assertEqual([c for c in case["claims"] if c["type"] == "birth_date"][0]["status"], "single-source")
        graph = relationship_graph(case)
        self.assertEqual(len(graph["edges"]), 3)
        self.assertFalse(graph["external_search_executed"])
        self.assertTrue(all(len(x["independent_source_groups"]) == 1 for x in graph["edges"]))

    def test_unsupported_version_is_rejected_not_silently_converted(self):
        with self.assertRaisesRegex(ValueError, "Only GEDCOM 5.5.1"):
            imported(DOC.replace("VERS 5.5.1", "VERS 7.0"))

    def test_charset_and_text_limits(self):
        with self.assertRaisesRegex(ValueError, "character set"):
            imported(DOC.replace("CHAR UTF-8", "CHAR ANSEL"))
        with self.assertRaisesRegex(ValueError, "too large"):
            imported(DOC + " " * 512_000)
        with self.assertRaisesRegex(ValueError, "NUL"):
            imported(DOC.replace("FAKE", "FA\x00KE"))

    def test_pointer_references_and_duplicates(self):
        with self.assertRaisesRegex(ValueError, "missing child"):
            imported(DOC.replace("1 CHIL @I3@", "1 CHIL @I404@"))
        with self.assertRaisesRegex(ValueError, "Missing GEDCOM source"):
            imported(DOC.replace("2 SOUR @S1@", "2 SOUR @S404@"))
        with self.assertRaisesRegex(ValueError, "Duplicate GEDCOM pointer"):
            imported(DOC.replace("0 @S1@ SOUR", "0 @I3@ SOUR"))

    def test_cycle_cannot_be_ingested(self):
        cyclic = DOC.replace("0 @S1@ SOUR", "0 @F2@ FAM\n1 HUSB @I3@\n1 CHIL @I1@\n0 @S1@ SOUR")
        with self.assertRaisesRegex(ValueError, "cyclic links"):
            imported(cyclic)

    def test_malformed_levels_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "level transition"):
            imported(DOC.replace("1 NAME Nguyen", "1 NAME Nguyen").replace("2 DATE 1905", "4 DATE 1905"))

    def test_missing_name_is_explicit_not_invented(self):
        case = imported(DOC.replace("1 NAME Aleksandr /Petrov/", "1 SEX U"))
        self.assertIn("Unnamed individual", case["people"][2]["names"][0]["original"])
        self.assertEqual(case["import_metadata"]["warnings"], ["1 person has no name in the file: @I3@"])

    def test_no_unsupported_media_or_residence_data(self):
        case = imported(DOC.replace("1 SEX M", "1 SEX M\n1 RESI\n2 ADDR Secret Address\n1 OBJE @O1@"))
        self.assertNotIn("Secret Address", repr(case))
        self.assertEqual(case["import_metadata"]["warnings"],
                         ["Left out of the records of people (INDI), each with the lines under it: 1 RESI, 1 OBJE"])

    def test_unnamed_unsupported_top_level_fails_closed(self):
        with self.assertRaisesRegex(ValueError, "Unsupported top-level"):
            imported(DOC.replace("0 TRLR", "0 MALICIOUS payload\n0 TRLR"))

    def test_record_of_the_program_itself_is_left_out_and_named(self):
        # GEDCOM 5.5.1 reserves tags with an underscore for such records; RootsMagic and Legacy write them.
        case = imported(DOC.replace("0 TRLR", "0 _OWN payload\n1 NOTE private payload\n0 TRLR"))
        self.assertNotIn("payload", repr(case))
        self.assertIn("Left out whole records: 1 _OWN;", case["import_metadata"]["warnings"][0])

    def test_citation_without_a_source_supports_nothing(self):
        for text in (DOC.replace("2 SOUR @S1@\n3 PAGE Page 12", "2 SOUR\n3 _APID 1,0::0"),
                     DOC.replace("2 SOUR @S1@", "2 SOUR\n2 SOUR @S1@")):
            case = imported(text)
            births = [c for c in case["claims"] if c["type"].startswith("birth_") and c["subject_id"] == "GD-P1"]
            self.assertEqual([c["status"] for c in births], ["hypothesis", "hypothesis"])
            self.assertIn("Left out 1 source citation without a source", case["import_metadata"]["warnings"][0])

    def test_everything_that_was_left_out_is_counted(self):
        self.assertEqual(imported()["import_metadata"]["warnings"], [])
        case = imported(DOC
            .replace("1 SEX M", "2 GIVN Nguyễn Văn\n2 NICK Tư\n1 SEX M\n1 OCCU farmer\n2 SOUR @S2@\n1 OCCU smith\n"
                                "1 _OWN x\n1 NOTE a\n2 CONT b\n1 FAMS @F1@\n1 FAMS @F9@")
            .replace("3 PAGE Page 12", "3 PAGE Page 12\n4 CONC 3\n3 QUAY 2\n2 AGE 0")
            .replace("1 SEX F\n1 BIRT", "1 SEX X\n1 BIRT at home")
            .replace("1 CHIL @I3@", "1 CHIL @I3@\n2 _FREL Natural\n1 MARR\n2 DATE 1900\n2 SOUR @S2@")
            .replace("0 TRLR", "1 AUTH Somebody\n0 @S2@ SOUR\n1 TITL Marriage book\n0 @F2@ FAM\n1 HUSB @I3@\n0 TRLR"))
        self.assertEqual(case["artifacts"][0]["citation"], "Fictional register, volume 1; PAGE Page 123")
        self.assertEqual(case["import_metadata"]["warnings"], [
            "Left out whole records: 1 SOUR",
            "Left out of the records of people (INDI), each with the lines under it: 2 OCCU, 1 NAME.NICK, 1 _OWN, "
            "1 NOTE, 1 FAMS, 1 BIRT.SOUR.QUAY, 1 BIRT.AGE, 1 SEX, 1 text on a BIRT line",
            "Left out of the records of families (FAM), each with the lines under it: 1 CHIL._FREL, 1 MARR, 1 HUSB",
            "Left out of the records of sources (SOUR), each with the lines under it: 1 AUTH"])

    def test_empty_citation_is_counted_wherever_it_stands(self):
        empty = "Left out 1 source citation without a source"
        for line in ("2 SOUR", "1 SOUR"):
            with self.subTest(line=line):
                notes = imported(DOC.replace("1 NAME Aleksandr /Petrov/", "1 NAME Aleksandr /Petrov/\n" + line)
                                 )["import_metadata"]["warnings"]
                self.assertEqual([note[:len(empty)] for note in notes], [empty])
        # Under a line that is left out itself, that line stands for it.
        for event in ("OCCU", "MARR"):
            with self.subTest(event=event):
                notes = imported(DOC.replace("1 NAME Aleksandr /Petrov/", "1 NAME Aleksandr /Petrov/\n"
                                             f"1 {event}\n2 SOUR"))["import_metadata"]["warnings"]
                self.assertEqual(len(notes), 1)
                self.assertTrue(notes[0].endswith(f"each with the lines under it: 1 {event}"), notes)

    def test_notes_about_a_large_file_are_complete(self):
        people = "".join(f"0 @X{n}@ INDI\n1 RESI\n" for n in range(150))
        notes = imported(DOC.replace("0 @F1@ FAM", people + "0 @F1@ FAM"))["import_metadata"]["warnings"]
        self.assertEqual(len(notes), 2)
        self.assertTrue(notes[0].endswith(": 150 RESI"), notes[0])
        self.assertTrue(notes[1].startswith("150 people have no name in the file: @X0@, @X1@"), notes[1])
        self.assertTrue(notes[1].endswith("@X19@ and 130 more"), notes[1])

    def test_surname_that_only_its_own_line_shows_is_not_dropped_in_silence(self):
        # Without slashes the NAME line does not say which word is the surname; with SURN against the slashes the
        # two lines disagree. Both were taken for a repetition of the name.
        for name, given, surname, note in (("Nguyễn Văn An", "Văn An", "Nguyễn", "1 NAME.SURN"),
                                           ("James /Thomas/", "Thomas", "James", "1 NAME.GIVN, 1 NAME.SURN"),
                                           ("Aleksandr /Petrov/", "Aleksandr", "Petrov", None)):
            with self.subTest(name=name, surname=surname):
                case = imported(DOC.replace("1 NAME Aleksandr /Petrov/", f"1 NAME {name}\n2 GIVN {given}\n2 SURN {surname}"))
                self.assertEqual(case["people"][2]["names"][0]["gedcom_raw"], name)
                self.assertEqual(case["import_metadata"]["warnings"],
                                 [f"Left out of the records of people (INDI), each with the lines under it: {note}"] if note else [])

    def test_name_written_without_a_space_at_the_slash_keeps_its_words_apart(self):
        for raw, shown in (("Aleksandr/Petrov/", "Aleksandr Petrov"), ("/Petrov/Aleksandr", "Petrov Aleksandr"),
                           ("Aleksandr /Petrov/, Jr.", "Aleksandr Petrov, Jr."), ("/王/小明", "王小明"), ("/김/하늘", "김하늘")):
            with self.subTest(raw=raw):
                name = imported(DOC.replace("Aleksandr /Petrov/", raw))["people"][2]["names"][0]
                self.assertEqual((name["original"], name["gedcom_raw"]), (shown, raw))

    def test_no_space_is_put_into_a_name_that_is_joined_by_a_sign(self):
        # The space for Name/Surname/ was also put after an apostrophe, a hyphen, an opening bracket or a quote.
        for raw, shown in (("Marie d'/Orme/", "Marie d'Orme"), ("Marie d\u2019/Orme/", "Marie d\u2019Orme"),
                           ("Marie d\u02bc/Orme/", "Marie d\u02bcOrme"), ("Shane O'/Reddy/", "Shane O'Reddy"),
                           ("Shane O\u02bb/Reddy/", "Shane O\u02bbReddy"),
                           ("Rosa Vane-/Field/", "Rosa Vane-Field"), ("Rosa Vane\u2010/Field/", "Rosa Vane\u2010Field"),
                           ("Eva /Holt/-Lund", "Eva Holt-Lund"), ("Eva (/Holt/)", "Eva (Holt)"),
                           ("Eva [/Holt/]", "Eva [Holt]"), ('Eva "/Holt/"', 'Eva "Holt"'),
                           ("Eva \u201c/Holt/\u201d", "Eva \u201cHolt\u201d"), ("Eva '/Holt/'", "Eva 'Holt'"),
                           ("Eva /Holt/?", "Eva Holt?"), ('Eva /Holt/"', 'Eva Holt"')):
            with self.subTest(raw=raw):
                name = imported(DOC.replace("Aleksandr /Petrov/", raw))["people"][2]["names"][0]
                self.assertEqual((name["original"], name["gedcom_raw"]), (shown, raw))

    def test_space_is_put_in_only_between_two_letters_or_digits(self):
        for raw, shown in (("Eva/Holt/", "Eva Holt"), ("Eva/Holt/Jr.", "Eva Holt Jr."), ("Eva/Holt/3", "Eva Holt 3"),
                           ("김/Holt/", "김 Holt"), ("Rene\u0301/Holt/", "Rene\u0301 Holt"), ("Ian Mac/Tarn/", "Ian Mac Tarn"),
                           ("דוד\u200f/לוי/", "דוד\u200f לוי"), ("Marie /d'Orme/", "Marie d'Orme"), ("/Holt/, Eva", "Holt, Eva"),
                           # Joined as the file has it; the other reading is kept beside it.
                           ("J./Holt/", "J.Holt"), ("Eva (Evi)/Holt/", "Eva (Evi)Holt"), ("Eva 'Evi'/Holt/", "Eva 'Evi'Holt"),
                           ("Eva /Holt/(Lund)", "Eva Holt(Lund)"), ("Igor\u02b9/Holt/", "Igor\u02b9Holt")):
            with self.subTest(raw=raw):
                name = imported(DOC.replace("Aleksandr /Petrov/", raw))["people"][2]["names"][0]
                self.assertEqual((name["original"], name["gedcom_raw"]), (shown, raw))

    def test_no_reading_of_a_name_at_a_slash_loses_its_match(self):
        """Every name that two independent checks found changed, with the name as a catalog would write it."""
        for raw, right in (
                ("Jean d'/Arc/", "Jean d'Arc"), ("Marie d'/Orme/", "Marie d'Orme"), ("Marie d\u2019/Orme/", "Marie d\u2019Orme"),
                ("Shane O'/Reddy/", "Shane O'Reddy"), ("Anna Smith-/Jones/", "Anna Smith-Jones"),
                ("Rosa Vane-/Field/", "Rosa Vane-Field"), ("Eva /Holt/-Lund", "Eva Holt-Lund"), ("Eva (/Holt/)", "Eva (Holt)"),
                ('Eva "/Holt/"', 'Eva "Holt"'), ("Mc/Donald/", "McDonald"), ("Ian Mac/Tarn/", "Ian MacTarn"),
                ("Eva/Holt/", "Eva Holt"), ("Eva/Holt/Jr.", "Eva Holt Jr."),
                ("Nora \u201e/Birk/\u201c", "Nora \u201eBirk\u201c"), ("Nora \u201a/Birk/\u2018", "Nora \u201aBirk\u2018"),
                ("Nora \u00bb/Birk/\u00ab", "Nora \u00bbBirk\u00ab"), ("Nora \u201d/Birk/\u201d", "Nora \u201dBirk\u201d"),
                ("Nora \u00ab/Birk/\u00bb", "Nora \u00abBirk\u00bb"), ("Nora \u201c/Birk/\u201d", "Nora \u201cBirk\u201d"),
                ("Kees/'t Hart/", "Kees 't Hart"), ("Kees/\u2019t Hart/", "Kees \u2019t Hart"), ("Kees/'t Hart/Jr.", "Kees 't Hart Jr."),
                ("Salim/'Umar/", "Salim 'Umar"), ("Salim/\u02bcUmar/", "Salim \u02bcUmar"),
                ("Rob 'Red Rob'/Dunne/", "Rob 'Red Rob' Dunne"), ("Rob 'R.D.'/Dunne/", "Rob 'R.D.' Dunne"),
                ("Rob /Dunne/'Red Rob'", "Rob Dunne 'Red Rob'"), ("Nora \u201eNori\u201c/Birk/", "Nora \u201eNori\u201c Birk"),
                ("Nora \u00bbNori\u00ab/Birk/", "Nora \u00bbNori\u00ab Birk"), ("Nora/?/", "Nora ?"), ("Nora/___/", "Nora ___"),
                ("Nora/--/", "Nora --"), ("\u05e8\u05f3/לוי/", "\u05e8\u05f3 לוי"), ("דוד\u200f/לוי/", "דוד\u200f לוי"),
                ("דוד\u200f/לוי/", "דוד לוי"), ("डॉ\u0970/शर्मा/", "डॉ\u0970 शर्मा"), ("J./Holt/", "J. Holt"),
                ("Eva (Evi)/Holt/", "Eva (Evi) Holt"), ('Eva "Evi"/Holt/', 'Eva "Evi" Holt'), ("Eva /Holt/(Lund)", "Eva Holt (Lund)"),
                ("Igor\u02b9/Holt/", "Igor\u02b9 Holt"), ("/王/小明", "王小明"), ("/김/하늘", "김 하늘")):
            with self.subTest(raw=raw, right=right):
                case = imported(DOC.replace("Aleksandr /Petrov/", raw))
                person = case["people"][2]
                lead = {"record_id": "https://www.loc.gov/item/fictional-1/", "source_id": "LOC-0",
                        "kind": "archival_catalog_lead", "title_as_cataloged": f"Letters of {right}, 1829"}
                self.assertIn("literal_name_mention", [s["type"] for s in compare_catalog_lead(person, lead)["signals"]])
                self.assertIn("GD-P3", [r["id"] for r in search_case(case, right, kind="people")["results"]])
                self.assertTrue(audit_case(case).ok)

    def test_name_with_more_than_one_reading_is_named_in_a_note(self):
        note = (" a name without a space at a slash, so the file leaves open whether a word ends there; it is shown in one "
                "way, and search and catalog comparison use the other way too: ")
        case = imported(DOC.replace("Aleksandr /Petrov/", "Ian Mac/Tarn/"))
        self.assertEqual(case["people"][2]["names"][0]["other_readings"], ["Ian MacTarn"])
        self.assertEqual(case["import_metadata"]["warnings"], ["1 person has" + note + "@I3@"])
        case = imported(DOC.replace("Aleksandr /Petrov/", "Kees/'t Hart/\n1 NAME Kees/Hart/").replace("Nguyễn Văn /An/", "J./An/"))
        self.assertEqual(case["import_metadata"]["warnings"], ["2 people have" + note + "@I1@, @I3@"])
        for raw in ("Aleksandr /Petrov/", "/Petrov/ Aleksandr", "/Petrov/, Aleksandr", "Aleksandr (/Petrov/)", "/王/小明", "Aleksandr", "//"):
            with self.subTest(raw=raw):
                notes = imported(DOC.replace("Aleksandr /Petrov/", raw))["import_metadata"]["warnings"]
                self.assertNotIn(note, repr(notes))

    def test_broken_name_with_very_many_slashes_stays_small(self):
        name = imported(DOC.replace("Aleksandr /Petrov/", "a/" * 5000))["people"][2]["names"][0]
        self.assertEqual(name["original"], " ".join("a" * 5000))
        self.assertEqual(name["other_readings"], ["a" * 5000])

    def test_joined_name_is_found_in_a_catalog_title(self):
        lead = {"record_id": "https://www.loc.gov/item/fictional-1/", "source_id": "LOC-0", "kind": "archival_catalog_lead",
                "title_as_cataloged": "Letters of Marie d'Orme, 1829"}
        person = imported(DOC.replace("Aleksandr /Petrov/", "Marie d'/Orme/"))["people"][2]
        self.assertEqual([s["type"] for s in compare_catalog_lead(person, lead)["signals"]], ["literal_name_mention"])

    def test_text_under_a_citation_that_points_to_a_source_is_counted(self):
        # The citation is made from the source record; these lines are not in it.
        for page in ("", "3 PAGE Page 12\n"):
            with self.subTest(page=page):
                case = imported(DOC.replace("3 PAGE Page 12\n", page + "3 CONT margin says born 1809\n3 CONC , see p. 4\n"))
                self.assertNotIn("margin", repr(case))
                self.assertEqual(case["import_metadata"]["warnings"],
                                 ["Left out of the records of people (INDI), each with the lines under it: "
                                  "1 BIRT.SOUR.CONT, 1 BIRT.SOUR.CONC"])

    def test_source_that_begins_on_its_second_line_is_read(self):
        case = imported(DOC.replace("2 DATE 1905", "2 DATE 1905\n2 SOUR\n3 CONT Invented register of Nowhere"))
        birth = [c for c in case["claims"] if c["subject_id"] == "GD-P2" and c["type"] == "birth_date"][0]
        self.assertEqual(birth["status"], "single-source")
        self.assertEqual([a["citation"] for a in case["artifacts"] if a["id"] in birth["artifact_ids"]],
                         ["Invented register of Nowhere"])
        self.assertEqual(case["import_metadata"]["warnings"], [])

    def test_line_limit_is_the_same_with_and_without_a_last_line_end(self):
        lines = DOC.rstrip("\n").split("\n")
        for extra, allowed in ((0, True), (1, False)):
            full = lines[:-1] + ["0 _OWN x"] * (25_000 + extra - len(lines)) + lines[-1:]
            self.assertEqual(len(full), 25_000 + extra)
            for end in ("", "\n", "\r\n"):
                with self.subTest(lines=len(full), end=end):
                    if allowed:
                        self.assertEqual(len(imported("\n".join(full) + end)["people"]), 3)
                    else:
                        with self.assertRaisesRegex(ValueError, "Too many GEDCOM lines"):
                            imported("\n".join(full) + end)

    def test_death_is_stated_only_by_yes_a_date_or_a_place(self):
        # GEDCOM 5.5.1: a DEAT line alone does not say that the person died. An empty DATE made a person "not living".
        left_out = ["Left out of the records of people (INDI), each with the lines under it: 1 DEAT"]
        for lines, living, notes in (("1 DEAT", None, left_out), ("1 DEAT\n2 DATE", None, left_out),
                                     ("1 DEAT\n2 PLAC", None, left_out), ("1 DEAT Y", False, []),
                                     ("1 DEAT\n2 DATE\n1 DEAT\n2 DATE 1900", False, left_out)):
            with self.subTest(lines=lines):
                case = imported(DOC.replace("1 NAME Aleksandr /Petrov/", "1 NAME Aleksandr /Petrov/\n" + lines))
                self.assertIs(case["people"][2]["living"], living)
                self.assertEqual(case["import_metadata"]["warnings"], notes)

    def test_source_of_an_event_without_date_or_place_is_not_left_hanging(self):
        # It became an artifact that no claim cites, so nothing showed for whom it stood.
        for event in ("1 DEAT Y", "1 BIRT"):
            with self.subTest(event=event):
                case = imported(DOC.replace("1 NAME Aleksandr /Petrov/",
                                            f"1 NAME Aleksandr /Petrov/\n{event}\n2 SOUR @S1@\n3 PAGE 77"))
                self.assertEqual({a["id"] for a in case["artifacts"]}, {i for c in case["claims"] for i in c["artifact_ids"]})
                self.assertEqual(case["import_metadata"]["warnings"],
                                 ["Left out of the records of people (INDI), each with the lines under it: "
                                  f"1 {event.split()[1]}.SOUR"])

    def test_source_of_a_family_without_a_link_is_not_left_hanging(self):
        case = imported(DOC.replace("0 @S1@ SOUR", "0 @F2@ FAM\n1 HUSB @I3@\n1 SOUR @S1@\n2 PAGE 78\n0 @S1@ SOUR"))
        self.assertNotIn("78", repr(case["artifacts"]))
        self.assertEqual(case["import_metadata"]["warnings"],
                         ["Left out of the records of families (FAM), each with the lines under it: 1 HUSB, 1 SOUR"])

    def test_source_written_over_two_lines_is_one_whole_citation(self):
        # Only the first line was read, so two registers with the same beginning became one source.
        case = imported(DOC.replace("2 DATE 1905", "2 DATE 1905\n2 SOUR Invented regi\n3 CONC ster A\n1 BIRT\n2 DATE 1906\n"
                                                   "2 SOUR Invented regi\n3 CONC ster B\n3 CONT volume 2"))
        inline = [a for a in case["artifacts"] if a["independence_group"].startswith("GEDCOM-INLINE:")]
        self.assertEqual([a["citation"] for a in inline], ["Invented register A", "Invented register B\nvolume 2"])
        self.assertEqual(len({a["independence_group"] for a in inline}), 2)
        self.assertEqual(case["import_metadata"]["warnings"], [])

    def test_family_with_more_than_two_adults_says_that_no_couple_was_read(self):
        case = imported(DOC.replace("1 CHIL @I3@", "1 WIFE @I4@\n1 CHIL @I3@")
                        .replace("0 @F1@ FAM", "0 @I4@ INDI\n1 NAME Fourth /Invented/\n0 @F1@ FAM"))
        self.assertEqual([c["type"] for c in case["claims"] if "object_id" in c], ["parent_of"] * 3)
        self.assertEqual(case["import_metadata"]["warnings"],
                         ["1 family has more than two HUSB and WIFE lines; they are read as parents, but no couple is: @F1@"])

    def test_line_repeated_in_a_family_gives_one_link(self):
        case = imported(DOC.replace("1 CHIL @I3@", "1 CHIL @I3@\n1 CHIL @I3@\n1 HUSB @I1@"))
        links = [(c["type"], c["subject_id"], c["object_id"]) for c in case["claims"] if "object_id" in c]
        self.assertEqual(links, [("parent_of", "GD-P1", "GD-P3"), ("parent_of", "GD-P2", "GD-P3"), ("spouse_of", "GD-P1", "GD-P2")])
        self.assertEqual(case["import_metadata"]["warnings"],
                         ["Left out of the records of families (FAM), each with the lines under it: 1 CHIL, 1 HUSB"])

    def test_only_line_ends_end_a_line(self):
        # Python's splitlines also cuts at these characters: a place became a place and an invented date.
        for char in "\u2028\u2029\x85\x0b\x0c\x1c":
            with self.subTest(char=hex(ord(char))):
                case = imported(DOC.replace("2 PLAC Hà Nội", f"2 PLAC Hà Nội{char}2 DATE 1700"))
                births = [c["literal_value"] for c in case["claims"] if c["subject_id"] == "GD-P1" and "literal_value" in c]
                self.assertEqual(births, ["4 FEB 1901", f"Hà Nội{char}2 DATE 1700"])

    def test_doubled_at_sign_is_one_at_sign(self):
        case = imported(DOC.replace("2 PLAC Hà Nội", "2 PLAC Farm @@ Hill").replace("4 FEB 1901", "@#DJULIAN@ 4 FEB 1901"))
        self.assertEqual([c["literal_value"] for c in case["claims"][:2]], ["@#DJULIAN@ 4 FEB 1901", "Farm @ Hill"])

    def test_dates_with_about_and_other_calendars_stay_as_written(self):
        dates = ["ABT 1850", "BET 1 JAN 1850 AND 3 MAR 1851", "@#DJULIAN@ 11 FEB 1731/32", "@#DHEBREW@ 2 TVT 5758",
                 "@#DFRENCH R@ 12 VEND 4", "INT 1850 (about Candlemas)"]
        case = imported(DOC.replace("2 DATE 1905", "\n".join("2 DATE " + date for date in dates)))
        self.assertEqual([c["literal_value"] for c in case["claims"] if c["subject_id"] == "GD-P2" and "literal_value" in c], dates)
        self.assertEqual(case["import_metadata"]["warnings"], [])

    def test_person_with_two_families_keeps_both(self):
        case = imported(DOC.replace("0 @F1@ FAM", "0 @I4@ INDI\n1 NAME Fourth /Invented/\n0 @I5@ INDI\n1 NAME Fifth /Invented/\n"
                                                  "0 @F2@ FAM\n1 HUSB @I1@\n1 WIFE @I4@\n1 CHIL @I5@\n0 @F1@ FAM"))
        self.assertEqual([(c["type"], c["subject_id"], c["object_id"]) for c in case["claims"] if "object_id" in c],
                         [("parent_of", "GD-P1", "GD-P5"), ("parent_of", "GD-P4", "GD-P5"), ("spouse_of", "GD-P1", "GD-P4"),
                          ("parent_of", "GD-P1", "GD-P3"), ("parent_of", "GD-P2", "GD-P3"), ("spouse_of", "GD-P1", "GD-P2")])

    def test_file_over_the_limit_is_refused_with_the_limit(self):
        people = "".join(f"0 @X{n}@ INDI\n1 NAME X{n} /Invented/\n" for n in range(5000))
        with self.assertRaisesRegex(ValueError, "5,003 people and 1 family.*limit is 2,000 of each"):
            imported(DOC.replace("0 @F1@ FAM", people + "0 @F1@ FAM"))
        with self.assertRaisesRegex(ValueError, "Too many GEDCOM lines .*25,000"):
            imported(DOC.replace("0 @F1@ FAM", people.replace("/\n", "/\n1 SEX U\n1 BIRT\n2 DATE 1900\n") + "0 @F1@ FAM"))

    def test_all_claim_edges_preserve_distinct_person_ids(self):
        case = imported(DOC.replace("1 NAME 김 /하늘/", "1 NAME Nguyễn Văn /An/"))
        graph = relationship_graph(case)
        self.assertEqual(len(graph["nodes"]), 3)
        self.assertEqual(len(set(n["id"] for n in graph["nodes"])), 3)
        self.assertEqual(graph["nodes"][0]["label"], graph["nodes"][1]["label"])

    def test_public_case_still_rejects_unknown_living(self):
        case = imported()
        case["visibility"] = "public_historical"
        self.assertFalse(audit_case(case).ok)

    def test_no_auto_access_to_archives(self):
        case = imported()
        self.assertEqual(case["search_log"], [])
        self.assertEqual(case["import_metadata"]["source"], "user-supplied local file")


if __name__ == "__main__":
    unittest.main()
