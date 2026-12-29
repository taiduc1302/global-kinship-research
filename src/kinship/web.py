"""Local-only static workbench and read-only research API, Python stdlib only."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from urllib.parse import parse_qs, urlsplit
import json
import os
import socket

from kinship.agent import OpenAICompatibleClient, ResearchAgent
from kinship.gedcom import import_gedcom
from kinship.online import ArchiveSearchError, BnfCatalogSearch, LibraryOfCongressSearch, lead_identity
from kinship.matching import compare_catalog_lead
from kinship.graph import relationship_graph
from kinship.audit import audit_case
from kinship.catalog import list_archive_leads
from kinship.plan import make_search_plan
from kinship.profiles import REGISTRY, get_profile
from kinship.research import artifact_detail, case_summary, person_detail, search_case

MAX_BODY = 1_200_000  # Bounded for UTF-8 GEDCOM text inside JSON
MAX_SKIPPED = 32_000_000  # of a refused request
PROVIDER_FACTS = {  # status and scope as told to the page; sources in docs/ARCHIVE_PILOT.md
    "bnf": ("available_when_online", "General catalog of the French National Library: books, periodicals, maps and other "
                                     "published works, not civil or parish registers"),
    "loc": ("refused_this_program", "U.S. Library of Congress digitized holdings and collection metadata, not a global "
                                    "vital-record database; both live requests of December 2026 met a human check"),
}
PORTS_TO_TRY = 20  # after the wanted one, when the next free port may be used
STATIC = {"/": ("index.html", "text/html; charset=utf-8"),
          "/app.js": ("app.js", "application/javascript; charset=utf-8"),
          "/styles.css": ("styles.css", "text/css; charset=utf-8"),
          "/family.js": ("family.js", "application/javascript; charset=utf-8"),
          "/online.js": ("online.js", "application/javascript; charset=utf-8"),
          "/family.css": ("family.css", "text/css; charset=utf-8")}


class Workbench(ThreadingHTTPServer):
    daemon_threads = True
    # "Reuse" on Windows means that another program can take the same port without an error and receive the family
    # records meant for this page. There the port is asked for exclusively instead.
    allow_reuse_address = os.name != "nt"

    def __init__(self, address, model=None, archive_clients=None):
        super().__init__(address, WorkbenchHandler)
        self.model_client = model
        clients = [BnfCatalogSearch(), LibraryOfCongressSearch()] if archive_clients is None else archive_clients
        self.archive_clients = {client.provider_id: client for client in clients}

    def server_bind(self) -> None:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):  # Windows only
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class WorkbenchHandler(BaseHTTPRequestHandler):
    server_version = "KinshipWorkbench/0.4-preview"

    def log_message(self, fmt, *args):
        # Never log path queries, user content, payloads or model transcripts.
        return

    def _headers(self, content_type: str, status: int = 200) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; base-uri 'none'; object-src 'none'; form-action 'self'; frame-ancestors 'none'")
        self.end_headers()

    def _respond(self, value, status: int = 200) -> None:
        body = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self._headers("application/json; charset=utf-8", status)
        self.wfile.write(body)

    def _valid_host(self) -> bool:
        # Prevent DNS-rebinding access to locally held family records.
        host = self.headers.get("Host", "")
        return host.split(":", 1)[0].lower() in {"localhost", "127.0.0.1"}

    def _valid_origin(self) -> bool:
        origin = self.headers.get("Origin")
        if not origin:
            return True  # Non-browser clients cannot bypass the JSON content gate by using a form.
        url = urlsplit(origin)
        host = urlsplit("http://" + self.headers.get("Host", ""))
        return (url.scheme == "http" and url.hostname == host.hostname and
                url.port == host.port and url.username is None and url.password is None)

    def _refuse(self, message: str, status: int) -> None:
        """Answer without using the body, but read it first. If it stays unread, Windows resets the connection and
        the client gets a network error instead of this message."""
        try:
            left = min(int(self.headers.get("Content-Length", "0")), MAX_SKIPPED)
        except ValueError:
            left = 0
        while left > 0:
            part = self.rfile.read(min(left, 65536))
            if not part:
                break
            left -= len(part)
        self._respond({"error": message}, status)

    def do_GET(self):
        if not self._valid_host():
            return self._respond({"error": "Invalid Host header"}, 403)
        path = urlsplit(self.path).path
        if path in STATIC:
            filename, mime = STATIC[path]
            body = files("kinship").joinpath("static", filename).read_bytes()
            self._headers(mime)
            self.wfile.write(body)
            return
        if path == "/api/health":
            model = getattr(self.server, "model_client", None)
            return self._respond({"status": "ready", "local_only": True, "data_persisted": False,
                                  "agent_mode": "model-assisted" if model else "guided-offline",
                                  "remote_model": bool(model and model.is_remote)})
        if path == "/api/archive-providers":
            return self._respond({"providers": [{
                "id": client.provider_id, "name": client.provider_name, "status": PROVIDER_FACTS[client.provider_id][0],
                "collections": list(client.collections), "external_search": True,
                "personal_identification": False, "manual_review_required": True,
                "scope": PROVIDER_FACTS[client.provider_id][1],
            } for client in self.server.archive_clients.values()]})
        if path == "/api/regions":
            return self._respond({"regions": [{"code": p.code, "name": p.display_name,
                                                 "status": p.status, "sources": len(p.archives)}
                                                for p in REGISTRY.values()]})
        if path == "/api/demo":
            example = files("kinship").joinpath("static", "demo.json").read_text(encoding="utf-8")
            return self._respond({"case": json.loads(example), "label": "Synthetic test data only"})
        if path == "/api/sources":
            region = parse_qs(urlsplit(self.path).query).get("region", [None])[0]
            try:
                return self._respond({"sources": list_archive_leads(region), "searched": False})
            except ValueError as exc:
                return self._respond({"error": str(exc)}, 400)
        return self._respond({"error": "Not found"}, 404)

    def do_POST(self):
        if not self._valid_host() or not self._valid_origin():
            return self._refuse("Forbidden request origin", 403)
        if self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower() != "application/json":
            return self._refuse("Only application/json is accepted", 415)
        try:
            size = int(self.headers.get("Content-Length", "-1"))
        except ValueError:
            return self._respond({"error": "Invalid Content-Length"}, 400)
        if size < 0 or size > MAX_BODY:
            return self._refuse("Request too large or missing Content-Length", 413)
        try:
            payload = json.loads(self.rfile.read(size))
            if not isinstance(payload, dict):
                raise ValueError("JSON body must be an object")
            path = urlsplit(self.path).path
            if path == "/api/plan":
                result = make_search_plan(payload["region"], payload["name"], payload.get("variants"))
            elif path == "/api/audit":
                result = audit_case(payload["case"]).as_dict()
            elif path == "/api/search":
                result = search_case(payload["case"], payload["query"], kind=payload.get("kind", "all"))
            elif path == "/api/search-archives":
                provider_id = payload.get("provider_id")
                client = self.server.archive_clients.get(provider_id) if isinstance(provider_id, str) else None
                if client is None:
                    raise ArchiveSearchError("invalid_query", "This archive is not connected")
                result = client.search(
                    name=payload.get("name"), place=payload.get("place", ""),
                    start_year=payload.get("start_year"), end_year=payload.get("end_year"),
                    collection=payload.get("collection"), page=payload.get("page", 1),
                    consent=payload.get("consent") is True)
            elif path == "/api/compare-catalog-lead":
                case = payload["case"]
                person_id = payload["person_id"]
                record = payload["record"]
                if not isinstance(case, dict) or not isinstance(person_id, str) or not isinstance(record, dict):
                    raise ValueError("Case, person ID and catalog record are required")
                # Only compare metadata from the connected libraries, and
                # never claim an arbitrary link is an official catalog record.
                provider_id = record.get("provider_id")
                known = lead_identity(provider_id, record.get("record_url")) if isinstance(provider_id, str) else None
                if (known is None or known != (record.get("record_url"), record.get("source_id"))
                        or record.get("record_id") != known[0]):
                    raise ValueError("Only well-formed catalog leads of a connected library are supported")
                people = case.get("people")
                if not isinstance(people, list):
                    raise ValueError("Case people must be a list")
                matches = [person for person in people if isinstance(person, dict) and person.get("id") == person_id]
                if len(matches) != 1:
                    raise ValueError("Person must be present exactly once in the local case")
                claims = case.get("claims", [])
                artifacts = case.get("artifacts", [])
                if not isinstance(claims, list) or not isinstance(artifacts, list):
                    raise ValueError("Case claims and artifacts must be lists")
                claim_ids = {art_id for claim in claims if isinstance(claim, dict)
                             and person_id in (claim.get("subject_id"), claim.get("object_id"))
                             for art_id in (claim.get("artifact_ids") if isinstance(claim.get("artifact_ids"), list) else [])}
                groups = [art.get("independence_group") for art in artifacts
                          if isinstance(art, dict) and art.get("id") in claim_ids
                          and isinstance(art.get("independence_group"), str)]
                result = compare_catalog_lead(matches[0], record, cited_source_groups=groups)
            elif path == "/api/graph":
                result = relationship_graph(payload["case"])
            elif path == "/api/import-gedcom":
                case = import_gedcom(payload["gedcom"], case_id=payload.get("case_id", "local-gedcom"),
                                     question=payload.get("question", "Review imported family claims"),
                                     region=payload.get("region", "vietnam"))
                result = {"case": case, "notice": "Private, user-supplied GEDCOM; family links remain hypotheses"}
            elif path == "/api/person":
                result = person_detail(payload["case"], payload["person_id"])
            elif path == "/api/artifact":
                result = artifact_detail(payload["case"], payload["artifact_id"])
            elif path == "/api/case-summary":
                result = case_summary(payload["case"])
            elif path == "/api/agent":
                agent = ResearchAgent(payload["case"], payload["region"])
                result = agent.run(payload["question"], model=getattr(self.server, "model_client", None),
                                   remote_consent=payload.get("remote_consent") is True)
            else:
                return self._respond({"error": "Not found"}, 404)
            return self._respond(result)
        except ArchiveSearchError as exc:
            return self._respond(exc.as_dict(), exc.http_status)
        except (ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
            return self._respond({"error": str(exc)[:300]}, 400)
        except Exception:
            # Do not expose local file paths, model keys or user records in error messages.
            return self._respond({"error": "Request failed without saving or publishing data"}, 500)


def open_workbench(port: int, *, model=None, next_free_port: bool = False) -> Workbench:
    """The workbench on this port or, if allowed and the port is taken, on the next free one."""
    last = min(port + PORTS_TO_TRY, 65535) if next_free_port and port else port
    for number in range(port, last):
        try:
            return Workbench(("127.0.0.1", number), model=model)
        except OSError:
            continue
    return Workbench(("127.0.0.1", last), model=model)


def serve(port: int = 8765, *, model: str | None = None,
          endpoint: str = "http://127.0.0.1:11434/v1/chat/completions",
          allow_remote: bool = False, open_browser: bool = False, next_free_port: bool = False) -> None:
    if not isinstance(port, int) or not (0 <= port <= 65535):
        raise ValueError("Port must be between 0 and 65535")
    client = OpenAICompatibleClient(model, endpoint, allow_remote=allow_remote) if model else None
    with open_workbench(port, model=client, next_free_port=next_free_port) as server:
        if port and server.server_port != port:
            print(f"Port {port} is used by another program, so the workbench uses {server.server_port}.", flush=True)
        url = f"http://127.0.0.1:{server.server_port}"
        print(f"Local-only workbench: {url}", flush=True)
        if open_browser:
            import webbrowser
            webbrowser.open_new_tab(url)
        server.serve_forever(poll_interval=0.25)