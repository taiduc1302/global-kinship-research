# v0.4 online archive search pilot (read-only, explicitly opted in)

Reviewed on: 2026-11-17, French National Library added on 2026-12-29. This is **not** a production-wide ancestor-finding service.
The pilot searches the general catalog of the French National Library (BnF), which answers this program, and metadata of digital collections at the U.S. Library of Congress, which has refused it so far. It is not a vital-records registry or evidence of who is related to whom. Historical archives for Vietnam, Korea, China and the former USSR remain separate manual research routes until a searchable and authorized API is independently selected.

## Official sources and integration eligibility

| Institution | Verified developer documentation | API access | Decision |
| --- | --- | --- | --- |
| **French National Library (BnF), general catalog** | https://api.bnf.fr/fr/api-sru-catalogue-general | Public SRU search, **no key and no account**; the page says that it is open to all without authentication and may be built into program code. Catalog entries: Licence Ouverte / Open Licence, with the source and the date of retrieval to be named (https://www.bnf.fr/fr/conditions-de-reutilisations-des-donnees-de-la-bnf, https://catalogue.bnf.fr/conditions.do). `robots.txt` of the catalog allows the path and asks for 5 seconds between requests | **Connected; live answers on 2026-12-29** (see below) |
| U.S. Library of Congress | https://www.loc.gov/apis/json-and-yaml/ and https://www.loc.gov/apis/json-and-yaml/requests/endpoints/ | Public JSON API, **no API key**; official rate limit **20 requests per minute**; digitized collections and metadata, not the entire library catalog | **Connected as a pilot in code; BLOCKED for automated search since 2026-12-26**: the live requests of 2026-12-24 and 2026-12-26 met a human check, no live result exists (see the end of this page). The link for a person stays |
| U.S. National Archives (NARA) | https://www.archives.gov/research/catalog/help/api and https://www.archives.gov/research/catalog/help/api-getting-started | Catalog API v2 requires an issued API key | **BLOCKED until an issued key and usage review**; no key was used or committed |
| Europeana | https://www.europeana.eu/en/how-to-register-for-and-manage-an-api-key | API key required | Candidate for future evaluation; **not connected** |
| Vietnam, China, Korea and other region profiles | See [SOURCE_REVIEW.md](SOURCE_REVIEW.md), [profiles.py](../src/kinship/profiles.py) | Most referenced pages are portals/finding aids, not documented open search APIs | **Manual leads only**, no silent scraping or invented results |

Rights for individual Library of Congress items vary. Viewing an item online does **not** confer rights to copy its image or republish it; see https://guides.loc.gov/digital-scholarship/faq . The app stores and displays only bounded catalog metadata, item link and a local unverified source identifier, never remote images or OCR text.

## What the implementation does

- The UI **Search archives** is separate from **Search my local case**. Typing a name in the local box never invokes the internet.
- An external request is made only after the user enters the name, explicitly checks consent and clicks **Search external archive**. Name, optional place, selected collection and catalog item date range are sent over HTTPS to the one library that the user chose; choosing another one takes the consent back. Avoid entering confidential information about living people.
- Library of Congress: supported collections are `manuscripts`, `newspapers` and `all` (`/search/` can also return contemporary website content). Query params follow the official `fo=json`, `at=results,pagination`, `q`, `c`, `sp`, `dates` contract.
- BnF: one SRU request (`operation=searchRetrieve`, `recordSchema=dublincore`) for all words of the name, anywhere in the entry, as subject or as author; place and years of publication narrow it. A name cannot change the query: quotation marks and backslashes are taken out. XML with a document type or entities is refused, and an SRU diagnostic is an error, never "nothing found".
- Fixed trusted outbound hosts `https://catalogue.bnf.fr` and `https://www.loc.gov`; no user-configurable provider URL, cookies, credentials, archive scraping, redirect following, OAuth bypass or infinite retries.
- Single requests are rate-limited to one every **5 seconds** per local server process (no more than 12/min); maximum 10 records/page, five pages, 9-second timeout (40 seconds for the BnF, whose answers took up to 21 seconds) and 1.5-MB response bound. Overload and access errors are surfaced as errors, **never as zero matches**.
- When the Library answers with its "are you human" page or with 429, the page says so and sends nothing for ten minutes or one hour. After the human check it also offers the same search as a link for the person to open. The adapter never tries to answer or avoid that check.
- Results include provider record URL/ID, source ID, unaltered catalog title and available date/place, optional contributor/rights metadata, query and UTC timestamp. Duplicate same-item URLs within a page are not repeated. There is no scored identity match and no automatic linking to a person.
- **Add as unverified lead** creates a metadata-only artifact in the user's current browser-held case; it sets `visibility=private` and does not create a genealogy claim. The user must explicitly click **Download current case JSON** to retain it; save outside a public repository.

## What the implementation does NOT do

- It does not find birth, marriage or death records. The BnF catalog lists published works (books, periodicals, maps, among them printed genealogies and local histories); its archives and manuscripts have a catalog of their own, which is not connected.
- No live successful Library of Congress API response has been obtained yet. That adapter is implemented from current official documentation and tested against strictly synthetic HTTP/JSON fixtures; production live compatibility is still a gate.
- No cross-provider archive search, person identification, matching to a supplied GEDCOM person, record authenticity checking, extended source provenance review, automatic real-family linking, remote hosting, cloud backup or protected data acquisition.
- Some archive fields vary by collection and era; absent data are left unknown and unusable/noncanonical links are omitted rather than fabricated. Catalog search is **not** an exhaustive historical search, and results for a name may refer to different people or only mention the name in another context.

## Reproducible local acceptance checks

```bash
python scripts/verify_release.py
python scripts/browser_smoke_online.py  # optional Playwright + Chromium; synthetic API transport
```

The Python tests use an injected fake provider transport with the **real local HTTP server**, assert that consent is required, and verify malformed links, 429, missing metadata, timeouts, source IDs and no kinship claims. Browser smoke uses the actual shipped HTML/CSS/JS and Python API at 1440x900 and 390x844 through a loopback bridge. No paid CI, API keys or real family information required.

### First live attempt — 2026-12-24, 04:57 UTC

- **Sent:** one search through the shipped code (page request, local server, adapter) for the neutral word `lighthouse`, collection `manuscripts`, page 1, without place or years. For this test a generic client name replaced the program's own. A request one minute earlier was also sent; its answer was not recorded because of an error in the test script.
- **Answer:** HTTP 403, `Content-Type: text/html`, header `Cf-Mitigated: challenge`. That is the Library's "are you human" page, not catalog data. The adapter reported that access was denied and assumed no result.
- **What the Library says:** under load such pages can appear even below the published limits, and programs should pause: https://www.loc.gov/apis/json-and-yaml/working-within-limits/ . The adapter neither recognised the page nor paused. Both are fixed.
- **Also found in the documentation:** `pagination.of` is the number of items, `pagination.total` the number of pages: https://www.loc.gov/apis/json-and-yaml/responses/search-results/ . The adapter showed the number of pages as the number of items. Fixed, and the synthetic answers in the tests now have the documented form.
- **Not learned:** whether the check depends on the load of that day, the network or the client name. It must not be worked around, for example by posing as a browser.

### Second live attempt — 2026-12-26, 11:20 UTC

- **Sent:** one request, the same search as on 2026-12-24 (`lighthouse`, `manuscripts`, page 1), through the shipped adapter, again with a generic client name.
- **Answer:** the same: HTTP 403, `Content-Type: text/html`, header `Cf-Mitigated: challenge`. The program named the human check, reported that no search was made, offered the link for a person and sent nothing more.
- **Decision:** by the rule in [PRODUCT_BACKLOG.md](PRODUCT_BACKLOG.md) the Library of Congress is **BLOCKED for automated search** as of 2026-12-26. No further automatic test request is planned. The adapter and its tests stay in the code. If a user presses **Search external archive**, the program still sends that one request and, after a human check, offers the same search as a link to open in a browser.
- **Not learned:** the cause. The two recorded answers do not show whether the check depends on the network, the client name or the load.

### First live answers — French National Library, 2026-12-29, 10:21 to 10:28 UTC

Five searches, all with names of historic public figures or an invented one, and with the program's own client name:

| Search | Sent by | Answer |
| --- | --- | --- |
| Alexandre de Rhodes, published 1600 to 1700 | curl, to see the form of the answer | 26 entries, after 21 seconds |
| Trương Vĩnh Ký as author, published 1860 to 1900 | the shipped local server and adapter | 78 entries, 10 on the page, none unusable |
| Phan Thanh Giản as subject | the same | connection failed after 11 seconds; reported as "cannot be reached", not as zero results |
| an invented name | the same | connection failed after 2 seconds; reported in the same way |
| the same invented name, a minute and a half later | the shipped adapter | nothing found, after 1 second |

- One address from the second answer, https://catalogue.bnf.fr/ark:/12148/cb35712975b , was opened and shows the same entry.
- **Not learned:** why two requests failed. The site itself answered in between. The program does not repeat a request; the user has to press Search again.
- **Not read:** the terms page of the portal api.bnf.fr, which did not load on that day. The terms above are those of the catalog and of the library.

### Other providers looked at on 2026-12-29

| Institution | Finding |
| --- | --- |
| National Archives of Korea | Needs an issued key, see below |
| The National Archives (UK), Discovery | [Its terms](https://www.nationalarchives.gov.uk/terms-and-conditions/discovery-for-developers-about-the-application-programming-interface-api/) give access after an e-mail with the user's IP address and forbid storing results: not usable without a person's application |
| National Library of Norway | [Open interface](https://api.nb.no/) without a key; no published terms for automatic use were found: a candidate once the library confirms them |
| Swedish National Archives | A search interface without a key exists. The `robots.txt` of the site with its terms shuts out several automated readers, so the terms were not opened: for a person to read. No search was sent |
| Finna (Finland), DigitalNZ (New Zealand) | Both sites met the program with a check for humans; not pursued |
| National Diet Library (Japan) | `robots.txt` of its search site disallows `/api`; not pursued |

### Next archive to look at: National Archives of Korea

Chosen because it is next in the sequence of [REGIONAL_ARCHIVE_CONNECTORS.md](REGIONAL_ARCHIVE_CONNECTORS.md) and has a documented search API. Its [official guide](https://www.archives.go.kr/next/newsearch/openAPI01.do), read again on 2026-12-28, asks for a key issued through the Korean public data portal, allows fewer than 1,000 queries a day and answers in RSS. No key has been requested and no request sent.

Open before any code: whether a key can be had from outside Korea, the terms of use, and whether the catalog helps family research. A person has to apply for the key. If it cannot be had, the next one in that sequence follows.

### Live provider acceptance — met for the BnF, blocked for the Library of Congress

For the BnF the table above is the evidence. For the Library of Congress the gate waits until the Library allows such requests again. The steps: on a workstation with internet access, open the workbench and **Search archives**, submit a non-sensitive historically public query, inspect the returned official item URL and request timestamp, then separately inspect the original record on the institution's own site. Record schema, fields, no-result queries, 429/unavailable handling and restrictions. Only after a documented successful real result with stable ID can the live provider acceptance gate be checked off in [PRODUCT_BACKLOG.md](PRODUCT_BACKLOG.md). A screenshot of a mocked result cannot pass this gate.
