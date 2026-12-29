# v0.4 partial pilot QA — 2026-11-17

**Implemented in code (pilot, not a full v0.4 release):** optional Library of Congress JSON metadata search, separated from local search, explicit network-consent gate, strict fixed-host adapter, bounded query/pagination/rate/timeout/response, error states, source-first cards, and an unverified-only manual import to local case JSON. No automatic familial relationship decisions or cloud storage.

**Test results (synthetic/no external network):**

- Previous 90-test baseline passed before edits.
- Complete current Python unittest suite: **102/102 passed** (adds 12 archive contract/security/API tests).
- JavaScript syntax checks passed for `app.js`, `family.js` and `online.js`.
- Full v0.3 baseline local HTTP smoke passed (10/10 existing scenarios).
- Chromium browser smoke on **1440x900** and **390x844** passed with the shipped HTML, CSS and scripts, and the actual local Python API. Only the **external archive HTTP transport** was replaced by synthetic responses; loopback navigation itself is bridged owing to hosted browser policy. Confirmed user consent before network call, result links, pagination, error/no-result differentiation, a new unverified artifact without new claims, and no JS errors or horizontal overflow.
- GitHub Actions not used. No real family names, restricted records, passwords or provider API credentials committed.

**Not verified:** successful request to the **live** Library of Congress API (development DNS blocked), per-collection response variations from real endpoints, third-party real GEDCOMs, real local LLM tool calling, Windows installer/launcher compatibility, cross-region live search, and accessibility/security audit.

**Release decision:** safe to merge a labelled experimental pilot after full offline checks; **do not mark GKR-S04/S11 or v0.4 release complete until a real provider response is validated**, and do not claim search coverage across Asian regions.

## 2026-11-23 review-only match integration regression

- Exact feature code executed with **112/112 Python unit tests passed** (2 new localhost HTTP contract tests; 8 initial matching helper tests preserved).
- `python scripts/verify_release.py --browser`: **PASS** (Python regression, Python compilation, all 3 JS syntax checks, 10 local HTTP checks, Chromium family component).
- `python scripts/browser_smoke_online.py`: **PASS** on 1440x900 and 390x844; review-person button opens local selector, returns evidence caution, and does not change person/claim counts.
- No real names or source images were used; the external archive transport was **synthetic**. This does not validate the live Library of Congress API, direct browser-to-loopback network path, cross-region archive APIs, physical Windows launcher or historical identity.
- The user must make the comparison explicitly; it does not send private case details to the external archive. Source metadata is not independent proof or an identity match.

## 2026-12-23 First run on a physical Windows PC, first live archive request

Windows 11, Python 3.14. The suite had only been run on Linux before; 4 of its 112 tests failed here. Each fault below now has a test that fails with the old code.

| Found | Fixed |
|---|---|
| The launcher stopped with an error when another program used port 8765 | It takes the next free port and shows the address |
| Two workbenches could share one port without an error, because Windows allows that by default. Another program could have received family records typed into the page | The port is asked for exclusively |
| The CLI stopped with an encoding error when its output was piped or redirected and held Vietnamese or Korean text (the four failed tests) | Output is always UTF-8 |
| The answer to a refused request (too large, wrong origin or type) was often lost, because Windows resets a connection that still holds unread data. The client got a network error, and the release check failed because of it | The rest of the request is read before the answer |
| The archive's "are you human" page was reported as a plain refusal, and the next click sent the next request | Named, paused, and offered as a link for the person |
| The number of result pages was shown as the number of items | The documented item count is used |

- `python -m unittest discover -s tests`: **119 passed** (112 before, plus 7).
- `python scripts/browser_smoke_online.py` (headless Chromium, synthetic archive answers): **PASS** at 1440x900 and 390x844, now including the human check, its link and the pause.
- The launcher was started by `cmd.exe`, also with the Unix line ends that a downloaded ZIP has. A stand-in replaced the browser.
- Live request to the Library of Congress: **refused by a human check**, see [ARCHIVE_PILOT.md](ARCHIVE_PILOT.md). No live result is claimed.
- **Not run:** a real double-click with a visible browser, a local AI model, real GEDCOM files.
