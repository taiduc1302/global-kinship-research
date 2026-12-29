import unittest

from kinship.matching import compare_catalog_lead

PERSON = {"id": "P1", "names": [{"original": "Nguyễn Văn An", "transliteration": "Nguyen Van An"}], "living": None}
RECORD = {"provider_id": "loc", "record_id": "https://www.loc.gov/item/123/", "source_id": "LOC-123", "kind": "archival_catalog_lead", "title_as_cataloged": "Nguyễn Văn An correspondence", "date_as_cataloged": "1902", "location_as_cataloged": "Vietnam", "identity_verified": False}

class MatchingTests(unittest.TestCase):
    def test_exact_name_is_only_a_lead(self):
        result = compare_catalog_lead(PERSON, RECORD)
        self.assertEqual(result["signals"][0]["type"], "literal_name_mention")
        self.assertTrue(result["review_required"])
        self.assertFalse(result["identity_verified"])
        self.assertFalse(result["claim_created"])
        self.assertFalse(result["merge_performed"])

    def test_name_is_not_inferred_from_shared_surname(self):
        row = dict(RECORD, title_as_cataloged="Huang family genealogy")
        x = compare_catalog_lead(PERSON, row)
        self.assertEqual(x["signals"][0]["type"], "name_not_present_in_catalog_fields")

    def test_supplied_transliteration_mention(self):
        row = dict(RECORD, title_as_cataloged="Nguyen Van An: papers")
        x = compare_catalog_lead(PERSON, row)
        self.assertTrue(any(s["type"] == "literal_name_mention" for s in x["signals"]))

    def test_no_guessing_hanja_or_noms(self):
        korean = {"id": "P2", "names": [{"original": "김하늘"}]}
        row = dict(RECORD, title_as_cataloged="金何", source_id="X")
        self.assertEqual(compare_catalog_lead(korean, row)["signals"][0]["type"], "name_not_present_in_catalog_fields")

    def test_independence_is_not_inflated_by_catalog_hit(self):
        x = compare_catalog_lead(PERSON, RECORD, cited_source_groups=["G1", "G1", "G2"])
        self.assertEqual(x["existing_independent_source_groups"], ["G1", "G2"])
        self.assertEqual(x["new_independent_source_count"], 0)

    def test_reject_invalid_shapes(self):
        for person, record in [(None, RECORD), (PERSON, None), ({"names": []}, RECORD), (PERSON, {"record_id": "X"})]:
            with self.assertRaises(ValueError):
                compare_catalog_lead(person, record)

    def test_reject_fake_verified_catalog(self):
        with self.assertRaises(ValueError):
            compare_catalog_lead(PERSON, dict(RECORD, identity_verified=True))

    def test_dates_and_places_not_assumed_life_events(self):
        x = compare_catalog_lead(PERSON, RECORD)
        self.assertEqual(x["catalog_date"], "1902")
        self.assertEqual(x["catalog_place"], "Vietnam")
        self.assertFalse(x["identity_verified"])
        self.assertNotIn("birth", x)

    def signal_for(self, name, title):
        return compare_catalog_lead({"id": "P1", "names": [{"original": name}]},
                                    dict(RECORD, title_as_cataloged=title))["signals"][0]

    def test_part_of_an_ordinary_word_is_not_a_name(self):
        for name, title, words in [
                ("An", "Annual reports of the Library", "Annual"), ("Li", "Annual reports of the Library", "Library"),
                ("Ann", "Annual report", "Annual"), ("AN", "Annual report", "Annual"), ("Ким", "Кимоно", "Кимоно"),
                ("An", "Urban plan, 1901an", "Urban, plan, 1901an")]:
            with self.subTest(name=name, title=title):
                signal = self.signal_for(name, title)
                self.assertEqual(signal["type"], "name_only_inside_longer_words")
                self.assertIn(f"stands only inside {words}. ", signal["interpretation"])
        for name, title in [("Ha", "Hà Nội and Hải Phòng maps"), ("An", "An\u0303o Nuevo")]:  # other letters
            with self.subTest(name=name, title=title):
                self.assertEqual(self.signal_for(name, title)["type"], "name_not_present_in_catalog_fields")

    def test_another_form_of_the_name_is_not_passed_over_in_silence(self):
        for name, title, word in [
                ("Иванов", "Письма Иванова", "Иванова"), ("Ким", "Архив Кима", "Кима"),
                ("Ivanov", "Pis\u02b9ma Ivanova", "Ivanova"), ("Gogol", "Gogol\u02b9, Nikolaĭ", "Gogol\u02b9"),
                ("Smith", "The Smiths of Virginia", "Smiths"), ("محمد", "رسائل ومحمد", "ومحمد"),
                ("محمد", "رسائل محمد\u064c", "محمد\u064c"), ("Lê An", "Thơ Lê Anh", "Lê Anh")]:
            with self.subTest(name=name, title=title):
                signal = self.signal_for(name, title)
                self.assertEqual(signal["type"], "name_only_inside_longer_words")
                self.assertIn(f"stands only inside {word}. ", signal["interpretation"])

    def test_long_list_of_words_says_how_many_more(self):
        signal = self.signal_for("An", "Annual Angel Ankle Andes Antique Anchor Anthem")
        self.assertIn("Annual, Angel, Ankle, Andes, Antique and 2 more.", signal["interpretation"])

    def test_whole_name_is_still_found(self):
        for name, title in [("An", "Annual letters of An, 1901"), ("Li", "Li's papers"), ("Li", "Li\u02bcs papers"), ("Li", "(Li)"),
                            ("Nguyễn Văn An", "Papers;Nguyễn Văn An"), ("An", "金An"), ("Ким", "Письма (Ким)")]:
            with self.subTest(name=name, title=title):
                self.assertEqual(self.signal_for(name, title)["type"], "literal_name_mention")
        self.assertEqual(self.signal_for("An", "ANNUAL LETTERS OF AN")["type"], "casefold_name_mention")

    def test_name_in_text_without_spaces_is_found_and_the_doubt_is_said(self):
        for name, title in [("李明", "清代李明家譜"), ("阮文安", "阮文安傳"), ("김하늘", "김하늘의 편지"),
                            ("やまだ", "これはやまだのてがみ"), ("สมชาย", "จดหมายของสมชายถึงแม่")]:
            with self.subTest(name=name, title=title):
                signal = self.signal_for(name, title)
                self.assertEqual(signal["type"], "literal_name_mention")
                self.assertIn("may be part of a longer", signal["interpretation"])
        self.assertNotIn("may be part of a longer", self.signal_for("李明", "李明 家譜")["interpretation"])
        # A vowel sign that follows changes the last letter of the name.
        self.assertEqual(self.signal_for("สมชาย", "สมชายี")["type"], "name_only_inside_longer_words")

if __name__ == "__main__":
    unittest.main()