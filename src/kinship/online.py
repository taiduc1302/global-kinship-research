"""Opt-in read-only archive metadata search; no family identity resolution.

Two documented public interfaces are connected: the general catalog of the French National Library (BnF, SRU) and
the Library of Congress JSON API, which has refused this program so far (docs/ARCHIVE_PILOT.md).
External requests require user consent, are strictly host/path bounded, and
never import or approve historical claims without researcher review.
"""
from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
import re
from threading import Lock
from time import monotonic
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from xml.etree import ElementTree


PROVIDER_ID = "loc"
PROVIDER_NAME = "Library of Congress"
COLLECTIONS = {"manuscripts": "/manuscripts/", "newspapers": "/newspapers/", "all": "/search/"}
MAX_PAGE = 5
PAGE_SIZE = 10
MIN_INTERVAL_SECONDS = 5  # < 20 calls/min published by Library of Congress; the crawl delay in the robots.txt of the BnF.
# No further request after a refusal: an hour for 429 (the length of the published block), ten minutes for the
# "are you human" page the Library shows under load. https://www.loc.gov/apis/json-and-yaml/working-within-limits/
PAUSE_AFTER_REFUSAL_SECONDS = {"provider_rate_limited": 3600, "provider_challenge": 600}
MAX_RESPONSE_BYTES = 1_500_000
BNF_ID = "bnf"
BNF_NAME = "Bibliothèque nationale de France"
BNF_ENDPOINT = "https://catalogue.bnf.fr/api/SRU"
BNF_COLLECTIONS = {"all": "bib.anywhere", "subject": "bib.subject", "author": "bib.author"}  # names of its indexes
BNF_TIMEOUT_SECONDS = 40  # the first live answer took 21 seconds
SRW = "{http://www.loc.gov/zing/srw/}"
DC = "{http://purl.org/dc/elements/1.1/}"


class ArchiveSearchError(ValueError):
    def __init__(self, code: str, message: str, http_status: int = 400, retry_after: int | None = None):
        super().__init__(message)
        self.code = code
        self.http_status = http_status
        self.retry_after = retry_after
        self.provider = None
        self.browser_url = None  # the same search for a person to open, when the program itself was refused

    def as_dict(self):
        value = {"error": str(self), "code": self.code, "provider": self.provider,
                 "record_search_executed": self.code not in {"consent_required", "invalid_query", "rate_limited",
                                                             "provider_challenge"}}
        if self.retry_after is not None:
            value["retry_after_seconds"] = self.retry_after
        if self.browser_url is not None:
            value["open_in_browser_url"] = self.browser_url
        return value


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ArchiveSearchError("provider_redirect", "Archive API redirected the request; no further requests were made", 502)


def _download(url: str, kind: str, timeout: float) -> bytes:
    """One request for an answer of this kind ("json" or "xml")."""
    request = Request(url, headers={"Accept": f"application/{kind}",
                                    "User-Agent": "GlobalKinshipResearch/0.4 (read-only archive research)"})
    opener = build_opener(_NoRedirect())
    try:
        with opener.open(request, timeout=timeout) as response:
            if kind not in response.headers.get("Content-Type", "").lower():
                raise ArchiveSearchError("provider_format", f"Archive returned a non-{kind.upper()} response", 502)
            raw = response.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                raise ArchiveSearchError("provider_response_too_large", "Archive response exceeded the safety limit", 502)
    except HTTPError as exc:
        if exc.headers.get("cf-mitigated", "").lower() == "challenge":  # seen live on 2026-12-24 with status 403
            raise ArchiveSearchError("provider_challenge", "The archive is asking visitors to confirm that they are human. This program does not do that, so no search was made", 503) from None
        if exc.code == 429:
            raise ArchiveSearchError("provider_rate_limited", "Archive rate limit reached; retry later", 429) from None
        if exc.code in {401, 403}:
            raise ArchiveSearchError("provider_forbidden", "Archive denied access; no results were assumed", 502) from None
        raise ArchiveSearchError("provider_unavailable", "Archive returned a request error", 502) from None
    except (URLError, TimeoutError, OSError):
        raise ArchiveSearchError("provider_unavailable", "Archive cannot be reached; no results were assumed", 503) from None
    return raw


def _bnf_transport(url: str) -> bytes:
    return _download(url, "xml", BNF_TIMEOUT_SECONDS)


def _transport(url: str) -> dict:
    raw = _download(url, "json", 9)
    try:
        result = json.loads(raw)
    except (ValueError, UnicodeError):
        raise ArchiveSearchError("provider_format", "Archive response was not valid JSON", 502) from None
    if not isinstance(result, dict):
        raise ArchiveSearchError("provider_format", "Archive response was not a JSON object", 502)
    return result


def _plain(value, limit: int = 250) -> str:
    if isinstance(value, str):
        return value.strip()[:limit]
    if isinstance(value, list):
        return "; ".join(v.strip() for v in value if isinstance(v, str))[:limit]
    return ""


def _item_url(value) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        url = urlsplit(value)
        if (url.scheme not in {"https", "http"} or
            url.hostname not in {"www.loc.gov", "loc.gov"} or
            url.username is not None or url.password is not None or url.port is not None or
            not url.path.startswith(("/item/", "/resource/"))):
            return None
        return urlunsplit(("https", "www.loc.gov", url.path, "", ""))
    except ValueError:
        return None


def _source_id(url: str) -> str:
    """The ID of a catalog item in a case; it follows from the item's address and nothing else."""
    return "LOC-" + sha256(url.encode("utf-8")).hexdigest()[:16]


def _normalize(row: dict) -> dict | None:
    if not isinstance(row, dict):
        return None
    url = _item_url(row.get("id")) or _item_url(row.get("url"))
    if not url:
        return None
    title = _plain(row.get("title"), 300) or "Untitled catalog item"
    return {
        "provider_id": PROVIDER_ID,
        "record_id": url, "record_url": url,
        "source_id": _source_id(url),
        "title_as_cataloged": title,
        "date_as_cataloged": _plain(row.get("date")) or None,
        "location_as_cataloged": _plain(row.get("location")) or None,
        "description": _plain(row.get("description"), 500),
        "contributors_as_cataloged": _plain(row.get("contributor"), 240),
        "rights_note": _plain(row.get("rights"), 300) or None,
        "access_restricted": row.get("access_restricted") if isinstance(row.get("access_restricted"), bool) else None,
        "kind": "archival_catalog_lead", "identity_verified": False,
        "record_original_inspected": False,
    }


def _normalize_response(payload, request: dict, endpoint: str) -> dict:
    if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
        raise ArchiveSearchError("provider_format", "Archive API response lacked a results list", 502)
    pagination = payload.get("pagination")
    meta = pagination if isinstance(pagination, dict) else {}
    total = meta.get("of")  # number of items; the field called "total" is the number of pages
    if not isinstance(total, int) or isinstance(total, bool) or total < 0:
        total = None
    return _page([_normalize(raw) for raw in payload["results"][:PAGE_SIZE]], request, total, bool(meta.get("next")),
                 PROVIDER_ID, PROVIDER_NAME, endpoint)


def _page(rows: list, request: dict, total: int | None, has_next: bool,
          provider_id: str, provider_name: str, endpoint: str) -> dict:
    """The answer to the page of the workbench; rows are normalized records, or None for an unusable one."""
    searched_at = datetime.now(timezone.utc).isoformat()
    records = {}
    for record in rows:
        if record and record["record_id"] not in records:
            records[record["record_id"]] = dict(record, retrieved_at_utc=searched_at)
    omitted = len(rows) - len(records)
    if total is not None:
        has_next = has_next or total > request["page"] * PAGE_SIZE
    if request["page"] >= MAX_PAGE:
        has_next = False
    status = "results" if records else "no_results"
    if omitted:
        status = "partial" if records else "incomplete"
    return {
        "status": status, "provider_id": provider_id, "provider": provider_name,
        "record_search_executed": True, "archive_endpoint": endpoint,
        "searched_at_utc": searched_at,
        "query": request, "results": list(records.values()), "omitted_unusable_or_duplicate_rows": omitted,
        "pagination": {"page": request["page"], "page_size": PAGE_SIZE, "total": total, "has_next": has_next},
        "records_are": "Catalog metadata leads, NOT identity matches or proven relatives",
        "external_transfer_notice": f"Search name, optional place and catalog year range were sent to {provider_name}",
    }


def _bnf_item_url(value) -> str | None:
    """The permanent address of a catalog entry; the catalog itself writes it with http."""
    if not isinstance(value, str):
        return None
    match = re.fullmatch(r"(?:https?://catalogue\.bnf\.fr/)?(ark:/12148/cb[0-9a-z]{6,20})", value)
    return f"https://catalogue.bnf.fr/{match[1]}" if match else None


def _bnf_source_id(url: str) -> str:
    return "BNF-" + url.rsplit("/", 1)[1]


def lead_identity(provider_id, url) -> tuple[str, str] | None:
    """The canonical address and source ID of a catalog entry of a connected library, or None."""
    canonical, source_id = {PROVIDER_ID: (_item_url, _source_id),
                            BNF_ID: (_bnf_item_url, _bnf_source_id)}.get(provider_id, (lambda value: None, None))
    address = canonical(url)
    return (address, source_id(address)) if address else None


def _normalize_bnf(record) -> dict | None:
    url = _bnf_item_url(record.findtext(f"{SRW}recordIdentifier"))
    fields: dict[str, list[str]] = {}
    for element in record.iter():
        if isinstance(element.tag, str) and element.tag.startswith(DC) and element.text:
            fields.setdefault(element.tag[len(DC):], []).append(" ".join(element.text.split()))
    url = url or next(filter(None, map(_bnf_item_url, fields.get("identifier", []))), None)
    if not url:
        return None
    published = _plain(fields.get("publisher"))
    return {
        "provider_id": BNF_ID,
        "record_id": url, "record_url": url,
        "source_id": _bnf_source_id(url),
        "title_as_cataloged": _plain(fields.get("title"), 300) or "Untitled catalog item",
        "date_as_cataloged": _plain(fields.get("date")) or None,
        "location_as_cataloged": _plain(fields.get("coverage")) or None,
        "description": _plain(([f"Published by {published}"] if published else [])
                              + fields.get("subject", []) + fields.get("description", []), 500),
        "contributors_as_cataloged": _plain(fields.get("creator", []) + fields.get("contributor", []), 240),
        # the licence asks for the source and the date of retrieval; the date stands in retrieved_at_utc
        "rights_note": f"catalog entry from {BNF_NAME}, Licence Ouverte / Open Licence; the work itself may be protected",
        "access_restricted": None,
        "kind": "archival_catalog_lead", "identity_verified": False,
        "record_original_inspected": False,
    }


def _normalize_bnf_response(raw: bytes, request: dict) -> dict:
    try:
        text = raw.decode("utf-8-sig")  # the documented encoding; the check below has to see what the parser sees
        if "<!DOCTYPE" in text or "<!ENTITY" in text:
            raise ArchiveSearchError("provider_format", "Archive response was not plain XML", 502)
        root = ElementTree.fromstring(text)
    except (ElementTree.ParseError, UnicodeError):
        raise ArchiveSearchError("provider_format", "Archive response was not valid XML", 502) from None
    if root.find(f"{SRW}diagnostics") is not None:  # an answer to a query it could not run, not an empty result
        raise ArchiveSearchError("provider_query_rejected", "Archive could not run this query; no results were assumed", 502)
    total = root.findtext(f"{SRW}numberOfRecords", "").strip()
    if root.tag != f"{SRW}searchRetrieveResponse" or not (total.isascii() and total.isdigit()):
        raise ArchiveSearchError("provider_format", "Archive API response lacked a number of results", 502)
    rows = root.findall(f"{SRW}records/{SRW}record")[:PAGE_SIZE]
    result = _page([_normalize_bnf(row) for row in rows], request, int(total), False, BNF_ID, BNF_NAME, BNF_ENDPOINT)
    if not rows and int(total) > (request["page"] - 1) * PAGE_SIZE:
        result["status"] = "incomplete"  # it counts entries for this page but sent none
    return result


class _CatalogSearch:
    """One request per explicit search, bounded throttle, a pause after a refusal, no hidden retries."""

    provider_id: str
    provider_name: str
    collections: dict
    default_collection: str
    default_fetch = None

    def __init__(self, *, fetch=None, clock=None, interval: float = MIN_INTERVAL_SECONDS):
        self.fetch = fetch or type(self).default_fetch
        self.clock = clock or monotonic
        self.interval = interval
        self._lock = Lock()
        self._previous = float("-inf")
        self._paused_until = float("-inf")

    def _url(self, request: dict) -> str:
        raise NotImplementedError

    def _browser_url(self, request: dict) -> str | None:
        return None

    def _read(self, raw, request: dict) -> dict:
        raise NotImplementedError

    def search(self, **query) -> dict:
        try:
            return self._search(**query)
        except ArchiveSearchError as exc:
            exc.provider = self.provider_id
            raise

    def _search(self, *, name, place="", start_year=None, end_year=None,
                collection=None, page=1, consent=False) -> dict:
        if consent is not True:
            raise ArchiveSearchError("consent_required", f"Please confirm the search terms may be sent to {self.provider_name}", 400)
        if not isinstance(name, str) or not 2 <= len(name.strip()) <= 160 or any(ord(c) < 32 for c in name):
            raise ArchiveSearchError("invalid_query", "Enter a search name of 2-160 characters", 400)
        if not isinstance(place, str) or len(place) > 100 or any(ord(c) < 32 for c in place):
            raise ArchiveSearchError("invalid_query", "Place must be plain text up to 100 characters", 400)
        collection = self.default_collection if collection is None else collection
        if not isinstance(collection, str) or collection not in self.collections:
            raise ArchiveSearchError("invalid_query", f"Unsupported {self.provider_name} collection", 400)
        if not isinstance(page, int) or isinstance(page, bool) or not 1 <= page <= MAX_PAGE:
            raise ArchiveSearchError("invalid_query", "Page must be between 1 and 5", 400)
        for value in (start_year, end_year):
            if value is not None and (not isinstance(value, int) or isinstance(value, bool) or not 1500 <= value <= 2100):
                raise ArchiveSearchError("invalid_query", "Catalog year must be between 1500 and 2100", 400)
        if start_year is not None and end_year is not None and start_year > end_year:
            raise ArchiveSearchError("invalid_query", "Start year must not be after end year", 400)
        if (start_year is None) != (end_year is None):
            raise ArchiveSearchError("invalid_query", "Supply both record years, or neither", 400)
        request = {"name": name.strip(), "place": place.strip(), "start_year": start_year,
                   "end_year": end_year, "collection": collection, "page": page}
        url = self._url(request)
        with self._lock:
            now = self.clock()
            if now < self._paused_until:
                raise ArchiveSearchError("rate_limited", f"{self.provider_name} refused the last request, so no new one is sent yet", 429,
                                         max(1, int(self._paused_until - now + 0.999)))
            elapsed = now - self._previous
            if elapsed < self.interval:
                delay = max(1, int(self.interval - elapsed + 0.999))
                raise ArchiveSearchError("rate_limited", "Please wait before making another archive request", 429, delay)
            self._previous = now
        try:
            raw = self.fetch(url)
        except ArchiveSearchError as exc:
            if exc.code in PAUSE_AFTER_REFUSAL_SECONDS:
                exc.retry_after = PAUSE_AFTER_REFUSAL_SECONDS[exc.code]
                with self._lock:
                    self._paused_until = self.clock() + exc.retry_after
            if exc.code == "provider_challenge":
                exc.browser_url = self._browser_url(request)
            raise
        except (OSError, ValueError, TimeoutError):
            raise ArchiveSearchError("provider_unavailable", "Archive request failed; no results were assumed", 503) from None
        return self._read(raw, request)


class LibraryOfCongressSearch(_CatalogSearch):
    provider_id = PROVIDER_ID
    provider_name = PROVIDER_NAME
    collections = COLLECTIONS
    default_collection = "manuscripts"
    default_fetch = staticmethod(_transport)

    def _endpoint(self, request: dict) -> str:
        return "https://www.loc.gov" + COLLECTIONS[request["collection"]]

    def _terms(self, request: dict) -> dict:
        terms = {"q": " ".join(x for x in (request["name"], request["place"]) if x)}
        if request["start_year"] is not None:
            terms["dates"] = f"{request['start_year']}/{request['end_year']}"
        return terms

    def _url(self, request: dict) -> str:
        return self._endpoint(request) + "?" + urlencode({"fo": "json", "at": "results,pagination", "c": PAGE_SIZE,
                                                          "sp": request["page"], **self._terms(request)})

    def _browser_url(self, request: dict) -> str:
        return self._endpoint(request) + "?" + urlencode(self._terms(request))

    def _read(self, raw, request: dict) -> dict:
        return _normalize_response(raw, request, self._endpoint(request))


class BnfCatalogSearch(_CatalogSearch):
    """The general catalog of the BnF: https://api.bnf.fr/fr/api-sru-catalogue-general (open to all, no key)."""

    provider_id = BNF_ID
    provider_name = BNF_NAME
    collections = BNF_COLLECTIONS
    default_collection = "all"
    default_fetch = staticmethod(_bnf_transport)

    def _url(self, request: dict) -> str:
        def words(value: str) -> str:
            # Inside the quotes of a query only these two characters have a meaning that could end them.
            return '"' + " ".join(value.replace('"', " ").replace("\\", " ").split()) + '"'

        if not any(c.isalnum() for c in request["name"]):
            raise ArchiveSearchError("invalid_query", "Enter a search name with letters", 400)
        query = f"{BNF_COLLECTIONS[request['collection']]} all {words(request['name'])}"
        if any(c.isalnum() for c in request["place"]):
            query += f" and bib.anywhere all {words(request['place'])}"
        if request["start_year"] is not None:
            query += (f' and bib.publicationdate >= "{request["start_year"]}"'
                      f' and bib.publicationdate <= "{request["end_year"]}"')
        return BNF_ENDPOINT + "?" + urlencode({
            "version": "1.2", "operation": "searchRetrieve", "query": query, "recordSchema": "dublincore",
            "startRecord": (request["page"] - 1) * PAGE_SIZE + 1, "maximumRecords": PAGE_SIZE})

    def _read(self, raw, request: dict) -> dict:
        return _normalize_bnf_response(raw, request)
