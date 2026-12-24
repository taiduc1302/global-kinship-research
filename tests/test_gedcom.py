"""Synthetic-only GEDCOM interchange tests."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from kinship.audit import audit_case
from kinship.gedcom import import_gedcom
from kinship.graph import relationship_graph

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
