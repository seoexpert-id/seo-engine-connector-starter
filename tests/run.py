"""Runs check.py against the three samples, and against connectors broken on purpose: each fault must be caught.

    python tests/run.py            all three samples
    python tests/run.py python     one of them
"""

import contextlib
import hashlib
import importlib.util
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOKEN = secrets.token_hex(24)
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT))
import check  # noqa: E402


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def checked(address: str, write=1):
    lines = []
    checker = check.Checker(address, TOKEN, out=lines.append)
    checker.run(write)
    return checker, "\n".join(lines)


def sample(name: str, folder: Path) -> list:
    port, store = free_port(), folder / f"{name}.json"
    command = {"php": ["php", "-S", f"127.0.0.1:{port}", str(ROOT / "samples/php/connector.php")],
               "node": ["node", str(ROOT / "samples/node/connector.mjs")],
               "python": [sys.executable, "-B", str(ROOT / "samples/python/connector.py")]}[name]
    command[0] = shutil.which(command[0]) or command[0]
    log = open(folder / f"{name}.log", "wb")
    server = subprocess.Popen(command, env={**os.environ, "SEO_ENGINE_TOKEN": TOKEN, "PORT": str(port), "CONTENT_FILE": str(store)}, stdout=log, stderr=log)
    problems = []
    try:
        for _ in range(100):
            with contextlib.suppress(OSError):
                socket.create_connection(("127.0.0.1", port), 1).close()
                break
            time.sleep(0.1)
        for page_id in (1, 3, 4):  # with a custom field, without one, a draft
            checker, text = checked(f"http://127.0.0.1:{port}/api/seo-engine", page_id)
            # http instead of https is the one note a local sample earns
            if checker.failed or checker.noted != ["The address uses https"]:
                problems.append(f"{name}, page {page_id}:\n{text}")
        now = {p["id"]: p for p in json.loads(store.read_text("utf-8"))["pages"]}
        for page in json.loads((ROOT / "samples/content.json").read_text("utf-8"))["pages"]:
            kept = {**now[page["id"]], "modified": page["modified"]}
            if {**kept, "fields": dict(kept["fields"] or {})} != page:
                problems.append(f"{name}: page {page['id']} is not as it was")
    finally:
        server.terminate()
        server.wait(10)
        log.close()
    print(f"{name}: {'ok' if not problems else 'FAILED'}")
    return problems


def broken(folder: Path) -> list:
    """The Python sample with one fault at a time. The check named next to it has to fail."""
    spec = importlib.util.spec_from_file_location("connector", ROOT / "samples/python/connector.py")
    c = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(c)
    c.TOKEN, c.log_error = TOKEN, None
    real = {name: getattr(c, name) for name in ("document", "discovery", "listing", "write", "save", "TOKEN")}
    state = {"reads": 0}

    def edit(name, change):
        """The real function, with its answer changed."""
        return {name: lambda *a: change(real[name](*a), *a)}

    def put(target, value, *path):
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = value
        return target

    def doc(value, *path):
        return edit("document", lambda d, *a: (put(d, value(d) if callable(value) else value, *path), d)[1])

    def site(value, *path):
        return edit("discovery", lambda d, *a: (put(d, value, *path), d)[1])

    def loose(data, page, change):  # saves the part it knows, then complains
        if "title" in change:
            page["title"] = change["title"]
            c.save(data)
        return real["write"](data, page, change)

    def careless(data, page, change):  # ignores what it doesn't know
        change = {k: v for k, v in change.items() if k in ("title", "content", "excerpt", "seo", "fields", "expected_hash")}
        change["fields"] = {k: v for k, v in change.get("fields", {}).items() if k == "hero_subtitle"}
        return real["write"](data, page, change)

    def rereads(d, *a):
        state["reads"] += 1
        return {**d, "content_hash": d["content_hash"] + str(state["reads"])}

    def stripped(value):
        return {k: stripped(v) for k, v in value.items()} if isinstance(value, dict) else value.replace("\\", "") if isinstance(value, str) else value

    def moved(data, page, change):
        out = real["write"](data, page, change)
        next(p for p in data["pages"] if p["id"] == page["id"])["status"] = "draft"
        c.save(data)
        return out

    def undated(data, page, change):
        out = real["write"](data, page, change)
        next(p for p in data["pages"] if p["id"] == page["id"])["modified"] = page["modified"]
        c.save(data)
        return out

    faults = [
        ("no token needed", {"TOKEN": ""}, "GET /site with no token is refused"),
        ("platform", site("wordpress", "connector", "platform"), 'connector.platform is "custom"'),
        ("capabilities as a list", site([], "connector", "capabilities"), "connector.capabilities is an object"),
        ("no page types", site([], "post_types"), "post_types names at least one page type"),
        ("a field group without a location", site([{"key": "g", "fields": [{"name": "x"}]}], "field_groups"), "field_groups attaches every custom field to a page type"),
        ("text ids", doc(lambda d: str(d["id"]), "id"), "Every id is a whole number above 0"),
        ("no hash", doc(None, "content_hash"), "Every page has a content_hash"),
        ("the same hash everywhere", doc("same", "content_hash"), "content_hash differs from page to page"),
        ("a hash that changes on every read", edit("document", rereads), "content_hash stays the same while the page does"),
        ("a hash of the body only", doc(lambda d: hashlib.md5(d["type"].encode()).hexdigest(), "content_hash"), "content_hash changed with the page"),
        ("no body", doc({"rendered": "x"}, "content"), "Every page has its body in content.raw"),
        ("a date in words", doc("last week", "modified_gmt"), "Dates are ISO 8601 or null"),
        ("ids without drafts", edit("listing", lambda out, data, q: ([i for i in out[0] if i != 4], out[1]) if q.get("fields") == "ids" else out), "fields=ids lists the same pages as fields=full"),
        ("no paging header", edit("listing", lambda out, *a: (out[0], {})), "Smaller list pages add up to the whole list"),
        ("page ignored", {"listing": lambda data, q: real["listing"](data, {**q, "page": "1"})}, "Smaller list pages add up to the whole list"),
        ("type ignored", {"listing": lambda data, q: real["listing"](data, {**q, "type": ""})}, "type limits the list to the types asked for"),
        ("modified_after leaves out the same moment", {"when": lambda t: check.moment(t) + check.timedelta(seconds=1 if t.endswith("+00:00") else 0)}, "modified_after includes a page changed at that very moment"),
        ("saves before it checks", {"write": loose}, "  and nothing was saved"),
        ("unknown keys ignored", {"write": careless}, "A change with a key it doesn't know is refused with 400"),
        ("unknown fields ignored", {"write": careless}, "A change with a custom field that doesn't exist is refused with 400"),
        ("expected_hash ignored", {"write": lambda d, p, ch: real["write"](d, p, {k: v for k, v in ch.items() if k != "expected_hash"} or 0)}, "A change based on an older page (expected_hash) is refused with 409"),
        ("backslashes lost", {"write": lambda d, p, ch: real["write"](d, p, stripped(ch))}, "The page holds the change right away, letter for letter"),
        ("nothing saved", {"save": lambda data: None}, "The page holds the change right away, letter for letter"),
        ("a write unpublishes", {"write": moved}, "Status, address and publish date stayed the same"),
        ("the modified date stands still", {"write": undated}, "The next sync will find the change"),
        ("no answer after a write", edit("write", lambda out, *a: {"changed": out["changed"]}), "The answer carries the page after the change"),
        ("an empty SEO title is ignored", {"write": lambda d, p, ch: real["write"](d, p, {**ch, "seo": {k: v or p[f"seo_{k}"] for k, v in ch["seo"].items()}} if isinstance(ch, dict) and "seo" in ch else ch)}, "An empty SEO title or description clears the stored one"),
    ]
    problems = []
    real["when"] = c.when
    for number, (name, swap, expected) in enumerate(faults):
        c.STORE = folder / f"broken-{number}.json"
        for key, value in {**real, **swap}.items():
            setattr(c, key, value)
        if name == "no token needed":
            c.Handler.answer, whole = (lambda self, sent, answer=c.Handler.answer: (self.headers.replace_header("X-SEO-Engine-Token", "") if "X-SEO-Engine-Token" in self.headers else None, answer(self, sent))[1]), c.Handler.answer
        server = ThreadingHTTPServer(("127.0.0.1", 0), c.Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            checker, text = checked(f"http://127.0.0.1:{server.server_port}/api")
        finally:
            server.shutdown()
            server.server_close()
        if name == "no token needed":
            c.Handler.answer = whole
        if expected not in checker.failed:
            problems.append(f"not caught: {name}\n{text}")
    print(f"faults: {len(faults) - len(problems)} of {len(faults)} caught")
    return problems


def main() -> int:
    wanted = sys.argv[1:] or ["python", "node", "php"]
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        os.chdir(folder)  # check.py keeps its copy of the page in the current folder
        problems = [p for name in wanted for p in sample(name, Path(folder))] + broken(Path(folder))
        os.chdir(ROOT)
    for problem in problems:
        print("\n" + problem)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
