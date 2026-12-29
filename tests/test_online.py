"""Offline tests for approved archive metadata search and zero-leak invariants."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import sys
import threading
import unittest
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from kinship.online import (ArchiveSearchError, BnfCatalogSearch, LibraryOfCongressSearch,
                            _NoRedirect, _bnf_transport, _normalize_response, _transport)
from kinship.web import Workbench


EXAMPLE = {
    "results": [
        {"id": "http://www.loc.gov/item/2024000001/", "title": "Synthetic manuscript finding aid",
         "date": "1902", "description": ["Invented metadata only"], "location": ["New York"],
         "contributor": ["Catalog contributor"], "access_restricted": False},
        {"id": "http://www.loc.gov/item/2024000001/", "title": "Duplicate mock page"},
        {"id": "https://malicious.example/secret", "title": "Do not render this external URL"},
        {"id": "https://www.loc.gov/item/2024000002/", "title": "Second synthetic item"},
    ],
    # as documented: "of" counts the items, "total" the pages
    "pagination": {"current": 1, "from": 1, "to": 10, "of": 14, "total": 2, "perpage": 10,
                   "previous": None, "next": "https://www.loc.gov/manuscripts/?sp=2"},
}


def bnf_answer(*records, total=None, extra=""):
    """An invented answer in the form that the BnF documents and that its catalog sent on 2026-12-29."""
    rows = "".join(f"""<srw:record><srw:recordSchema>dc</srw:recordSchema><srw:recordPacking>xml</srw:recordPacking>
<srw:recordData><oai_dc:dc xmlns:oai_dc="http://www.openarchives.org/OAI/2.0/oai_dc/" xmlns:dc="http://purl.org/dc/elements/1.1/">
{fields}</oai_dc:dc></srw:recordData><srw:recordIdentifier>{ark}</srw:recordIdentifier>
<srw:recordPosition>{number}</srw:recordPosition></srw:record>""" for number, (ark, fields) in enumerate(records, 1))
    return f"""\ufeff<?xml version="1.0" encoding="UTF-8"?><srw:searchRetrieveResponse xmlns:srw="http://www.loc.gov/zing/srw/"
xmlns="http://catalogue.bnf.fr/namespaces/InterXMarc" xmlns:sd="http://www.loc.gov/zing/srw/diagnostic/">
<srw:version>1.2</srw:version><srw:numberOfRecords>{len(records) if total is None else total}</srw:numberOfRecords>
<srw:records>{rows}</srw:records>{extra}</srw:searchRetrieveResponse>""".encode("utf-8")


BNF_EXAMPLE = bnf_answer(
    ("ark:/12148/cb00000001a", "<dc:identifier>http://catalogue.bnf.fr/ark:/12148/cb00000001a</dc:identifier>"
     "<dc:title>Généalogie de la famille\n   Exemple</dc:title><dc:creator>Exemple, Jean (1801-1870). Auteur du texte</dc:creator>"
     "<dc:publisher>Imprimerie inventée (Hanoï)</dc:publisher><dc:date>1869</dc:date><dc:subject>Exemple (famille)</dc:subject>"),
    ("ark:/12148/cb00000001a", "<dc:title>The same entry again</dc:title>"),
    ("https://malicious.example/secret", "<dc:title>Do not show this address</dc:title>"),
    ("ark:/12148/cb00000002b", ""), total=23)


class BnfTests(unittest.TestCase):
    def client(self, answer=BNF_EXAMPLE):
        self.sent = []
        return BnfCatalogSearch(fetch=lambda url: (self.sent.append(url), answer)[1], interval=0)

    def refusal(self, answer, **query):
        with self.assertRaises(ArchiveSearchError) as ctx:
            self.client(answer).search(**{"name": "Exemple", "consent": True, **query})
        self.assertEqual(ctx.exception.as_dict()["provider"], "bnf")
        return ctx.exception.code

    def test_documented_query_with_place_years_and_page(self):
        self.client().search(name="Nguyễn Văn An", place="Hà Nội", start_year=1880, end_year=1950,
                             collection="subject", page=3, consent=True)
        address, args = self.sent[0].split("?")
        args = parse_qs(args)
        self.assertEqual(address, "https://catalogue.bnf.fr/api/SRU")
        self.assertEqual(args.pop("query"), ['bib.subject all "Nguyễn Văn An" and bib.anywhere all "Hà Nội"'
                                             ' and bib.publicationdate >= "1880" and bib.publicationdate <= "1950"'])
        self.assertEqual(args, {"version": ["1.2"], "operation": ["searchRetrieve"], "recordSchema": ["dublincore"],
                                "startRecord": ["21"], "maximumRecords": ["10"]})

    def test_a_name_cannot_change_the_query(self):
        self.client().search(name='An" or bib.anywhere any "x\\', place='"', consent=True)
        self.assertEqual(parse_qs(self.sent[0].split("?")[1])["query"], ['bib.anywhere all "An or bib.anywhere any x"'])

    def test_entries_are_leads_with_address_source_and_date_of_retrieval(self):
        result = self.client().search(name="Exemple", consent=True)
        self.assertEqual((result["status"], result["provider"]), ("partial", "Bibliothèque nationale de France"))
        self.assertEqual(result["omitted_unusable_or_duplicate_rows"], 2)
        self.assertEqual((result["pagination"]["total"], result["pagination"]["has_next"]), (23, True))
        first, second = result["results"]
        self.assertEqual(first["record_url"], "https://catalogue.bnf.fr/ark:/12148/cb00000001a")
        self.assertEqual(first["source_id"], "BNF-cb00000001a")
        self.assertEqual(first["title_as_cataloged"], "Généalogie de la famille Exemple")
        self.assertEqual(first["date_as_cataloged"], "1869")
        self.assertEqual(first["contributors_as_cataloged"], "Exemple, Jean (1801-1870). Auteur du texte")
        self.assertEqual(first["description"], "Published by Imprimerie inventée (Hanoï); Exemple (famille)")
        self.assertIn("Licence Ouverte", first["rights_note"])
        self.assertEqual(first["retrieved_at_utc"], result["searched_at_utc"])
        self.assertFalse(first["identity_verified"] or first["record_original_inspected"])
        self.assertEqual((second["title_as_cataloged"], second["date_as_cataloged"]), ("Untitled catalog item", None))

    def test_nothing_found_is_told_apart_from_an_answer_that_cannot_be_used(self):
        self.assertEqual(self.client(bnf_answer()).search(name="Exemple", consent=True)["status"], "no_results")
        self.assertEqual(self.client(bnf_answer(total=4)).search(name="Exemple", consent=True)["status"], "incomplete")
        diagnostic = "<srw:diagnostics><sd:diagnostic><sd:message>Invented</sd:message></sd:diagnostic></srw:diagnostics>"
        self.assertEqual(self.refusal(bnf_answer(total=0, extra=diagnostic)), "provider_query_rejected")
        for unusable in (BNF_EXAMPLE[:-30], b"<html/>", bnf_answer(total="many"), b"\xff\xfe",
                         b'<!DOCTYPE a [<!ENTITY b "c">]><a>&b;</a>'):
            with self.subTest(unusable=unusable[:40]):
                self.assertEqual(self.refusal(unusable), "provider_format")

    def test_nothing_is_sent_without_consent_or_with_a_bad_query(self):
        self.assertEqual(self.refusal(BNF_EXAMPLE, consent=False), "consent_required")
        for query in ({"name": '""'}, {"collection": "manuscripts"}, {"collection": []}, {"page": 6}, {"start_year": 1900}):
            with self.subTest(query=query):
                self.assertEqual(self.refusal(BNF_EXAMPLE, **query), "invalid_query")
                self.assertEqual(self.sent, [])

    def test_transport_takes_xml_and_nothing_else(self):
        class Library(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/xml;charset=UTF-8" if self.path == "/xml" else "text/html")
                self.end_headers()
                self.wfile.write(BNF_EXAMPLE)

            def log_message(self, fmt, *args):
                return

        server = HTTPServer(("127.0.0.1", 0), Library)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            self.assertEqual(_bnf_transport(f"http://127.0.0.1:{server.server_port}/xml"), BNF_EXAMPLE)
            with self.assertRaises(ArchiveSearchError) as ctx:
                _bnf_transport(f"http://127.0.0.1:{server.server_port}/page")
            self.assertEqual(ctx.exception.code, "provider_format")
        finally:
            server.shutdown()
            server.server_close()


class ProviderTests(unittest.TestCase):
    def test_real_endpoint_shape_and_utf8_query_encoded(self):
        seen = []
        client = LibraryOfCongressSearch(fetch=lambda url: (seen.append(url), EXAMPLE)[1], interval=0)
        result = client.search(name="Nguy\u1ec5n V\u0103n An", place="H\u00e0 N\u1ed9i", start_year=1880,
                               end_year=1950, collection="manuscripts", page=1, consent=True)
        self.assertEqual(len(seen), 1)
        parsed = urlsplit(seen[0])
        self.assertEqual(parsed.scheme, "https")
        self.assertEqual(parsed.hostname, "www.loc.gov")
        self.assertEqual(parsed.path, "/manuscripts/")
        args = parse_qs(parsed.query)
        self.assertEqual(args["q"], ["Nguy\u1ec5n V\u0103n An H\u00e0 N\u1ed9i"])
        self.assertEqual(args["dates"], ["1880/1950"])
        self.assertEqual(args["fo"], ["json"])
        self.assertEqual(args["c"], ["10"])
        self.assertEqual(result["status"], "partial")
        self.assertEqual(len(result["results"]), 2)
        self.assertFalse(result["results"][0]["identity_verified"])
        self.assertFalse(result["results"][0]["record_original_inspected"])
        self.assertEqual(result["results"][0]["record_url"], "https://www.loc.gov/item/2024000001/")
        self.assertEqual(result["omitted_unusable_or_duplicate_rows"], 2)
        self.assertTrue(result["pagination"]["has_next"])
        self.assertEqual(result["pagination"]["total"], 14, "items, not pages")

    def test_human_check_is_named_paused_and_left_to_the_person(self):
        # The Library may answer with its "are you human" page (seen live: 403, cf-mitigated: challenge).
        class HumanCheck(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(403)
                self.send_header("Content-Type", "text/html; charset=UTF-8")
                self.send_header("Cf-Mitigated", "challenge")
                self.end_headers()
                self.wfile.write(b"<html>Just a moment...</html>")

            def log_message(self, fmt, *args):
                return

        server = HTTPServer(("127.0.0.1", 0), HumanCheck)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        now = [50.]
        calls = []

        def fetch(url):
            calls.append(url)
            return _transport(f"http://127.0.0.1:{server.server_port}/")
        client = LibraryOfCongressSearch(fetch=fetch, clock=lambda: now[0], interval=5)
        try:
            with self.assertRaises(ArchiveSearchError) as ctx:
                client.search(name="lighthouse", place="Maine", start_year=1880, end_year=1900, consent=True)
            answer = ctx.exception.as_dict()
            self.assertEqual(answer["code"], "provider_challenge")
            self.assertFalse(answer["record_search_executed"])
            self.assertEqual(answer["retry_after_seconds"], 600)
            self.assertEqual(answer["open_in_browser_url"],
                             "https://www.loc.gov/manuscripts/?q=lighthouse+Maine&dates=1880%2F1900")
            now[0] += 599
            with self.assertRaises(ArchiveSearchError) as ctx:
                client.search(name="lighthouse", consent=True)
            self.assertEqual((ctx.exception.code, ctx.exception.retry_after), ("rate_limited", 1))
            self.assertEqual(len(calls), 1, "nothing is sent during the pause")
            now[0] += 1
            with self.assertRaises(ArchiveSearchError):
                client.search(name="lighthouse", consent=True)
            self.assertEqual(len(calls), 2)
        finally:
            server.shutdown()
            server.server_close()

    def test_rate_limit_answer_pauses_for_the_published_hour(self):
        now = [0.]
        calls = []

        def fetch(url):
            calls.append(url)
            raise ArchiveSearchError("provider_rate_limited", "Archive rate limit reached; retry later", 429)
        client = LibraryOfCongressSearch(fetch=fetch, clock=lambda: now[0], interval=0)
        for later, expected_calls in ((0, 1), (3599, 1), (3600, 2)):
            now[0] = later
            with self.assertRaises(ArchiveSearchError) as ctx:
                client.search(name="lighthouse", consent=True)
            self.assertEqual(len(calls), expected_calls)
            self.assertIsNone(ctx.exception.browser_url)

    def test_explicit_consent_required_before_any_request(self):
        calls = []
        client = LibraryOfCongressSearch(fetch=lambda url: calls.append(url), interval=0)
        with self.assertRaises(ArchiveSearchError) as ctx:
            client.search(name="Jason Huang", consent=False)
        self.assertEqual(ctx.exception.code, "consent_required")
        self.assertEqual(calls, [])

    def test_bad_inputs_never_contact_archive(self):
        calls = []
        client = LibraryOfCongressSearch(fetch=lambda url: calls.append(url), interval=0)
        cases = [{"name": "x"}, {"name": "a\nsecret"}, {"name": "John", "place": 24},
                 {"name": "John", "collection": "https://example.com"},
                 {"name": "John", "page": 0}, {"name": "John", "page": True},
                 {"name": "John", "start_year": 1900},
                 {"name": "John", "start_year": 2010, "end_year": 1900},
                 {"name": "John", "start_year": "1900", "end_year": 1950}]
        for params in cases:
            with self.subTest(params=params), self.assertRaises(ArchiveSearchError):
                client.search(consent=True, **params)
        self.assertEqual(calls, [])

    def test_bounded_throttle_does_not_retry_or_contact(self):
        now = [120.]
        calls = []
        client = LibraryOfCongressSearch(fetch=lambda url: (calls.append(url), {"results": []})[1],
                                        clock=lambda: now[0], interval=5)
        client.search(name="Jason Huang", consent=True)
        with self.assertRaises(ArchiveSearchError) as ctx:
            client.search(name="Jason Huang", consent=True)
        self.assertEqual(ctx.exception.code, "rate_limited")
        self.assertEqual(ctx.exception.http_status, 429)
        self.assertEqual(len(calls), 1)
        now[0] += 5
        client.search(name="Jason Huang", consent=True)
        self.assertEqual(len(calls), 2)

    def test_empty_results_not_confused_with_provider_error(self):
        client = LibraryOfCongressSearch(fetch=lambda url: {"results": [], "pagination": {"of": 0, "total": 0}}, interval=0)
        self.assertEqual(client.search(name="fictional name", consent=True)["status"], "no_results")
        invalid = LibraryOfCongressSearch(fetch=lambda url: {"error": "temporarily unavailable"}, interval=0)
        with self.assertRaises(ArchiveSearchError) as ctx:
            invalid.search(name="fictional name", consent=True)
        self.assertEqual(ctx.exception.code, "provider_format")

    def test_network_failure_not_zero_records(self):
        def fail(url):
            raise OSError("blocked outbound DNS")
        client = LibraryOfCongressSearch(fetch=fail, interval=0)
        with self.assertRaises(ArchiveSearchError) as ctx:
            client.search(name="Jason Huang", consent=True)
        self.assertEqual(ctx.exception.code, "provider_unavailable")
        self.assertEqual(ctx.exception.http_status, 503)

    def test_reject_untrusted_links_and_keep_independent_ids(self):
        rows = {"results": [{"id": "https://www.loc.gov.evil.test/item/xxx", "title": "Bad"},
                            {"url": "https://www.loc.gov:8888/item/xxx", "title": "Port"},
                            {"id": "https://www.loc.gov/item/2024000003/", "title": "Good"}]}
        result = _normalize_response(rows, {"page": 1}, "https://www.loc.gov/manuscripts/")
        self.assertEqual(len(result["results"]), 1)
        self.assertEqual(result["omitted_unusable_or_duplicate_rows"], 2)
        self.assertTrue(result["results"][0]["source_id"].startswith("LOC-"))

    def test_redirect_is_rejected_before_leaving_approved_origin(self):
        with self.assertRaises(ArchiveSearchError):
            _NoRedirect().redirect_request(None, None, 302, "moved", {}, "https://evil.test/collect")

    def test_collection_paging_is_capped(self):
        client = LibraryOfCongressSearch(fetch=lambda url: EXAMPLE, interval=0)
        data = client.search(name="fictional", collection="newspapers", page=5, consent=True)
        self.assertFalse(data["pagination"]["has_next"])
        with self.assertRaises(ArchiveSearchError):
            client.search(name="fictional", page=6, consent=True)


class HTTPArchiveSearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.calls = []
        cls.archive = LibraryOfCongressSearch(fetch=lambda url: (cls.calls.append(url), EXAMPLE)[1], interval=0)
        cls.bnf_calls = []
        cls.bnf = BnfCatalogSearch(fetch=lambda url: (cls.bnf_calls.append(url), BNF_EXAMPLE)[1], interval=0)
        cls.server = Workbench(("127.0.0.1", 0), archive_clients=[cls.bnf, cls.archive])
        cls.host = f"http://127.0.0.1:{cls.server.server_port}"
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=3)

    def request(self, path, data=None, headers=None):
        payload = json.dumps(data).encode("utf-8") if data is not None else None
        common = {"Content-Type": "application/json"} if data is not None else {}
        common.update(headers or {})
        try:
            with urlopen(Request(self.host + path, data=payload, headers=common), timeout=5) as response:
                return response.status, json.loads(response.read())
        except HTTPError as response:
            return response.code, json.loads(response.read())

    def test_provider_catalog_and_explicit_search(self):
        status, providers = self.request("/api/archive-providers")
        self.assertEqual(status, 200)
        self.assertEqual([(p["id"], p["status"]) for p in providers["providers"]],
                         [("bnf", "available_when_online"), ("loc", "refused_this_program")])
        before = len(self.calls)
        status, result = self.request("/api/search-archives", {"provider_id": "loc", "name": "Jason Huang", "consent": True})
        self.assertEqual(status, 200)
        self.assertGreater(len(self.calls), before)
        self.assertTrue(result["record_search_executed"])
        self.assertEqual(len(result["results"]), 2)

    def test_a_search_goes_only_to_the_chosen_library_and_its_lead_can_be_compared(self):
        before = len(self.calls)
        status, result = self.request("/api/search-archives", {"provider_id": "bnf", "name": "Exemple", "consent": True})
        self.assertEqual((status, result["provider_id"]), (200, "bnf"))
        self.assertEqual((len(self.bnf_calls), len(self.calls)), (1, before))
        case = self.request("/api/demo")[1]["case"]
        lead = result["results"][0]
        question = {"case": case, "person_id": case["people"][0]["id"], "record": lead}
        status, body = self.request("/api/compare-catalog-lead", question)
        self.assertEqual((status, body.get("identity_verified")), (200, False), body)
        for forged in ({"provider_id": "loc"}, {"provider_id": ["bnf"]}, {"source_id": "BNF-cb00000009z"},
                       {"record_url": "https://catalogue.bnf.fr.evil.example/ark:/12148/cb00000001a"}):
            with self.subTest(forged=forged):
                self.assertEqual(self.request("/api/compare-catalog-lead", dict(question, record=dict(lead, **forged)))[0], 400)

    def test_http_blocks_without_consent_or_wrong_provider(self):
        before = len(self.calls)
        for data in ({"provider_id": "loc", "name": "Jason Huang", "consent": False},
                     {"provider_id": "random", "name": "Jason Huang", "consent": True},
                     {"provider_id": ["loc"], "name": "Jason Huang", "consent": True}):
            status, response = self.request("/api/search-archives", data)
            self.assertEqual(status, 400)
            self.assertIn("code", response)
        self.assertEqual(len(self.calls), before)

    def test_http_review_only_comparison_of_supplied_person(self):
        from kinship.online import _normalize
        status, demo = self.request("/api/demo")
        self.assertEqual(status, 200)
        case = demo["case"]
        person = case["people"][0]
        name = person["names"][0]["original"]
        record = _normalize({"id": "https://www.loc.gov/item/synthetic-compare/",
                             "title": f"{name} archival correspondence", "date": "1901"})
        before = len(self.calls)
        status, result = self.request("/api/compare-catalog-lead", {
            "case": case, "person_id": person["id"], "record": record})
        self.assertEqual(status, 200, result)
        self.assertEqual(len(self.calls), before, "Comparison must be offline")
        self.assertTrue(result["review_required"])
        self.assertFalse(result["identity_verified"])
        self.assertFalse(result["claim_created"])
        self.assertFalse(result["merge_performed"])
        self.assertEqual(result["new_independent_source_count"], 0)
        self.assertEqual(result["signals"][0]["type"], "literal_name_mention")

    def test_http_comparison_counts_evidence_for_both_people_of_a_relationship(self):
        from kinship.online import _normalize
        _, demo = self.request("/api/demo")
        record = _normalize({"id": "https://www.loc.gov/item/synthetic-compare/", "title": "Sample"})
        # P1 is the subject and P2 the object of claim C1; P3 has a claim of its own.
        for person_id, groups in [("P1", ["G1", "G2"]), ("P2", ["G1", "G2"]), ("P3", ["G2"])]:
            with self.subTest(person_id=person_id):
                status, result = self.request("/api/compare-catalog-lead", {
                    "case": demo["case"], "person_id": person_id, "record": record})
                self.assertEqual(status, 200, result)
                self.assertEqual(result["existing_independent_source_groups"], groups)
                self.assertEqual(result["new_independent_source_count"], 0)

    def test_http_comparison_rejects_unknown_person_and_forged_source(self):
        from kinship.online import _normalize
        _, demo = self.request("/api/demo")
        case = demo["case"]
        record = _normalize({"id": "https://www.loc.gov/item/synthetic-compare/", "title": "Sample"})
        for person_id, candidate in [
            ("missing", record),
            (case["people"][0]["id"], dict(record, record_url="https://evil.example/item/secret")),
            (case["people"][0]["id"], dict(record, identity_verified=True)),
            (case["people"][0]["id"], dict(record, source_id="LOC-0123456789abcdef")),
            (case["people"][0]["id"], {k: v for k, v in record.items() if k != "source_id"}),
        ]:
            with self.subTest(person_id=person_id, record_url=candidate.get("record_url"),
                              source_id=candidate.get("source_id")):
                status, body = self.request("/api/compare-catalog-lead", {
                    "case": case, "person_id": person_id, "record": candidate})
                self.assertEqual(status, 400, body)

    def test_http_cross_site_origin_is_forbidden(self):
        before = len(self.calls)
        status, response = self.request("/api/search-archives", {"provider_id": "loc", "name": "Jason Huang", "consent": True},
                                        {"Origin": "https://untrusted.example"})
        self.assertEqual(status, 403)
        self.assertEqual(len(self.calls), before)


if __name__ == "__main__":
    unittest.main()