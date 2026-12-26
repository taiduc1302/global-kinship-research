"""GEDCOM files as real genealogy programs write them. Every person, place and source here is invented.

Taken over from the programs: the header (without phone numbers and web addresses), its order, the program's own
records, the line ends and the byte order mark. "seen_in" names where each format was read on 2026-12-24: the source
code of the program, or a public file that it wrote. No family data was copied from those files.
"""
import contextlib
import io
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from kinship.cli import main
from kinship.gedcom import import_gedcom

# Three invented people, one family, one source. {birth} and {end} are filled per program.
TREE = """0 @I1@ INDI
1 NAME Teodor /Vymyslený/
2 GIVN Teodor
2 SURN Vymyslený
1 SEX M
1 BIRT
2 DATE 4 FEB 1871
2 PLAC Nowhere-on-Test
{birth}1 DEAT
2 DATE 1930
1 FAMS @F1@
0 @I2@ INDI
1 NAME 가상 /시험/
1 SEX F
1 FAMS @F1@
0 @I3@ INDI
1 NAME Ví Dụ /Thử/
1 FAMC @F1@
0 @F1@ FAM
1 HUSB @I1@
1 WIFE @I2@
1 CHIL @I3@
1 MARR
2 DATE 1895
{end}0 @S1@ SOUR
1 TITL Invented parish register
0 TRLR
"""
OWN = "; a tag that begins with _ is data of the program that wrote the file"
CITED = "2 SOUR @S1@\n3 PAGE 12\n"

PROGRAMS = {
    "Gramps 5.1": dict(
        seen_in="github.com/gramps-project/gramps gramps/plugins/export/exportgedcom.py, _header and _submitter",
        head="1 SOUR Gramps\n2 VERS 5.1.2\n2 NAME Gramps\n1 DATE 11 MAY 2020\n2 TIME 22:20:56\n1 SUBM @SUBM@\n"
             "1 FILE /home/test/invented.ged\n1 COPR Copyright (c) 2020 .\n1 GEDC\n2 VERS 5.5.1\n"
             "2 FORM LINEAGE-LINKED\n1 CHAR UTF-8\n1 LANG English\n0 @SUBM@ SUBM\n1 NAME Not Provided\n",
        notes=["Left out whole records: 1 SUBM"]),
    "webtrees 2.2": dict(
        seen_in="github.com/fisharebest/webtrees app/Services/GedcomExportService.php, createHeader and export",
        head="1 SOUR webtrees\n2 NAME webtrees\n2 VERS 2.2.6\n1 DEST DISKETTE\n1 DATE 01 NOV 2026\n2 TIME 13:29:57\n"
             "1 GEDC\n2 VERS 5.5.1\n2 FORM LINEAGE-LINKED\n1 CHAR UTF-8\n1 FILE invented.ged\n", newline="\r\n"),
    "MyHeritage": dict(
        seen_in="github.com/Netter2/LP CP/Tree5.ged; other public exports of the same version begin with a BOM",
        head="1 GEDC\n2 VERS 5.5.1\n2 FORM LINEAGE-LINKED\n1 CHAR UTF-8\n1 LANG English\n1 SOUR MYHERITAGE\n"
             "2 NAME MyHeritage Family Tree Builder\n2 VERS 5.5.1\n2 _RTLSAVE RTL\n2 CORP MyHeritage.com\n"
             "1 DEST MYHERITAGE\n1 DATE 25 SEP 2020\n1 FILE Exported by MyHeritage.com from Invented Family Tree\n"
             "1 _PROJECT_GUID 00000000-0000-0000-0000-000000000000\n1 _EXPORTED_FROM_SITE_ID 0\n",
        newline="\r\n", bom=True),
    "Reunion 14": dict(
        seen_in="github.com/rodoslovje/ged-merge src/__fixtures__/corpus/reunion-5.5.1-utf8.ged",
        head="1 SOUR Reunion\n2 VERS V14.0\n2 CORP Leister Productions\n1 DEST Reunion\n1 DATE 30 APR 2026\n"
             "1 SUBM @SUB1@\n1 FILE invented\n1 GEDC\n2 VERS 5.5.1\n2 FORM LINEAGE-LINKED\n1 CHAR UTF-8\n",
        end="0 @SUB1@ SUBM\n1 NAME Not Provided\n", newline="\r",
        notes=["Left out whole records: 1 SUBM"]),
    "RootsMagic 7": dict(
        seen_in="github.com/johnandrea/readgedcom samples/various-events.ged",
        head="1 SOUR RootsMagic\n2 NAME RootsMagic\n2 VERS 7.6.5.0\n1 FILE invented.ged\n1 GEDC\n2 VERS 5.5.1\n"
             "2 FORM LINEAGE-LINKED\n1 CHAR UTF-8\n1 SUBM @SUB1@\n0 @SUB1@ SUBM\n1 NAME Not Provided\n",
        end="0 _EVDEF invented event\n1 TYPE P\n1 TITL invented event\n1 ABBR invented\n1 SENT Invented Event\n"
            "1 PLAC Y\n1 DATE Y\n1 DESC Y\n0 _EVDEF second event\n1 TYPE P\n1 TITL second event\n",
        newline="\r\n", bom=True, notes=["Left out whole records: 2 _EVDEF, 1 SUBM" + OWN]),
    "Legacy 8": dict(
        seen_in="github.com/frizbog/gedcom4j sample/legacycustomtags.ged",
        head="1 SOUR Legacy\n2 VERS 8.0\n2 NAME Legacy (R)\n2 CORP Millennia Corp.\n3 ADDR PO Box 9410\n"
             "4 CONT Surprise, AZ 85374\n1 DEST Legacy\n1 DATE 29 Sep 2016\n1 SUBM @S0@\n1 FILE invented.ged\n1 GEDC\n"
             "2 VERS 5.5.1\n2 FORM LINEAGE-LINKED\n1 CHAR UTF-8\n0 @S0@ SUBM\n1 NAME Not Provided\n",
        end="0 _PLAC_DEFN\n1 PLAC Nowhere-on-Test\n2 ABBR Nowhere\n0 _EVENT_DEFN Invented Service\n1 TYPE I\n"
            "1 TITL Invented Service\n1 _SEN1 [HeShe] served [onDate].\n",
        newline="\r\n", notes=["Left out whole records: 1 SUBM, 1 _PLAC_DEFN, 1 _EVENT_DEFN" + OWN]),
    "Family Tree Maker for Mac 22": dict(
        seen_in="github.com/frizbog/gedcom4j sample/ftmcustomtags.ged",
        head="1 SOUR FTM\n2 VERS Family Tree Maker (22.2.5)\n2 NAME Family Tree Maker for Mac OS X\n"
             "2 CORP Ancestry.com\n3 ADDR 360 W 4800 N\n4 CONT Provo, UT 84604\n1 DEST GED55\n1 DATE 20 SEP 2016\n"
             "1 CHAR UTF-8\n1 SUBN @SUBMISSION@\n1 FILE invented.ged\n1 SUBM @SUBM@\n1 GEDC\n2 VERS 5.5.1\n"
             "2 FORM LINEAGE-LINKED\n0 @SUBMISSION@ SUBN\n0 @SUBM@ SUBM\n1 NAME UNSPECIFIED\n",
        notes=["Left out whole records: 1 SUBN, 1 SUBM"]),
    "Ancestry.com": dict(
        seen_in="header: github.com/cmosher01/Gedcom-XY-Editor docs/AncestryCreatedCustomEvent_ID.ged; SOUR without a "
                "source: an Ancestry export of 2024 in github.com/oh-kay-blanket/family-plot src/gedcoms",
        head="1 SUBM @SUBM1@\n1 SOUR Ancestry.com Family Trees\n2 NAME Ancestry.com Member Trees\n2 VERS 2025.08\n"
             "2 _TREE Invented\n3 RIN 1\n3 _ENV prd\n2 CORP Ancestry.com\n3 ADDR 1300 West Traverse Parkway\n"
             "4 CONT Lehi, UT  84043\n4 CONT USA\n1 DATE 31 Oct 2026\n2 TIME 18:48:30\n1 GEDC\n2 VERS 5.5.1\n"
             "2 FORM LINEAGE-LINKED\n1 CHAR UTF-8\n0 @SUBM1@ SUBM\n1 NAME Ancestry.com Member Trees Submitter\n",
        birth=CITED + "2 SOUR\n3 _APID 1,0::0\n", status="hypothesis",
        notes=["Left out 1 source citation without a source; a claim with such a citation stays a hypothesis",
               "Left out whole records: 1 SUBM"]),
}


def written_by(program, encoding="utf-8"):
    text = "0 HEAD\n" + program["head"] + TREE.format(birth=program.get("birth", CITED), end=program.get("end", ""))
    text = text.replace("\n", program.get("newline", "\n"))
    return (("\ufeff" if program.get("bom") else "") + text).encode(encoding)


def as_the_page_reads_it(data):
    return import_gedcom(data.decode("utf-8-sig"), case_id="programs", question="Review imported claims")


def run_cli(data):
    """The import command on a file with these bytes: exit code, messages, and whether a case was written."""
    with tempfile.TemporaryDirectory() as folder:
        source, target = Path(folder, "family.ged"), Path(folder, "case.json")
        source.write_bytes(data)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                code = main(["import-gedcom", str(source), "--region", "vietnam", "--case-id", "programs",
                             "--question", "Review", "--out", str(target)])
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue(), target.exists()


class ProgramFileTests(unittest.TestCase):
    def test_files_of_eight_programs(self):
        for name, program in PROGRAMS.items():
            with self.subTest(program=name):
                case = as_the_page_reads_it(written_by(program))
                self.assertEqual([p["names"][0]["original"] for p in case["people"]],
                                 ["Teodor Vymyslený", "가상 시험", "Ví Dụ Thử"])
                claims = [(c["type"], c.get("object_id") or c["literal_value"], c["status"]) for c in case["claims"]]
                birth = program.get("status", "single-source")
                self.assertEqual(claims, [
                    ("birth_date", "4 FEB 1871", birth), ("birth_place", "Nowhere-on-Test", birth),
                    ("death_date", "1930", "hypothesis"),
                    ("parent_of", "GD-P3", "hypothesis"), ("parent_of", "GD-P3", "hypothesis"),
                    ("spouse_of", "GD-P2", "hypothesis")])
                self.assertEqual([a["citation"] for a in case["artifacts"]], ["Invented parish register; PAGE 12"])
                expected = program.get("notes", []) + [
                    "Left out of the records of families (FAM), each with the lines under it: 1 MARR"]
                self.assertEqual(case["import_metadata"]["warnings"], expected)

    def test_command_line_says_what_was_left_out(self):
        code, said, written = run_cli(written_by(PROGRAMS["RootsMagic 7"]))
        self.assertEqual((code, written), (0, True), said)
        self.assertIn("Imported 3 people", said)
        self.assertIn("Note: Left out whole records: 2 _EVDEF, 1 SUBM", said)
        self.assertIn("each with the lines under it: 1 MARR", said)

    def test_unknown_record_that_is_not_the_programs_own_is_refused(self):
        with self.assertRaisesRegex(ValueError, "Unsupported top-level record type PERSON"):
            as_the_page_reads_it(written_by(dict(PROGRAMS["Gramps 5.1"], end="0 @P1@ PERSON\n")))

    def test_older_versions_and_encodings_are_refused_with_the_reason(self):
        ftm = PROGRAMS["Family Tree Maker for Mac 22"]
        legacy, webtrees = PROGRAMS["Legacy 8"], PROGRAMS["webtrees 2.2"]
        old = dict(ftm, head=ftm["head"].replace("VERS 5.5.1", "VERS 5.5"))  # seen in gedcom4j sample/Harry_Potter.ged
        # Legacy with CHAR ANSI: github.com/fire-eggs/YAGP "Sample GED/5.5.1". webtrees offers both encodings.
        ansi_label = dict(legacy, head=legacy["head"].replace("CHAR UTF-8", "CHAR ANSI"))
        utf16 = dict(webtrees, head=webtrees["head"].replace("CHAR UTF-8", "CHAR UNICODE"), bom=True)
        latin = written_by(ansi_label).decode("utf-8").encode("cp1252", "replace")
        ansel_label = written_by(dict(legacy, head=legacy["head"].replace("CHAR UTF-8", "CHAR ANSEL")))
        ansel = ansel_label.decode("utf-8").replace("ý", "\xe2y").encode("latin-1", "replace")  # the accent comes first
        for name, data, reason in [("GEDCOM 5.5", written_by(old), "Only GEDCOM 5.5.1 is supported; found 5.5"),
                                   ("ANSI label", written_by(ansi_label), "Unsupported GEDCOM character set ANSI"),
                                   ("ANSI bytes", latin, "must use UTF-8"),
                                   ("ANSEL label", ansel_label, "Unsupported GEDCOM character set ANSEL"),
                                   ("ANSEL bytes", ansel, "must use UTF-8"),
                                   ("UTF-16", written_by(utf16, "utf-16-le"), "must use UTF-8"),
                                   ("UTF-16, high byte first", written_by(utf16, "utf-16-be"), "must use UTF-8")]:
            with self.subTest(file=name):
                code, said, written = run_cli(data)
                self.assertNotEqual(code, 0)
                self.assertFalse(written)
                self.assertIn(reason, said)


if __name__ == "__main__":
    unittest.main()
