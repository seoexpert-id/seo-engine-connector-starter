"""A small SEO Engine connector for Python 3.10 or newer, without packages.

    SEO_ENGINE_TOKEN=<a long random string> python connector.py

It keeps its pages in a JSON file so that you can try it. To use it on your own site, change load() and save() to read
and write your own pages. Everything below them is what SEO Engine expects.
"""

import hashlib
import hmac
import json
import os
import re
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

HERE = Path(__file__).resolve().parent
TOKEN = os.environ.get("SEO_ENGINE_TOKEN", "")
PORT = int(os.environ.get("PORT", "8787"))
STORE = Path(os.environ.get("CONTENT_FILE") or HERE / "my-content.json")
SAMPLE = HERE.parent / "content.json"

# ---- your site: change this part -------------------------------------------------------------------------------------
FIELDS = {"guide": {"hero_subtitle": "Hero subtitle"}, "page": {}}  # page type -> its editable custom fields


def load() -> dict:
    return json.loads((STORE if STORE.exists() else SAMPLE).read_text("utf-8"))


def save(data: dict) -> None:
    aside = STORE.with_name(STORE.name + ".tmp")  # write aside, then swap: a crash never leaves half a file
    aside.write_text(json.dumps(data, indent=2, ensure_ascii=False), "utf-8")
    os.replace(aside, STORE)
# ----------------------------------------------------------------------------------------------------------------------


LOCK = threading.Lock()  # one write at a time


class Refused(Exception):
    def __init__(self, status: int, message: str, code: str = "refused"):
        super().__init__(message)
        self.status, self.message, self.code = status, message, code


def when(text: str) -> datetime:
    moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def document(page: dict, site: dict) -> dict:
    """One page in the shape SEO Engine reads."""
    url = site["home_url"] + page["slug"] + "/"
    stored = [page[k] for k in ("title", "body", "excerpt", "slug", "status", "seo_title", "seo_description", "fields")]
    return {
        "id": page["id"], "type": page["type"], "status": page["status"], "slug": page["slug"], "url": url,
        "title": page["title"], "date_gmt": page["created"], "modified_gmt": page["modified"], "excerpt": page["excerpt"],
        "content": {"raw": page["body"], "rendered": page["body"], "word_count": len(re.sub(r"<[^>]*>", " ", page["body"]).split())},
        "seo": {
            "title": page["seo_title"] or f"{page['title']} | {site['name']}",  # what the page shows
            "description": page["seo_description"] or page["excerpt"],
            "canonical": url,
            "noindex": False,
            "raw": {"title": page["seo_title"], "description": page["seo_description"]},  # what is stored: empty means "the site's default"
        },
        "fields": {name: {"key": f"field_{name}", "label": label, "type": "text", "value": page["fields"].get(name, "")}
                   for name, label in FIELDS[page["type"]].items()},
        "field_groups": [f"group_{page['type']}"] if FIELDS[page["type"]] else [],
        "content_hash": hashlib.sha256(json.dumps(stored, sort_keys=True).encode()).hexdigest(),
    }


def discovery(data: dict) -> dict:
    return {
        "connector": {"version": "1.0.0", "platform": "custom", "capabilities": {}},  # list a capability as true once you support it
        "site": data["site"],
        "seo_plugin": {"slug": "custom"},
        "custom_fields": {"slug": "custom"},
        "post_types": [{"slug": slug} for slug in FIELDS],
        "field_groups": [{
            "key": f"group_{slug}", "title": slug, "active": True,
            "location": [[{"param": "post_type", "operator": "==", "value": slug}]],
            "fields": [{"key": f"field_{name}", "name": name, "label": label, "type": "text"} for name, label in fields.items()],
        } for slug, fields in FIELDS.items() if fields],
    }


def number(query: dict, name: str, default: int) -> int:
    try:
        return max(1, int(query.get(name, default)))
    except ValueError:
        return default


def listing(data: dict, query: dict):
    types = query["type"].split(",") if query.get("type") else list(FIELDS)
    for slug in types:
        if slug not in FIELDS:
            raise Refused(400, f'There is no page type "{slug}".')
    pages = [p for p in data["pages"] if p["type"] in types]
    if query.get("modified_after"):
        try:
            after = when(query["modified_after"])
        except ValueError:
            raise Refused(400, "modified_after is not a date.") from None
        pages = [p for p in pages if when(p["modified"]) >= after]
    size = min(100, number(query, "per_page", 50))
    start = (number(query, "page", 1) - 1) * size
    shown = pages[start:start + size]
    body = [p["id"] for p in shown] if query.get("fields") == "ids" else [document(p, data["site"]) for p in shown]
    return body, {"X-Total-Pages": str(max(1, -(-len(pages) // size)))}


def text(name: str, value) -> str:
    if not isinstance(value, str):
        raise Refused(400, f"{name} must be text.")
    return value


def group(name: str, value) -> dict:
    if not isinstance(value, dict):
        raise Refused(400, f"{name} must be an object.")
    return value


def write(data: dict, page: dict, change) -> dict:
    """Writes an approved change. Everything is checked before anything is stored, so a refused write changes nothing."""
    before = document(page, data["site"])
    parts = dict(group("The body", change))
    expected = parts.pop("expected_hash", None)
    if expected is not None and expected != before["content_hash"]:
        raise Refused(409, "This page changed after it was last synced. Sync the site and propose again.", "sec_stale")
    if not parts:
        raise Refused(400, "There is nothing to change.")
    after = {**page, "fields": dict(page["fields"])}
    for key, value in parts.items():
        if key == "title":
            after["title"] = text(key, value)
            if not value.strip():
                raise Refused(400, "title cannot be empty.")
        elif key == "content":
            after["body"] = text(key, value)
        elif key == "excerpt":
            after["excerpt"] = text(key, value)
        elif key == "seo":
            for name, v in group(key, value).items():
                if name not in ("title", "description"):
                    raise Refused(400, f"This connector does not store seo.{name}.")
                after[f"seo_{name}"] = text(f"seo.{name}", v)
        elif key == "fields":
            for name, v in group(key, value).items():
                if name not in FIELDS[page["type"]]:
                    raise Refused(400, f'There is no field "{name}" on a {page["type"]}.')
                after["fields"][name] = text(name, v)
        else:
            raise Refused(400, f'This connector does not accept "{key}".')
    after["modified"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    data["pages"][data["pages"].index(page)] = after
    save(data)
    return {"changed": list(parts), "revision_id": None, "before": before, "after": document(after, data["site"])}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def body(self):
        size = int(self.headers.get("Content-Length") or 0)
        if not 0 <= size <= 5_000_000:
            self.close_connection = True
            raise Refused(413, "That change is too large.")
        return self.rfile.read(size)

    def answer(self, sent: bytes):
        given = self.headers.get("X-SEO-Engine-Token") or ""
        if not hmac.compare_digest(hashlib.sha256(given.encode()).digest(), hashlib.sha256(TOKEN.encode()).digest()):
            raise Refused(401, "Invalid site token.")
        url = urlsplit(self.path)
        found = re.search(r"/(site|posts)(?:/(\d+))?/?$", url.path)
        route, page_id = found.groups() if found else (None, None)
        if self.command == "GET" and route == "site" and not page_id:
            return discovery(load()), {}
        if self.command == "GET" and route == "posts" and not page_id:
            return listing(load(), {k: v[-1] for k, v in parse_qs(url.query).items()})
        if route == "posts" and page_id:
            with LOCK:
                data = load()
                page = next((p for p in data["pages"] if p["id"] == int(page_id)), None)
                if page is None:
                    raise Refused(404, "This page no longer exists.", "sec_not_found")
                if self.command == "GET":
                    return document(page, data["site"]), {}
                try:
                    change = json.loads(sent)
                except ValueError:
                    raise Refused(400, "The body is not JSON.") from None
                return write(data, page, change), {}
        raise Refused(404, "This connector has no such route.", "no_route")

    def handle_request_line(self):
        status, headers = 200, {}
        try:
            body, headers = self.answer(self.body())
        except Refused as refused:
            status, body = refused.status, {"code": refused.code, "message": refused.message}
        except Exception as error:  # the person sees a plain message, the log says why
            self.log_error("%r", error)
            status, body = 500, {"code": "error", "message": "The connector failed. Its log says why."}
        out = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        for name, value in {"Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store",
                            "Content-Length": str(len(out)), **headers}.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(out)

    do_GET = do_POST = handle_request_line

    def log_message(self, *args):
        pass  # no line per request


if __name__ == "__main__":
    if len(TOKEN) < 32:
        raise SystemExit("Set SEO_ENGINE_TOKEN to a random string of at least 32 characters.")
    print(f"Connector address: http://127.0.0.1:{PORT}/api/seo-engine", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
