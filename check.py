#!/usr/bin/env python3
"""Checks an SEO Engine connector the way SEO Engine will use it. Needs Python 3.10 or newer and nothing else.

    python check.py https://example.com/api/seo-engine
    python check.py https://example.com/api/seo-engine --write 12

The token comes from SEO_ENGINE_TOKEN, or you are asked for it. The first form only reads. The second also changes page 12,
checks what happened and puts the page back: use a draft or a page nobody will miss for a few seconds.

FAIL means SEO Engine would not work, or would lose somebody's text. NOTE means it works, but could be better.
"""

import argparse
import getpass
import html
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

STATUSES = {"publish", "draft", "pending", "private", "future"}
CAPABILITIES = {"create_posts", "images", "field_images", "media", "terms_write", "summary", "focus_keyphrase", "publish_at",
                "indexnow", "not_found", "redirects", "revisions"}
# quotes, backslashes, an ampersand and an emoji: what a careless connector damages
TRICKY = "Connector check \"double\" 'single' C:\\new\\table & more \u2615"


class Stop(Exception):
    """Nothing after this can be checked."""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class Answer:
    def __init__(self, status, headers, raw):
        self.status, self.headers, self.raw = status, headers, raw
        try:
            self.json, self.is_json = json.loads(raw), True
        except ValueError:
            self.json, self.is_json = None, False

    @property
    def said(self) -> str:
        message = self.json.get("message") if isinstance(self.json, dict) else None
        return f"HTTP {self.status}: {message or self.raw[:120].decode('utf-8', 'replace')}"


class Checker:
    def __init__(self, address: str, token: str, secret: str = "", out=print):
        self.address, self.token, self.secret, self.out = address.rstrip("/"), token, secret, out
        self.failed, self.noted, self.passed = [], [], 0
        self.open = urllib.request.build_opener(NoRedirect).open

    # ---- talking to the connector
    def call(self, method: str, path: str, query: dict = None, body=None, token: str = None) -> Answer:
        url = self.address + path + ("?" + urllib.parse.urlencode(query) if query else "")
        headers = {"User-Agent": "SEOEngine/0.3 (+https://seoexpert.id/) connector-check", "Accept": "application/json"}
        token = self.token if token is None else token
        if token:
            headers["X-SEO-Engine-Token"] = token
        if self.secret:
            headers["x-seo-engine"] = self.secret
        data = None
        if body is not None:
            data, headers["Content-Type"] = json.dumps(body).encode(), "application/json"
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self.open(request, timeout=60 if path == "/site" else 120) as r:
                return Answer(r.status, r.headers, r.read())
        except urllib.error.HTTPError as e:
            if e.code in (301, 302, 303, 307, 308):
                raise Stop(f"{method} {path} answered with a redirect to {e.headers.get('Location')}. Writes don't survive one: use the final address.") from None
            return Answer(e.code, e.headers, e.read())
        except (OSError, ValueError) as e:
            raise Stop(f"{method} {path} could not be read: {getattr(e, 'reason', e)}") from None

    def read(self, path: str, query: dict = None) -> Answer:
        a = self.call("GET", path, query)
        if a.status != 200:
            raise Stop(f"GET {path} answered {a.said}")
        if not a.is_json:
            raise Stop(f"GET {path} answered something that isn't JSON (a firewall or a cache?): {a.raw[:120]!r}")
        return a

    # ---- reporting
    def ok(self, good, what: str, why: str = "") -> bool:
        if good:
            self.passed += 1
            self.out(f"  ok    {what}")
        else:
            self.failed.append(what)
            self.out(f"  FAIL  {what}" + (f"\n        {why}" if why else ""))
        return bool(good)

    def note(self, good, what: str, why: str = "") -> None:
        if good:
            self.passed += 1
            self.out(f"  ok    {what}")
        else:
            self.noted.append(what)
            self.out(f"  NOTE  {what}" + (f"\n        {why}" if why else ""))

    def each(self, pages: list, what: str, good, report=None) -> None:
        bad = [p.get("id") for p in pages if not good(p)]
        (report or self.ok)(not bad, what, "Not so on " + ", ".join(f"page {i}" for i in bad[:5]) + (f" and {len(bad) - 5} more" if len(bad) > 5 else ""))

    # ---- the checks
    def run(self, write=None) -> bool:
        try:
            self.out("The address and the token")
            self.access()
            self.out("GET /site")
            self.site()
            self.out("GET /posts")
            self.listing()
            self.out("GET /posts/{id}")
            self.one_page()
            if write is not None:
                self.out(f"POST /posts/{write}")
                if self.failed:
                    raise Stop("Nothing was written: the checks above have to pass first.")
                self.writing(write)
        except Stop as stop:
            self.ok(False, str(stop))
        self.out(f"\n{self.passed} passed, {len(self.failed)} failed, {len(self.noted)} to look at.")
        return not self.failed

    def access(self) -> None:
        self.note(self.address.startswith("https://"), "The address uses https", "The token travels in a header, readable by anybody on the way.")
        self.read("/site")  # a wrong address or token is one clear failure, not six
        for name, token in (("no token", ""), ("a wrong token", self.token[:-1] + ("a" if self.token[-1:] != "a" else "b"))):
            for method, path, body in (("GET", "/site", None), ("GET", "/posts", None), ("POST", "/posts/1", {})):
                a = self.call(method, path, body=body, token=token)
                self.ok(a.status in (401, 403), f"{method} {path} with {name} is refused", f"It answered HTTP {a.status}. It must be 401, or anybody can use the connector.")
        self.note(isinstance(a.json, dict) and isinstance(a.json.get("message"), str), "The refusal carries a message", 'SEO Engine shows it to the person: {"message": "Invalid site token."}')

    def site(self) -> None:
        site = self.read("/site").json
        part = lambda name: site.get(name) if isinstance(site, dict) and isinstance(site.get(name), dict) else {}
        connector = part("connector")
        self.ok(isinstance(connector.get("version"), str) and connector["version"], "connector.version is a text")
        self.ok(connector.get("platform") == "custom", 'connector.platform is "custom"', f"It is {connector.get('platform')!r}.")
        capabilities = connector.get("capabilities")
        if self.ok(isinstance(capabilities, dict), "connector.capabilities is an object", "Send {} when you support none. An empty PHP array becomes []: cast it to an object."):
            odd = sorted(set(capabilities) - CAPABILITIES)
            self.note(not odd, "Every capability is one SEO Engine knows", f"Not known: {', '.join(odd)}")
            self.ok(all(isinstance(v, bool) for k, v in capabilities.items() if k != "revisions"), "Every capability is true or false")
        self.ok(part("seo_plugin").get("slug") == "custom", 'seo_plugin.slug is "custom"', "Without it SEO titles are not read as plain text.")
        types = site.get("post_types") if isinstance(site, dict) else None
        self.types = [t.get("slug") for t in types if isinstance(t, dict)] if isinstance(types, list) else []
        if not self.ok(self.types and all(isinstance(t, str) and t and "," not in t for t in self.types), "post_types names at least one page type"):
            raise Stop("Without page types there is nothing more to check.")
        self.declared = {t: {} for t in self.types}
        groups = site.get("field_groups") or []
        good = isinstance(groups, list)
        for group in groups if good else []:
            try:
                rules = [r for either in group["location"] for r in either if r["param"] == "post_type" and r["operator"] == "=="]
                good = good and bool(rules) and all(r["value"] in self.types for r in rules)
                for field in group["fields"]:
                    good = good and isinstance(field["name"], str) and bool(field["name"])
                    for rule in rules:
                        self.declared.get(rule["value"], {})[field["name"]] = field
            except (KeyError, TypeError):
                good = False
        self.ok(good, "field_groups attaches every custom field to a page type", 'Each group needs a location like [[{"param": "post_type", "operator": "==", "value": "page"}]], and each field a name.')

    def walk(self, fields: str, size: int, **more) -> list:
        """Every item of a list, read page by page as SEO Engine does."""
        items, page = [], 1
        while True:
            a = self.read("/posts", {"fields": fields, "type": ",".join(self.types), "page": page, "per_page": size, **more})
            if not isinstance(a.json, list):
                raise Stop(f"GET /posts?fields={fields} must answer with a list.")
            items += a.json
            header = a.headers.get("X-Total-Pages") or a.headers.get("X-WP-TotalPages")
            if header is None:
                self.headerless = True
            elif not header.isdigit():
                raise Stop(f"X-Total-Pages must be a number, not {header!r}.")
            if page >= int(header or 1) or not a.json:
                return items
            page += 1

    def listing(self) -> None:
        self.headerless = False
        self.pages = pages = self.walk("full", 50)
        if not self.ok(pages and all(isinstance(p, dict) for p in pages), "fields=full lists page documents", "It listed no pages. Add one, or there is nothing to check."):
            raise Stop("Without a page there is nothing more to check.")
        self.note(not self.headerless, "The X-Total-Pages header is sent", "Without it SEO Engine reads the first page of the list only.")
        if not self.ok(all(type(p.get("id")) is int and p["id"] > 0 for p in pages), "Every id is a whole number above 0", "Text ids need a number of their own that never changes."):
            raise Stop("The other checks need those ids.")
        ids = [p.get("id") for p in pages]
        self.ok(len(set(map(str, ids))) == len(ids), "No id is listed twice")
        nested = lambda p, *path: nested(p.get(path[0]), *path[1:]) if path and isinstance(p, dict) else (None if path else p)
        is_text = lambda *path: lambda p: isinstance(nested(p, *path), str)
        self.each(pages, "Every type is one that /site names", lambda p: p.get("type") in self.types)
        self.each(pages, "Every status is a known one", lambda p: p.get("status", "publish") in STATUSES)
        self.each(pages, "Every page has a title", is_text("title"))
        self.each(pages, "Every page has its body in content.raw", is_text("content", "raw"))
        self.each(pages, "Every page has a content_hash", lambda p: isinstance(p.get("content_hash"), str) and p["content_hash"])
        self.ok(len({p.get("content_hash") for p in pages}) > 1 or len(pages) == 1, "content_hash differs from page to page", "It has to change with the page, or edits made on your site go unseen.")
        self.each(pages, "Every page has seo.title and seo.description", lambda p: is_text("seo", "title")(p) and is_text("seo", "description")(p))
        self.each(pages, "Dates are ISO 8601 or null", lambda p: all(p.get(k) is None or moment(p[k]) for k in ("date_gmt", "modified_gmt")))
        self.each(pages, "Every page has seo.raw, what is stored", lambda p: is_text("seo", "raw", "title")(p) and is_text("seo", "raw", "description")(p), self.note)
        self.each(pages, "Every page has content.rendered, what readers see", is_text("content", "rendered"), self.note)
        self.each(pages, "Every page has a modified_gmt", lambda p: p.get("modified_gmt"), self.note)
        self.each(pages, "Every published page has its public url", lambda p: p.get("status", "publish") != "publish" or str(p.get("url")).startswith(("http://", "https://")), self.note)
        self.each(pages, "Titles are plain text, without codes like &amp;", lambda p: html.unescape(str(p.get("title"))) == p.get("title"), self.note)
        self.each(pages, "Every custom field on a page is one that /site declares", lambda p: isinstance(p.get("fields") or {}, dict) and set(p.get("fields") or {}) <= set(self.declared.get(p.get("type"), {})), self.note)

        listed = self.walk("ids", 100)
        self.ok(all(type(i) is int for i in listed), "fields=ids lists whole numbers")
        missing, extra = sorted(set(ids) - set(listed)), sorted(set(listed) - set(ids))
        self.ok(not missing and not extra, "fields=ids lists the same pages as fields=full",
                (f"Missing from ids: {missing[:5]}. SEO Engine would mark them deleted. " if missing else "") + (f"Only in ids: {extra[:5]}." if extra else ""))
        if 1 < len(ids) <= 100:
            half = self.walk("ids", (len(ids) + 1) // 2)
            self.ok(sorted(half) == sorted(ids), "Smaller list pages add up to the whole list", f"Read in two parts, the list has {len(half)} entries for {len(ids)} pages. Check page, per_page and X-Total-Pages.")
        if len(self.types) > 1:
            first = self.types[0]
            only = self.read("/posts", {"fields": "ids", "type": first, "page": 1, "per_page": 100}).json
            wrong = [p["id"] for p in pages if p.get("type") != first and p["id"] in only]
            self.ok(not wrong, "type limits the list to the types asked for", f"type={first} also listed {wrong[:5]}.")
        self.incremental()

    def incremental(self) -> None:
        dated = [p for p in self.pages if p.get("modified_gmt") and moment(p["modified_gmt"])]
        self.filters = False
        if not dated:
            return
        newest = max(dated, key=lambda p: moment(p["modified_gmt"]))
        found = self.walk("ids", 100, modified_after=moment(newest["modified_gmt"]).isoformat())
        self.ok(newest["id"] in found, "modified_after includes a page changed at that very moment", f"Page {newest['id']} is missing: compare with >=, in UTC.")
        self.filters = not self.walk("ids", 100, modified_after="2100-01-01T00:00:00+00:00")
        self.note(self.filters, "modified_after leaves out older pages", "It is ignored. That works, but every sync reads the whole site.")
        for name, query in (("an unknown type", {"type": "no-such-type"}), *((("a date that isn't one", {"type": self.types[0], "modified_after": "not-a-date"}),) if self.filters else ())):
            a = self.call("GET", "/posts", {"fields": "ids", "page": 1, "per_page": 1, **query})
            self.note(a.status == 400, f"{name[0].upper() + name[1:]} is refused with 400", f"It answered HTTP {a.status}.")

    def one_page(self) -> None:
        listed = self.pages[0]
        page = self.get(listed["id"])
        self.ok(page.get("id") == listed["id"] and page.get("content") == listed.get("content"), "One page is the same document as in the list")
        self.ok(page.get("content_hash") == self.get(listed["id"]).get("content_hash") == listed.get("content_hash"), "content_hash stays the same while the page does",
                "It changed between two reads, so every write would look out of date. Hash what is stored, never what is rendered.")
        gone = self.call("GET", f"/posts/{max(p['id'] for p in self.pages) + 1000003}")
        self.ok(gone.status == 404, "A page that doesn't exist answers 404", f"It answered HTTP {gone.status}.")

    def get(self, page_id: int) -> dict:
        page = self.read(f"/posts/{page_id}").json
        if not isinstance(page, dict):
            raise Stop(f"GET /posts/{page_id} must answer with a page document.")
        return page

    # ---- writing, on one page only, put back at the end
    def writing(self, page_id: int) -> None:
        path, started = f"/posts/{page_id}", datetime.now(timezone.utc)
        old = self.get(page_id)
        stored = (old.get("seo") or {}).get("raw") or old.get("seo") or {}
        restore = {"title": old["title"], "content": old["content"]["raw"], "excerpt": old.get("excerpt") or "",
                   "seo": {k: stored.get(k) or "" for k in ("title", "description")}}
        field = next((n for n, f in self.declared.get(old.get("type"), {}).items()
                      if f.get("type") in ("text", "textarea") and not n.endswith("_json") and int(f.get("maxlength") or 999) >= len(TRICKY)
                      and isinstance(((old.get("fields") or {}).get(n) or {}).get("value"), str)), None)
        if field:
            restore["fields"] = {field: old["fields"][field]["value"]}
        backup = Path(f"connector-check-page-{page_id}.json").resolve()
        backup.write_text(json.dumps(old, indent=2, ensure_ascii=False), "utf-8")
        self.out(f"        Page {page_id} is {old['title']!r} ({old.get('status')}). A copy is in {backup} until it is back as it was.")
        try:
            self.refusals(path, old, page_id)
            self.changes(path, old, page_id, field, started)
        finally:
            a = self.call("POST", path, body=restore)
            left = [k for k, v in restore.items() if self.values(self.get(page_id), restore)[k] != v] if a.status == 200 else list(restore)
            if self.ok(not left, "The page is back as it was", f"Not restored: {', '.join(left)} ({a.said if a.status != 200 else 'the text came back different'}). The original is in {backup}"):
                backup.unlink()

    @staticmethod
    def values(page: dict, like: dict) -> dict:
        """The page's values for the keys of a change, in the change's own shape."""
        seo, fields = page.get("seo") or {}, page.get("fields") or {}
        found = {"title": page.get("title"), "content": (page.get("content") or {}).get("raw"), "excerpt": page.get("excerpt") or ""}
        found["seo"] = {k: (seo.get("raw") or seo).get(k) for k in like.get("seo", {})}
        found["fields"] = {k: (fields.get(k) or {}).get("value") for k in like.get("fields", {})}
        return {k: found[k] for k in like}

    def refusals(self, path: str, old: dict, page_id: int) -> None:
        title = {"title": "Connector check: this must never be saved"}
        watched = {**title, "content": "", "excerpt": "", "seo": {"title": "", "description": ""}}
        for what, body, statuses, token in (
                ("A change with a wrong token", title, (401, 403), "wrong-token"),
                ("A change with a key it doesn't know", {**title, "no_such_key": "x"}, (400,), None),
                ("A change with a custom field that doesn't exist", {**title, "fields": {"no_such_field": "x"}}, (400,), None),
                ("A change with a value of the wrong kind", {**title, "excerpt": {"not": "text"}}, (400,), None),
                ("A change based on an older page (expected_hash)", {**title, "expected_hash": "0" * 64}, (409,), None)):
            a = self.call("POST", path, body=body, token=token)
            wanted = " or ".join(map(str, statuses))
            self.ok(a.status in statuses, f"{what} is refused with {wanted}", f"It answered HTTP {a.status}.")
            self.ok(self.values(self.get(page_id), watched) == self.values(old, watched), "  and nothing was saved", "Check the whole change first, then save.")
        a = self.call("POST", path, body={})
        self.note(a.status == 400, "An empty change is refused with 400", f"It answered HTTP {a.status}.")

    def changes(self, path: str, old: dict, page_id: int, field, started: datetime) -> None:
        change = {"title": TRICKY, "content": old["content"]["raw"] + f"\n<p>{html.escape(TRICKY, quote=False)}</p>", "excerpt": TRICKY,
                  "seo": {"title": TRICKY, "description": TRICKY}, **({"fields": {field: TRICKY}} if field else {})}
        a = self.call("POST", path, body={**change, "expected_hash": old["content_hash"]})
        if not self.ok(a.status == 200 and isinstance(a.json, dict), "An approved change is accepted", f"It answered {a.said}"):
            return
        now = self.get(page_id)
        differs = [k for k, v in change.items() if self.values(now, change)[k] != v]
        self.ok(not differs, "The page holds the change right away, letter for letter", f"Different: {', '.join(differs)}. Quotes, backslashes, & and emoji must come back exactly as sent.")
        self.ok(all(now.get(k) == old.get(k) for k in ("id", "type", "status", "slug", "url", "date_gmt")), "Status, address and publish date stayed the same")
        self.ok(now.get("content_hash") != old["content_hash"], "content_hash changed with the page")
        after, before = a.json.get("after"), a.json.get("before")
        self.ok(isinstance(after, dict) and after.get("content_hash") == now.get("content_hash"), "The answer carries the page after the change", "SEO Engine keeps `after` as its copy of the page.")
        self.note(isinstance(before, dict) and before.get("content_hash") == old["content_hash"], "The answer carries the page before the change", "Without `before`, a rewrite can't be undone from SEO Engine.")
        self.note(isinstance(a.json.get("changed"), list) and set(a.json["changed"]) >= set(change), "The answer lists what changed")
        if self.filters:
            since = (started - timedelta(minutes=10)).isoformat(timespec="seconds")
            self.ok(page_id in self.walk("ids", 100, modified_after=since), "The next sync will find the change", "modified_after misses it: move modified_gmt with every write, and check the server's clock.")

        a = self.call("POST", path, body=change)
        self.ok(a.status == 200 and self.values(self.get(page_id), change) == change, "The same change sent twice does no harm", f"It answered {a.said}" if a.status != 200 else "")
        a = self.call("POST", path, body={"title": "Connector check: too late", "expected_hash": old["content_hash"]})
        self.ok(a.status == 409 and self.get(page_id).get("title") == TRICKY, "A change based on the page as it was before is refused with 409", f"It answered HTTP {a.status}.")

        a = self.call("POST", path, body={"seo": {"title": "", "description": ""}})
        now = self.get(page_id)
        rest = {k: v for k, v in change.items() if k != "seo"}
        self.ok(a.status == 200 and self.values(now, rest) == rest, "What a change doesn't mention stays as it is")
        raw = (now.get("seo") or {}).get("raw")
        if raw:
            self.ok(not raw.get("title") and not raw.get("description"), "An empty SEO title or description clears the stored one", "That is how a page goes back to your site's own default.")
        self.note(now["seo"].get("title"), "Without a stored SEO title, seo.title still says what the page shows")


def moment(text):
    """An ISO 8601 date as a moment in UTC, or None."""
    try:
        found = datetime.fromisoformat(re.sub(r"\.\d+", "", text).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return found if found.tzinfo else found.replace(tzinfo=timezone.utc)


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Checks an SEO Engine connector.")
    parser.add_argument("address", help="the connector address, for example https://example.com/api/seo-engine")
    parser.add_argument("--write", type=int, metavar="ID", help="also change this page and put it back")
    args = parser.parse_args()
    if not args.address.startswith(("http://", "https://")):
        parser.error("the address starts with https://")
    token = os.environ.get("SEO_ENGINE_TOKEN") or getpass.getpass("Site token: ")
    if not token:
        parser.error("a token is needed")
    return 0 if Checker(args.address, token, os.environ.get("SEO_ENGINE_SECRET", "")).run(args.write) else 1


if __name__ == "__main__":
    sys.exit(main())
