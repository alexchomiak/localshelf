"""Single-household Local Shelf connector. No automatic author or feed scans."""
import contextlib
from concurrent.futures import ThreadPoolExecutor
import hashlib
import hmac
import ipaddress
from http.cookiejar import CookieJar
from http.cookies import CookieError, SimpleCookie
import json
import os
from pathlib import Path, PurePosixPath
import re
import secrets
import shutil
import socket
import sqlite3
import ssl
import stat
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse as url
import urllib.request as http
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

if __package__:
    from . import mcp_api
    from .zlibrary import DownloadProblem, ZLibrary
else:
    import mcp_api
    from zlibrary import DownloadProblem, ZLibrary

SESSION_SECONDS = 12 * 3600
MAX = 256 * 1024 * 1024
PREFIX = "/discover/api/"
STATIC = Path(__file__).parent / "static"
GROUPS = {
    "active": ("submitting","queued","downloading","importing"),
    "imported": ("imported",),
    "review": ("review",),
    "duplicate": ("duplicate",),
}
FORMATS = (".epub", ".pdf")
CATEGORY = "localshelf"


class Problem(Exception):
    """Only fixed messages from our code may reach the UI."""


SECRET_DIR = Path("/run/secrets")
CREDENTIALS = {
    "prowlarr_key": "PROWLARR_API_KEY",
    "qbit_api_key": "QBIT_API_KEY",
    "qbit_user": "QBIT_USERNAME",
    "qbit_password": "QBIT_PASSWORD",
    "calibre_user": "CALIBRE_USERNAME",
    "calibre_password": "CALIBRE_PASSWORD",
    "zlibrary_email": "ZLIBRARY_EMAIL",
    "zlibrary_password": "ZLIBRARY_PASSWORD",
    "discover_token": "ADMIN_PASSWORD",
}


def configured(name):
    return bool(os.getenv(CREDENTIALS[name])) or (SECRET_DIR / name).is_file()


def secret(name):
    variable = CREDENTIALS[name]
    value = os.getenv(variable)
    if not value:
        try:
            value = (SECRET_DIR / name).read_text().rstrip("\r\n")
        except (OSError, UnicodeError):
            raise Problem(f"Set {variable} or mount the corresponding secret file") from None
    if not value.strip() or any(c in value for c in ("\n","\r","\x00")):
        raise Problem(f"Invalid value for {variable}")
    return value


LOCAL_RANGES = tuple(ipaddress.ip_network(net) for net in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8", "fc00::/7", "::1/128"
))


def private_http(parts):
    if parts.scheme != "http" or not parts.hostname or "%" in parts.netloc:
        return False
    try:
        address = ipaddress.ip_address(parts.hostname)
    except ValueError:
        return False
    return any(address in network for network in LOCAL_RANGES)


def endpoint(name):
    value = os.environ[name].rstrip("/")
    allow_local = name in ("QBIT_URL", "PROWLARR_URL", "CALIBRE_URL")
    try:
        parts = url.urlsplit(value)
        if (value.startswith(("http://", "https://")) and parts.hostname
                and parts.username is None and parts.port != 0 and not parts.netloc.endswith(":")
                and not re.search(r"[\s\x00-\x1f\x7f\\?#]", value)
                and (parts.scheme == "https" or (allow_local and private_http(parts)))):
            return value
    except ValueError:
        pass
    hint = " or HTTP with a private IP address" if allow_local else ""
    raise Problem(f"{name} requires an HTTPS base URL{hint}, without credentials")


class NoRedirect(http.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def client():
    return http.build_opener(http.ProxyHandler({}), NoRedirect(),
                             http.HTTPCookieProcessor(CookieJar()))


def read(opener, address, data=None, headers=None, timeout=45, *, service_base=None):
    # Scope authenticated requests, including returned torrent URLs, to their configured service.
    if service_base is not None:
        if not address.startswith(service_base + "/") or any(c in address for c in "\\\r\n"):
            raise Problem("Unexpected service URL")
    if not address.startswith("https://") and not (
            service_base and private_http(url.urlsplit(service_base))):
        raise Problem("HTTPS required")
    if isinstance(data, dict):
        data = url.urlencode(data).encode()
    req = http.Request(address, data=data, headers=headers or {})
    with opener.open(req, timeout=timeout) as response:
        body = response.read(8 * 1024 * 1024 + 1)
        if len(body) > 8 * 1024 * 1024:
            raise Problem("Upstream response too large")
        return body


def search_failure(exc):
    # Never expose upstream URLs, response text or credentials.
    if isinstance(exc, urllib.error.HTTPError):
        return f"HTTP {exc.code}"
    reason = getattr(exc, "reason", exc)
    if isinstance(reason, socket.gaierror):
        return "DNS lookup failed"
    if isinstance(reason, ssl.SSLError):
        return "TLS failed"
    if isinstance(reason, TimeoutError):
        return "Timed out"
    if isinstance(exc, urllib.error.URLError):
        return "Connection failed"
    if isinstance(exc, ValueError) and str(exc) in ("Browser check required", "Login rejected", "Login cooldown", "Search rejected"):
        return str(exc)
    return "Unexpected response"


def transfer_log(tag, stage, outcome, exc=None):
    # Never include upstream text, request bodies, links, filenames or headers.
    if re.fullmatch(r"ls-[a-f0-9]{20}", tag):
        event = dict(tag=tag, stage=stage, outcome=outcome)
        if exc is not None:
            event["error"] = search_failure(exc)
        print("localshelf.transfer", json.dumps(event), flush=True)


def source(row, prowlarr):
    """Use magnets or Prowlarr-hosted torrent downloads only."""
    if str(row.get("protocol")).lower() != "torrent":
        return None
    for link in (row.get("magnetUrl"), row.get("downloadUrl")):
        if not isinstance(link, str) or any(c in link for c in "\r\n\\"):
            continue
        if link.startswith("magnet:?"):
            args = url.parse_qs(url.urlsplit(link).query)
            if any(x.lower().startswith(("urn:btih:", "urn:btmh:")) for x in args.get("xt", [])):
                return link
        if link.startswith(prowlarr + "/") and url.urlsplit(link).netloc == url.urlsplit(prowlarr).netloc:
            return link
    return None


class Services:
    def __init__(self):
        self.zlib = None
        if os.getenv("ZLIBRARY_URL"):
            credentials = None
            if configured("zlibrary_email") or configured("zlibrary_password"):
                credentials = (secret("zlibrary_email"), secret("zlibrary_password"))
            self.zlib = ZLibrary(endpoint("ZLIBRARY_URL"),client,read,credentials)
        self.prowlarr = endpoint("PROWLARR_URL")
        self.qbit = endpoint("QBIT_URL")
        self.calibre = endpoint("CALIBRE_URL")
        self.library = os.environ["CALIBRE_LIBRARY_ID"]
        self.root = PurePosixPath(os.environ["QBIT_DOWNLOAD_ROOT"])
        if not self.root.is_absolute() or self.root == PurePosixPath("/") or ".." in self.root.parts:
            raise Problem("Set a dedicated absolute qBittorrent download root")
        self.category = os.getenv("QBIT_CATEGORY", CATEGORY)
        self.api_key = secret("prowlarr_key")
        self.q_key = secret("qbit_api_key") if configured("qbit_api_key") else None
        if not self.q_key:
            self.q_user = secret("qbit_user")
            self.q_pass = secret("qbit_password")
        self.cal_user = secret("calibre_user")
        self.cal_pass = secret("calibre_password")
        raw = os.getenv("INDEXER_IDS", "").strip()
        if raw and not re.fullmatch(r"[1-9][0-9]*(?:\s*,\s*[1-9][0-9]*)*", raw):
            raise Problem("INDEXER_IDS must be blank or a comma-separated list of positive IDs")
        self.indexers = set(map(int, raw.split(","))) if raw else set()

    def enabled_indexers(self, check=False):
        body = read(client(), self.prowlarr + "/api/v1/indexer",
                    headers={"X-Api-Key": self.api_key}, service_base=self.prowlarr)
        enabled = {row["id"] for row in json.loads(body)
                   if row.get("enable") and str(row.get("protocol")).lower() == "torrent"}
        if self.indexers:
            if check and not self.indexers.issubset(enabled):
                raise Problem("A selected indexer is missing, disabled or not a torrent indexer.")
            enabled &= self.indexers
        if not enabled:
            raise Problem("No enabled torrent indexers available for this search.")
        return sorted(enabled)

    def search(self, term):
        params = {"query": term, "categories": [7020], "indexerIds": self.enabled_indexers(), "type": "search"}
        result = read(client(), self.prowlarr + "/api/v1/search?" + url.urlencode(params, doseq=True),
                      headers={"X-Api-Key": self.api_key}, service_base=self.prowlarr)
        return [(row, source(row, self.prowlarr)) for row in json.loads(result)]

    def pages(self, term, indexer):
        seen = set()
        for offset in range(0, 3000, 100):
            params = dict(query=term, categories=7020, indexerIds=indexer,
                          type="search", limit=100, offset=offset)
            payload = read(client(), self.prowlarr + "/api/v1/search?" + url.urlencode(params),
                           headers={"X-Api-Key": self.api_key}, service_base=self.prowlarr)
            rows = json.loads(payload)
            fresh = []
            for row in rows:
                link = source(row, self.prowlarr)
                identity = row.get("infoHash") or row.get("guid") or link
                if identity and identity not in seen:
                    seen.add(identity)
                    fresh.append((row, link))
            if not fresh:
                return
            yield fresh
            if len(rows) < 100:
                return

    def qb(self):
        opener = client()
        base_headers = {"Referer": self.qbit + "/"}
        if self.q_key:
            base_headers["Authorization"] = "Bearer " + self.q_key

        def call(route, data=None, headers=None):
            return read(opener, self.qbit + "/api/v2/" + route, data,
                        {**(headers or {}), **base_headers}, service_base=self.qbit)

        if not self.q_key:
            login = call("auth/login", {"username": self.q_user, "password": self.q_pass})
            if login.strip() not in (b"Ok.", b""):
                raise Problem("qBittorrent login failed")
        return call

    def check(self, name):
        if name == "prowlarr":
            count = len(self.enabled_indexers(check=True))
            return f"Enabled torrent indexers: {count}"
        if name == "qbit":
            if self.category not in json.loads(self.qb()("torrents/categories")):
                raise Problem("The configured category is missing.")
            return "API key and category verified" if self.q_key else "Login and category verified"
        if name == "calibre":
            # Same remote CLI and library as import. Read at most one title.
            p = self.calibre_call("list", ["--limit", "1", "--fields", "title"])
            if p.returncode:
                raise Problem("Check the Content Server, library ID and login.")
            return "Library readable"
        raise Problem("Unknown integration")

    def release(self, link):
        if link.startswith("magnet:?"):
            return link
        try:
            data = read(client(), link, headers={"X-Api-Key": self.api_key}, service_base=self.prowlarr)
        except urllib.error.HTTPError as exc:
            with exc:
                if exc.code not in (301,302,303,307,308):
                    raise Problem(f"Prowlarr download failed (HTTP {exc.code}). Nothing submitted.") from None
                # Prowlarr returns a magnet in Location. Never follow a web redirect with the API key.
                data = (exc.headers.get("Location") or "").encode()
        except Exception as exc:
            raise Problem(f"Prowlarr download failed ({search_failure(exc)}). Nothing submitted.") from None
        data = data.strip()
        if data.startswith(b"d") and data.endswith(b"e"):
            return data
        if data.startswith(b"magnet:?") and len(data)<65536:
            magnet=data.decode("utf-8","replace")
            if source({"protocol":"torrent","magnetUrl":magnet},self.prowlarr)==magnet:
                return magnet
        raise Problem("Prowlarr did not return a torrent or magnet. Check indexer redirects. Nothing submitted.")

    def enqueue(self, link, tag):
        transfer_log(tag, "category", "checking")
        try:
            qb = self.qb()
            if self.category not in json.loads(qb("torrents/categories")):
                raise Problem("Create the dedicated qBittorrent category first")
        except Problem:
            transfer_log(tag, "category", "login or category failed")
            raise
        except Exception as exc:
            transfer_log(tag, "category", "failed", exc)
            raise Problem(f"qBittorrent category check failed ({search_failure(exc)}). Nothing submitted.") from None
        transfer_log(tag, "category", "verified")
        try:
            release = self.release(link)
        except Exception as exc:
            transfer_log(tag, "prowlarr", "failed", exc.__context__ or exc)
            raise
        transfer_log(tag, "prowlarr", "magnet" if isinstance(release,str) else "torrent file")
        boundary = secrets.token_hex(20)
        body = bytearray()
        def field(name, content, file=False):
            extra = '; filename="book.torrent"\r\nContent-Type: application/x-bittorrent' if file else ""
            body.extend((f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"{extra}\r\n\r\n').encode())
            body.extend(content + b"\r\n")
        field("tags", tag.encode())
        field("category", self.category.encode())
        if isinstance(release,str):
            field("urls", release.encode())
        else:
            field("torrents", release, True)
        body.extend(f"--{boundary}--\r\n".encode())
        try:
            transfer_log(tag, "add", "sending")
            reply = qb("torrents/add", bytes(body), {"Content-Type": "multipart/form-data; boundary=" + boundary})
        except Exception as exc:
            transfer_log(tag, "add", "failed", exc)
            hint = {401:"Check authentication.",403:"Check write access and Web UI restrictions.",
                    409:"Conflict. Check for an existing torrent.",415:"Invalid torrent file."}
            detail = hint.get(getattr(exc,"code",None),"Check the request tag.")
            raise Problem(f"qBittorrent add failed ({search_failure(exc)}). {detail}") from None
        if reply.strip() in (b"Ok.", b""):
            transfer_log(tag, "add", "legacy acknowledgement")
            return
        try:
            result = json.loads(reply)
            counts = [result[k] for k in ("success_count","pending_count","failure_count")]
            if all(type(n) is int for n in counts):
                transfer_log(tag, "add", dict(zip(("success","pending","failure"),counts)))
                if counts in ([1,0,0],[0,1,0]):
                    return
        except (ValueError, TypeError, KeyError):
            pass
        transfer_log(tag, "add", "rejected" if reply.strip()==b"Fails." else "no success confirmed")
        raise Problem("qBittorrent did not accept the release. Check for an existing transfer.")

    def transfers(self):
        return json.loads(self.qb()("torrents/info?" + url.urlencode({"category": self.category})))

    def calibre_call(self, action, args):
        cmd = ["calibredb", action, "--with-library", self.calibre + "/#" + self.library,
               "--username", self.cal_user, "--password", "<stdin>", *args]
        env = {k:v for k,v in os.environ.items() if k not in CREDENTIALS.values()}
        return subprocess.run(cmd, input=self.cal_pass + "\n", text=True, capture_output=True,
                              timeout=180, env={**env, "LANG": "C.UTF-8", "CALIBRE_OVERRIDE_LANG": "en"})

    def library_search(self, term=None, cursor=None):
        filters = ['formats:"=EPUB"']
        if term is not None:
            # Keep user input out of Calibre's search syntax.
            words = re.findall(r"[^\W_]+", term, re.UNICODE)
            if not words:
                raise Problem("Enter a title or author.")
            filters.extend(f'(title:"{word}" or authors:"{word}")' for word in words)
        if cursor is not None:
            if not re.fullmatch(r"[1-9][0-9]{0,17}", cursor):
                raise Problem("Invalid library cursor.")
            filters.append(f"id:>{cursor}")
        try:
            result = self.calibre_call("list", ["--for-machine", "--fields", "title,authors",
                                                "--sort-by", "id", "--ascending", "--limit", "31",
                                                "--search", " and ".join(filters)])
            if result.returncode:
                raise ValueError()
            rows = json.loads(result.stdout)
            page = {"items": [{"id": row["id"], "title": row["title"], "authors": row["authors"]}
                              for row in rows[:30]], "more": len(rows) > 30}
            if page["more"]:
                page["cursor"] = str(rows[29]["id"])
            return page
        except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError):
            raise Problem("Calibre search failed. Check the library connection.") from None

    def add(self, path):
        return self.add_with_id(path)[0]

    def add_with_id(self, path):
        p = self.calibre_call("add", [str(path)])
        match = re.search(r"Added book ids:\s*(\d+)", p.stdout)
        if not p.returncode and match:
            return "imported", match.group(1)
        if "already exist in the database" in p.stdout + p.stderr:
            return "duplicate", None
        raise Problem("Check Calibre import and account permissions")


def file_stamp(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def validate(path):
    if not 0 < path.stat().st_size <= MAX:
        raise Problem("Book exceeds the size limit or is empty")
    if path.suffix.lower() == ".pdf":
        with path.open("rb") as f:
            if f.read(5) != b"%PDF-":
                raise Problem("Invalid PDF")
            f.seek(max(0, path.stat().st_size - 1024))
            if b"%%EOF" not in f.read():
                raise Problem("Incomplete PDF")
    elif path.suffix.lower() == ".epub":
        with zipfile.ZipFile(path) as z:
            if (sum(f.file_size for f in z.infolist()) > MAX * 3
                    or z.getinfo("mimetype").file_size > 128
                    or z.read("mimetype").strip() != b"application/epub+zip"
                    or "META-INF/container.xml" not in z.namelist() or z.testzip()):
                raise Problem("Invalid EPUB")
    else:
        raise Problem("Unsupported format")


def book_file(raw, root, mount):
    try:
        rel = PurePosixPath(raw).relative_to(root)
    except ValueError:
        raise Problem("Check qBittorrent path mapping") from None
    if not rel.parts or ".." in rel.parts:
        raise Problem("Unsafe download path")
    folder = mount.resolve(strict=True)
    src = folder.joinpath(*rel.parts)
    if src.resolve() != src or not src.exists():
        raise Problem("Missing file or unsafe symlink")
    files = src.rglob("*") if src.is_dir() else [src]
    choices = []
    for i, f in enumerate(files):
        if i >= 1000 or f.is_symlink():
            raise Problem("Review this download manually")
        if f.is_file() and f.suffix.lower() in FORMATS:
            choices.append(f)
    if len(choices) != 1:
        raise Problem("Expected exactly one EPUB or PDF")
    return choices[0]


def tagged(rows, uid):
    return [row for row in rows if "ls-"+uid in (tag.strip() for tag in row.get("tags","").split(","))]


class Shelf:
    def __init__(self, services, state="/state", mount="/downloads"):
        self.services = services
        self.mount = Path(mount)
        self.inbox = Path("/inbox")
        self.observed = {}
        self.file_slot = threading.BoundedSemaphore(1)
        self.db = Path(state) / "requests.sqlite"
        self.cache = {}
        self.lock = threading.Lock()
        self.ready = threading.Condition(self.lock)
        self.streams = {}
        self.search_slots = threading.BoundedSemaphore(8)
        self.checks = {}
        self.wake = threading.Event()
        self.foreground_until = 0
        self.worker_status = "starting"
        with self.connect() as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS jobs(
                id TEXT PRIMARY KEY, fingerprint TEXT UNIQUE, title TEXT,
                status TEXT, created INTEGER, progress INTEGER, note TEXT)""")
            conn.execute("CREATE TABLE IF NOT EXISTS epub_requests(id TEXT PRIMARY KEY)")
            conn.execute("CREATE TABLE IF NOT EXISTS ignored_inbox(fingerprint TEXT PRIMARY KEY)")
            conn.execute("""CREATE TABLE IF NOT EXISTS direct_books(
                id TEXT PRIMARY KEY, book TEXT, ext TEXT, origin TEXT)""")
            conn.execute("""CREATE TABLE IF NOT EXISTS calibre_imports(
                job TEXT PRIMARY KEY, calibre_id TEXT NOT NULL)""")
            conn.execute("""CREATE TABLE IF NOT EXISTS kindle_key(
                slot INTEGER PRIMARY KEY CHECK(slot=1), digest BLOB NOT NULL)""")
            conn.execute("UPDATE jobs SET status='review',note='Check Calibre before retrying' WHERE status='importing'")

    @contextlib.contextmanager
    def connect(self):
        with contextlib.closing(sqlite3.connect(self.db, timeout=10)) as conn:
            conn.row_factory = sqlite3.Row
            with conn:
                yield conn

    @staticmethod
    def term(value):
        if not isinstance(value, str) or not 2 <= len(value.strip()) <= 160:
            raise Problem("Enter a title or author")
        return value.strip()

    def books(self, query):
        term = self.term(query)
        params = url.urlencode(dict(q=term, fields="title,author_name,first_publish_year,cover_i", limit=30))
        items = []
        try:
            body = read(client(), "https://openlibrary.org/search.json?" + params,
                        headers={"User-Agent":"LocalShelf/1.0 (https://github.com/alexchomiak/localshelf)"},timeout=6)
            for doc in json.loads(body)["docs"]:
                title = str(doc.get("title") or "").strip()[:160]
                author = str((doc.get("author_name") or [""])[0])[:100]
                if title:
                    items.append(dict(title=title, author=author, year=doc.get("first_publish_year"),
                                      query=(title+" "+author).strip()[:160]))
                    cover = doc.get("cover_i")
                    if type(cover) is int and 0 < cover < 10**12:
                        items[-1]["cover_id"] = str(cover)
        except Exception:
            pass
        items.append(dict(title="Search exact words", author=term, query=term))
        return {"items":items}

    def options(self, args, *, epub_only=False):
        now = time.monotonic()
        with self.lock:
            self.streams = {k:v for k,v in self.streams.items() if v["expires"] > now}
            cursor = args.get("cursor")
            if cursor is None:
                query = self.term(args.get("query"))
                if len(self.streams) >= 12:
                    raise Problem("Too many active searches. Try again shortly.")
                sources = {"Prowlarr":None}
                if getattr(self.services, "zlib", None):
                    sources = {"Z-Library":lambda: self.services.zlib.pages(query), **sources}
                cursor = secrets.token_hex(16)
                state = dict(expires=now+90, epub_only=epub_only, pending=set(sources), failed=[], items=[], seen=set())
                self.streams[cursor] = state
                for name, pages in sources.items():
                    if name == "Prowlarr":
                        worker = threading.Thread(target=self.prowlarr_search, args=(state,query),daemon=True)
                    else:
                        worker = threading.Thread(target=self.produce, args=(state,name,pages),daemon=True)
                    worker.start()
            elif not isinstance(cursor,str) or cursor not in self.streams:
                raise Problem("Search expired. Search again.")
            state = self.streams[cursor]
            if state["epub_only"] != epub_only:
                raise Problem("Search expired. Search again.")
            state["expires"] = now+90
        with self.ready:
            self.ready.wait_for(lambda: state["items"] or not state["pending"],timeout=1.5)
            batch = state["items"][:60]
            del state["items"][:60]
            more = bool(state["pending"] or state["items"])
            if not more:
                self.streams.pop(cursor,None)
            return dict(cursor=cursor,more=more,items=batch,failed=list(state["failed"]),
                        pending=sorted(state["pending"]))

    def prowlarr_search(self, state, query):
        # Resolve the live list off the request thread so other sources can return first.
        if not hasattr(self.services, "enabled_indexers"):
            self.produce(state, "Prowlarr", lambda: (self.services.search(query),))
            return
        try:
            ids = self.services.enabled_indexers()
            with ThreadPoolExecutor(max_workers=8) as pool:
                for indexer in ids:
                    name = f"Prowlarr #{indexer}"
                    with self.ready:
                        if time.monotonic() > state["expires"]:
                            return
                        state["pending"].add(name)
                    pool.submit(self.produce, state, name,
                                lambda i=indexer: self.services.pages(query, i))
        except Exception:
            with self.ready:
                state["failed"].append("Prowlarr")
        finally:
            with self.ready:
                state["pending"].discard("Prowlarr")
                self.ready.notify_all()

    def produce(self, state, name, pages):
        try:
            with self.search_slots:
                if time.monotonic() > state["expires"]:
                    return
                self.collect(state, name, pages)
        except Exception as exc:
            with self.ready:
                state["failed"].append(f"{name} ({search_failure(exc)})" if name == "Z-Library" else name)
        finally:
            with self.ready:
                state["pending"].discard(name)
                self.ready.notify_all()

    def collect(self, state, name, pages):
        for rows in pages():
            for row, link in rows:
                with self.ready:
                    if time.monotonic() > state["expires"]:
                        return
                    if len(state["seen"]) >= 3000:
                        raise ValueError("Result limit")
                    item = self.selection(name, row, link, state["seen"], epub_only=state["epub_only"])
                    if item:
                        state["items"].append(item)
                        self.ready.notify_all()

    def selection(self, name, row, link, seen, *, epub_only=False):
        direct = name == "Z-Library"
        try:
            size = int(row.get("size") or 0)
            seeds = int(row.get("seeders") or 0)
        except (TypeError,ValueError):
            return
        if not link or not (0 if direct else 1) <= size <= MAX or row.get("rejected"):
            return
        if epub_only and not mcp_api.is_epub(row, link):
            return
        title = str(row.get("title") or "").strip()[:240]
        filename = str(row.get("filename") or row.get("fileName") or "").strip()[:240]
        identity = str(row.get("infoHash") or row.get("guid") or link)
        fp = hashlib.sha256(identity.encode()).hexdigest()
        if not title or fp in seen:
            return
        seen.add(fp)
        key = secrets.token_hex(12)
        self.cache[key] = (time.time()+900,title,fp,link,epub_only)
        if len(self.cache)>12000:
            self.cache = {k:v for k,v in list(self.cache.items())[-10000:] if v[0]>time.time()}
        return dict(id=key,title=title,filename=filename,source=name.split(" #")[0],size=size,seeders=seeds,
                    author=str(row.get("author") or "")[:100],format="epub" if epub_only else str(row.get("format") or "")[:12],
                    indexer=str(row.get("indexer") or "")[:80])

    def search(self, term):
        # Keep the synchronous response for older clients.
        rows = self.services.search(self.term(term))
        with self.lock:
            seen = set()
            return {"items":[item for row,link in rows
                             if (item:=self.selection("Prowlarr",row,link,seen))][:40]}

    def request(self, key, retry_id=None, *, epub_only=False):
        if not isinstance(key,str):
            raise Problem("Select a release")
        with self.lock:
            selection = self.cache.get(key)
            if not selection or selection[0] < time.time():
                raise Problem("Selection expired. Search again.")
            _, title, fp, link, from_epub_search = selection
            if from_epub_search != epub_only:
                raise Problem("Use an option from this search interface.")
            uid = secrets.token_hex(10)
            with self.connect() as db:
                old = db.execute("SELECT id,status,note FROM jobs WHERE fingerprint=?", (fp,)).fetchone()
                if old:
                    uid = old["id"]
                    # Upgrade legacy ID-only failures only on another explicit selection.
                    if (isinstance(link,tuple) and ":" in link[0] and old["status"]=="review"
                            and old["note"] in ("Check Z-Library access, file and Calibre",
                                                "Missing book reference. Select the file again in Add Book.")):
                        changed = db.execute("UPDATE direct_books SET book=? WHERE id=? AND book=? AND ext=? AND origin=?",
                                             (link[0],uid,link[0].split(":")[0],link[1],self.services.zlib.base))
                        if changed.rowcount:
                            db.execute("UPDATE jobs SET status='queued',note='' WHERE id=?", (uid,))
                            return {"id":uid,"status":"queued"}
                    eligible = (not isinstance(link,tuple) and old["status"]=="review"
                                and (old["note"]=="Check qBittorrent before resubmitting"
                                     or old["note"].endswith("Nothing submitted.")
                                     or old["note"].startswith(("Transfer missing.", "qBittorrent add failed",
                                                               "qBittorrent did not accept", "Create the dedicated",
                                                               "qBittorrent login failed"))))
                    if not eligible:
                        if not isinstance(link,tuple):
                            transfer_log("ls-"+uid, "existing", old["status"])
                        return dict(old) if old["status"]=="review" else {"id":uid,"status":old["status"]}
                    if retry_id!=uid:
                        transfer_log("ls-"+uid, "existing", "awaiting retry confirmation")
                        return dict(old, retry_available=True)
                    changed = db.execute("UPDATE jobs SET status='submitting',note='',created=? "
                                         "WHERE id=? AND status='review'", (int(time.time()),uid))
                    if not changed.rowcount:
                        raise Problem("This request has already changed. Refresh Requests.")
                elif retry_id is not None:
                    raise Problem("The previous request no longer matches this release.")
                elif isinstance(link,tuple):
                    db.execute("INSERT INTO direct_books VALUES(?,?,?,?)",
                               (uid,*link,self.services.zlib.base))
                    db.execute("INSERT INTO jobs VALUES(?,?,?,?,?,?,?)",
                               (uid,fp,title,"queued",int(time.time()),0,""))
                else:
                    db.execute("INSERT INTO jobs VALUES(?,?,?,?,?,?,?)",
                               (uid,fp,title,"submitting",int(time.time()),0,""))
                    if epub_only:
                        db.execute("INSERT INTO epub_requests VALUES(?)", (uid,))
        if isinstance(link,tuple):
            self.wake.set()
            return {"id":uid,"status":"queued"}
        tag = "ls-"+uid
        if old:
            # Explicit retry from a fresh search. Never send again if the tag has appeared.
            try:
                matches = tagged(self.services.transfers(),uid)
            except Exception:
                self.update(uid,"review",0,old["note"])
                raise Problem("Could not verify the previous transfer. Nothing submitted.") from None
            if matches:
                transfer_log(tag, "retry", "existing tag found")
                self.update(uid,"queued",0)
                self.wake.set()
                return {"id":uid,"status":"queued"}
        try:
            transfer_log(tag, "submit", "retry" if old else "new")
            self.services.enqueue(link, tag)
        except Exception as exc:
            transfer_log(tag, "submit", "review", None if isinstance(exc,Problem) else exc)
            note = str(exc) if isinstance(exc,Problem) else "Could not submit. Check the qBittorrent tag."
            self.update(uid,"review",0,note)
            raise Problem(note) from None
        # A successful HTTP response alone does not prove a transfer was added.
        try:
            matches = tagged(self.services.transfers(),uid)
            verified = len(matches) == 1
            transfer_log(tag, "verify", {"matches":len(matches)})
        except Exception as exc:
            transfer_log(tag, "verify", "lookup failed", exc)
            verified = False
        status = "queued" if verified else "submitting"
        self.update(uid,status,0,"" if verified else "Waiting for qBittorrent to show the request tag.")
        self.wake.set()
        return {"id":uid,"status":status}

    def update(self, uid, status, progress, note="", calibre_id=None):
        with self.connect() as db:
            if calibre_id:
                db.execute("INSERT OR REPLACE INTO calibre_imports VALUES (?,?)", (uid,calibre_id))
            db.execute("UPDATE jobs SET status=?,progress=?,note=? WHERE id=?", (status,progress,note,uid))

    def jobs(self, ids=None, foreground=False):
        if ids is not None and (not isinstance(ids,list) or not 1 <= len(ids) <= 50
                                or not all(isinstance(i,str) for i in ids)):
            raise Problem("Invalid job IDs")
        where = (" WHERE id IN (" + ",".join("?" for i in ids) + ")") if ids else ""
        with self.connect() as db:
            items = [dict(j) for j in db.execute(
                "SELECT id,title,status,progress,note,(SELECT calibre_id FROM calibre_imports WHERE job=jobs.id) AS calibre_id,"
                "fingerprint LIKE 'file:%' AS local_file,EXISTS(SELECT 1 FROM direct_books d WHERE d.id=jobs.id) AS direct FROM jobs"
                +where+" ORDER BY rowid DESC LIMIT 50",ids or [])]
        if foreground is True and ids and len(ids)==1 and items:
            job = items[0]
            if (not job["direct"] and not job["local_file"]
                    and job["status"] in ("submitting","queued","downloading")):
                # One shared worker. Renew only while the Kindle sends foreground polls.
                with self.lock:
                    now = time.monotonic()
                    first = self.foreground_until <= now
                    self.foreground_until = now + 10
                    if first:
                        self.wake.set()
        return {"items":items}

    def poll_interval(self):
        return 5 if time.monotonic() < self.foreground_until else 30

    def manage_key(self, action):
        if action not in ("generate", "revoke"):
            raise Problem("Choose generate or revoke")
        with self.connect() as db:
            if action == "revoke":
                db.execute("DELETE FROM kindle_key")
                return {"enabled": False}
            key = secrets.token_hex(16)
            digest = hashlib.sha256(key.encode()).digest()
            db.execute("INSERT OR REPLACE INTO kindle_key VALUES(1,?)", (digest,))
            return {"enabled": True, "key": key}

    def kindle_auth(self, header):
        if not re.fullmatch(rb"Bearer [0-9a-f]{32}", header):
            return False
        with self.connect() as db:
            row = db.execute("SELECT digest FROM kindle_key WHERE slot=1").fetchone()
        return row is not None and hmac.compare_digest(row[0], hashlib.sha256(header[7:]).digest())

    def dashboard(self, args):
        group, query = args.get("group","all"), args.get("query","")
        page, limit = args.get("page",1), args.get("limit",12)
        if (not isinstance(group,str) or group not in ("all", *GROUPS)
                or not isinstance(query,str) or len(query)>160
                or type(page) is not int or not 1 <= page <= 1000000
                or type(limit) is not int or not 1 <= limit <= 50):
            raise Problem("Invalid dashboard filters")
        params = [query.strip()]
        where = " WHERE instr(lower(title),lower(?))>0"
        if group != "all":
            values = GROUPS[group]
            where += " AND status IN (" + ",".join("?" for _ in values) + ")"
            params.extend(values)
        with self.connect() as db:
            kindle_enabled = db.execute("SELECT 1 FROM kindle_key").fetchone() is not None
            totals = dict(db.execute("SELECT status,COUNT(*) FROM jobs GROUP BY status"))
            counts = {k:sum(totals.get(state,0) for state in states) for k,states in GROUPS.items()}
            counts["all"] = sum(totals.values())
            total = db.execute("SELECT count(*) FROM jobs"+where,params).fetchone()[0]
            page = min(page,max(1,(total+limit-1)//limit))
            items = [dict(row) for row in db.execute(
                "SELECT id,title,status,created,progress,note,fingerprint LIKE 'file:%' AS local_file,EXISTS(SELECT 1 FROM direct_books d WHERE d.id=jobs.id) AS direct FROM jobs"+where+
                " ORDER BY rowid DESC LIMIT ? OFFSET ?",[*params,limit,(page-1)*limit])]
        return dict(items=items,counts=counts,total=total,page=page,
                    kindle_enabled=kindle_enabled,checks=self.checks.copy(),worker=self.worker_status)

    def check(self, name):
        if name not in ("prowlarr","qbit","calibre"):
            raise Problem("Unknown integration")
        try:
            message = self.services.check(name)
            ok = True
        except Exception as exc:
            ok = False
            message = str(exc) if isinstance(exc,Problem) else "Check the URL, TLS and credentials."
        result = dict(ok=ok,message=message,checked=int(time.time()))
        self.checks[name] = result
        return result

    def delete_request(self, uid):
        if not isinstance(uid, str) or not uid:
            raise Problem("Select a request to delete.")
        with self.lock, self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT status,fingerprint FROM jobs WHERE id=?", (uid,)).fetchone()
            if not row:
                raise Problem("Request no longer exists. Refresh Requests.")
            if row["status"] not in ("imported", "duplicate", "review"):
                raise Problem("Active requests cannot be deleted.")
            # A read-only inbox may still contain this file after a restart.
            if row["fingerprint"].startswith("file:"):
                db.execute("INSERT OR IGNORE INTO ignored_inbox VALUES (?)", (row["fingerprint"],))
            db.execute("DELETE FROM epub_requests WHERE id=?", (uid,))
            db.execute("DELETE FROM direct_books WHERE id=?", (uid,))
            db.execute("DELETE FROM calibre_imports WHERE job=?", (uid,))
            db.execute("DELETE FROM jobs WHERE id=?", (uid,))
        return {"deleted": True}

    def recheck(self, uid):
        if not isinstance(uid,str):
            raise Problem("Select a request to recheck.")
        with self.connect() as db:
            updated = db.execute("UPDATE jobs SET status='queued',note='' WHERE id=? AND status='review' AND fingerprint NOT LIKE 'file:%'",(uid,))
            if updated.rowcount != 1:
                raise Problem("Only requests awaiting review can be rechecked.")
        self.wake.set()
        return {"status":"queued"}

    def direct_import(self, job):
        uid = job["id"]
        stage = "Z-Library download"
        try:
            provider = self.services.zlib
            if not provider or provider.base != job["origin"] or job["ext"] not in ("epub","pdf"):
                raise Problem("Check the configured Z-Library URL")
            self.update(uid,"downloading",0)
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp)/("book."+job["ext"])
                provider.download(job["book"], path, MAX)
                stage = "Book validation"
                validate(path)
                stage = "Calibre import"
                self.update(uid,"importing",100)
                status, calibre_id = self.services.add_with_id(path)
                self.update(uid,status,100,calibre_id=calibre_id)
        except Exception as exc:
            if isinstance(exc, (Problem, DownloadProblem)):
                note = str(exc)
            elif stage == "Z-Library download" and isinstance(exc, urllib.error.HTTPError):
                step = getattr(exc,"provider_stage","download")
                note = f"Z-Library {step} failed (HTTP {exc.code})."
                if step == "anonymous file transfer":
                    note += " No account configured in this container."
                transfer_log("ls-"+uid, "zlibrary."+step, "failed", exc)
            elif stage == "Book validation":
                note = "Book validation failed. The received file is invalid or incomplete."
            elif stage == "Calibre import":
                note = "Calibre import failed. Check the library before retrying."
            else:
                note = f"{stage} failed ({search_failure(exc)})."
            self.update(uid,"review",0,note)

    def import_file(self, name, stream, size, *, stamp=None):
        suffix = Path(name).suffix.lower()
        if suffix not in FORMATS or not 0 < size <= MAX:
            raise Problem("Choose an EPUB or PDF up to 256 MiB")
        if not self.file_slot.acquire(blocking=False):
            raise Problem("A file import is running. Try again shortly.")
        try:
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / ("book" + suffix)
                digest = hashlib.sha256()
                remaining = size
                with path.open("xb") as out:
                    while remaining:
                        chunk = stream.read(min(remaining, 256 * 1024))
                        if not chunk:
                            raise Problem("Incomplete file")
                        digest.update(chunk)
                        out.write(chunk)
                        remaining -= len(chunk)
                if stamp is not None and file_stamp(os.fstat(stream.fileno())) != stamp:
                    raise Problem("File changed during copy")
                fp = "file:" + digest.hexdigest()
                uid = secrets.token_hex(10)
                title = Path(name).stem.strip()[:240] or "Untitled"
                with self.connect() as db:
                    db.execute("BEGIN IMMEDIATE")
                    if stamp is not None and db.execute(
                            "SELECT 1 FROM ignored_inbox WHERE fingerprint=?", (fp,)).fetchone():
                        return {"ignored": True}
                    old = db.execute("SELECT id,status,note FROM jobs WHERE fingerprint=?", (fp,)).fetchone()
                    if old:
                        if old["status"] != "review" or stamp is not None:
                            return dict(old, existing=True)
                        uid = old["id"]
                        db.execute("UPDATE jobs SET status='importing',note='' WHERE id=?", (uid,))
                    else:
                        db.execute("INSERT INTO jobs VALUES(?,?,?,?,?,?,?)",
                                   (uid,fp,title,"importing",int(time.time()),0,""))
                try:
                    validate(path)
                except Exception:
                    status, note = "review", "Invalid or incomplete book. Check the file."
                else:
                    try:
                        status, note = self.services.add(path), ""
                    except Exception:
                        status, note = "review", "Check Calibre before uploading this file again."
                self.update(uid,status,100,note)
                return dict(id=uid,status=status,note=note)
        finally:
            self.file_slot.release()

    def scan_inbox(self):
        # Read-only mount. Wait for two consecutive observations of the same file.
        if not self.inbox.is_dir():
            self.observed.clear()
            return
        current = {}
        processed = 0
        for path in self.inbox.iterdir():
            if path.name.startswith(".") or path.suffix.lower() not in FORMATS:
                continue
            try:
                info = path.lstat()
                if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX:
                    continue
                stamp = file_stamp(info)
                previous, done = self.observed.get(path,(None,False))
                current[path] = (stamp, previous == stamp and done)
                if previous != stamp or done or processed >= 4:
                    continue
                with open(path,"rb",opener=lambda p, flags: os.open(p,flags|os.O_NOFOLLOW|os.O_NONBLOCK)) as src:
                    if file_stamp(os.fstat(src.fileno())) != stamp:
                        continue
                    self.import_file(path.name,src,info.st_size,stamp=stamp)
                current[path] = (stamp, True)
                processed += 1
            except (OSError, Problem):
                continue
        self.observed = current

    def poll(self):
        try:
            self.scan_inbox()
        except OSError:
            print("Cannot scan /inbox. Check mount permissions.")
        with self.connect() as db:
            direct = db.execute("SELECT d.* FROM direct_books d JOIN jobs j ON j.id=d.id "
                                "WHERE j.status IN ('queued','downloading')").fetchall()
        for job in direct:
            self.direct_import(job)
        self.poll_torrents()

    def poll_torrents(self):
        with self.connect() as db:
            pending = db.execute("SELECT *, id IN (SELECT id FROM epub_requests) AS epub_only FROM jobs WHERE status IN ('queued','downloading','submitting') "
                                 "AND id NOT IN (SELECT id FROM direct_books)").fetchall()
        if not pending:
            return
        rows = self.services.transfers()
        for job in pending:
            uid = job["id"]
            if job["status"] == "submitting" and not job["note"] and time.time()-job["created"] < 180:
                continue
            matches = tagged(rows,uid)
            if not matches:
                if time.time()-job["created"] > (90 if job["status"]=="submitting" else 600):
                    transfer_log("ls-"+uid, "poll", "tag missing")
                    self.update(uid,"review",0,"Transfer missing. Check tag, category or duplicates")
                continue
            row = matches[0]
            if len(matches)!=1 or row.get("state") in ("error","missingFiles"):
                self.update(uid,"review",0,"Check this transfer in qBittorrent")
                continue
            if row.get("state")=="queuedDL" and not row["progress"]:
                self.update(uid,"queued",0)
                continue
            if row["progress"] < 1 or row.get("amount_left",0) or row["state"] not in (
                    "uploading","stalledUP","queuedUP","pausedUP","stoppedUP","forcedUP"):
                self.update(uid,"downloading",int(100*row["progress"]))
                continue
            self.update(uid,"importing",100)
            try:
                src = book_file(row["content_path"], self.services.root, self.mount)
                if job["epub_only"] and src.suffix.lower() != ".epub":
                    raise Problem("MCP requires EPUB. The downloaded file was not imported.")
                if src.stat().st_size > MAX:
                    raise Problem("Book exceeds the size limit")
                with tempfile.TemporaryDirectory() as tmp:
                    copy = Path(tmp)/("book"+src.suffix.lower())
                    shutil.copyfile(src,copy)
                    validate(copy)
                    self.update(uid,self.services.add(copy),100)
            except Exception as e:
                self.update(uid,"review",100,str(e) if isinstance(e,Problem) else "Check file, path and Calibre")


class DashboardAuth:
    """In-memory dashboard sessions. Device keys are managed by Shelf separately."""
    def __init__(self):
        password = secret("discover_token")
        self.legacy = not os.getenv("ADMIN_PASSWORD")
        if self.legacy and not re.fullmatch("[A-Za-z0-9_-]{24,128}", password):
            raise Problem("Invalid legacy dashboard token")
        if not 12 <= len(password) <= 256:
            raise Problem("Set ADMIN_PASSWORD to a unique 12–256 character password")
        self.password = password.encode()
        self.lock = threading.Lock()
        self.sessions = {}

    def login(self, password):
        if not isinstance(password, str) or not hmac.compare_digest(password.encode(), self.password):
            return None
        token = secrets.token_urlsafe(32)
        with self.lock:
            if len(self.sessions) >= 32:
                del self.sessions[next(iter(self.sessions))]
            self.sessions[("Bearer "+token).encode()] = time.monotonic() + SESSION_SECONDS
        return token

    def authorized(self, header, *, session_only=False):
        if not session_only and self.legacy and hmac.compare_digest(header, b"Bearer "+self.password):
            return True
        with self.lock:
            return self.sessions.get(header, 0) > time.monotonic()

    def logout(self, header):
        with self.lock:
            self.sessions.pop(header, None)


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def do_DELETE(self):
        if self.path in ("/mcp", "/mcp/"):
            return mcp_api.handle(self, Problem)
        self.send_error(404)

    def do_GET(self):
        if self.path in ("/mcp", "/mcp/"):
            return mcp_api.handle(self, Problem)
        if self.path in mcp_api.METADATA and getattr(self.server, "mcp", None):
            return self.reply(self.server.mcp.metadata())
        path = url.urlsplit(self.path).path
        if path in ("/discover", "/discover/"):
            file = STATIC / "index.html"
            mime = "text/html; charset=utf-8"
        elif re.fullmatch(r"/discover/assets/[a-zA-Z0-9_./-]+", path) and ".." not in path:
            file = STATIC / "assets" / path.split("/")[-1]
            mime = {".js":"text/javascript", ".css":"text/css", ".woff2":"font/woff2",
                    ".svg":"image/svg+xml"}.get(file.suffix)
        else:
            return self.send_error(404)
        if not mime or not file.is_file():
            return self.send_error(404)
        body = file.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type",mime)
        self.send_header("Content-Length",str(len(body)))
        self.send_header("Cache-Control","no-cache" if file.name == "index.html" else "public, max-age=86400")
        self.send_header("Content-Security-Policy",
            "default-src 'self'; style-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Referrer-Policy","no-referrer")
        self.end_headers()
        self.wfile.write(body)

    def reply(self, data, code=200, *, cookie=None):
        body = json.dumps(data).encode()
        self.send_response(code)
        if cookie is not None:
            self.send_header("Set-Cookie", f"__Host-localshelf={cookie}; Path=/; Secure; HttpOnly; "
                             f"SameSite=Strict; Max-Age={SESSION_SECONDS if cookie else 0}")
        self.send_header("Content-Type","application/json")
        self.send_header("Cache-Control","no-store")
        self.send_header("Content-Length",str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if self.path in ("/mcp", "/mcp/"):
            return mcp_api.handle(self, Problem)
        try:
            header = self.headers.get("Authorization", "").encode()
            # Require a same-origin custom request header for ambient browser credentials.
            browser = self.headers.get("X-LocalShelf-UI") == "1"
            if browser:
                if header or self.headers.get("Sec-Fetch-Site","same-origin") != "same-origin":
                    return self.reply({"error":"Invalid dashboard request"},403)
                try:
                    cookie = SimpleCookie(self.headers.get("Cookie","")).get("__Host-localshelf")
                    if cookie and re.fullmatch(r"[A-Za-z0-9_-]{43}",cookie.value):
                        header = ("Bearer "+cookie.value).encode()
                except CookieError:
                    pass
            if self.path != PREFIX+"login" and not self.server.auth.authorized(header,session_only=browser):
                if (browser or self.path not in (PREFIX+"search", PREFIX+"request", PREFIX+"requests")
                        or not self.server.shelf.kindle_auth(header)):
                    return self.reply({"error":"Sign in again or check the Kindle key"},401)
            if self.path == PREFIX+"upload":
                lengths = self.headers.get_all("Content-Length") or []
                if (len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,10}",lengths[0])
                        or self.headers.get("Transfer-Encoding")
                        or self.headers.get_content_type() != "application/octet-stream"):
                    raise Problem("Invalid file upload")
                name = url.unquote(self.headers.get("X-File-Name",""))
                if not re.fullmatch(r"[^/\\\x00-\x1f]{1,255}",name):
                    raise Problem("Invalid file name")
                self.connection.settimeout(60)
                return self.reply(self.server.shelf.import_file(name,self.rfile,int(lengths[0])))
            n = int(self.headers.get("Content-Length",0))
            if not 0 < n <= 2048 or self.headers.get_content_type()!="application/json":
                return self.reply({"error":"Invalid request"},400)
            args = json.loads(self.rfile.read(n))
            if not isinstance(args,dict):
                raise Problem("Invalid request")
            shelf = self.server.shelf
            if self.path == PREFIX+"login":
                token = self.server.auth.login(args.get("password"))
                if not token:
                    return self.reply({"error":"Incorrect dashboard password"},401)
                if browser:
                    return self.reply({"signed_in":True},cookie=token)
                answer = {"token":token}
            elif self.path == PREFIX+"logout":
                self.server.auth.logout(header)
                return self.reply({"signed_out":True},cookie="" if browser else None)
            elif self.path == PREFIX+"dashboard":
                answer = shelf.dashboard(args)
            elif self.path == PREFIX+"kindle-key":
                answer = shelf.manage_key(args.get("action"))
            elif self.path == PREFIX+"check":
                answer = shelf.check(args.get("service"))
            elif self.path == PREFIX+"delete":
                answer = shelf.delete_request(args.get("id"))
            elif self.path == PREFIX+"recheck":
                answer = shelf.recheck(args.get("id"))
            elif self.path == PREFIX+"search":
                if args.get("mode") == "books":
                    answer = shelf.books(args.get("query"))
                elif args.get("mode") == "options":
                    answer = shelf.options(args)
                else:
                    answer = shelf.search(args.get("query"))
            elif self.path == PREFIX+"request":
                answer = shelf.request(args.get("id"),args.get("retry_id"))
            elif self.path == PREFIX+"requests":
                answer = shelf.jobs(args.get("ids"), args.get("foreground"))
            else:
                return self.reply({"error":"Unknown action"},404)
        except Problem as exc:
            return self.reply({"error":str(exc)},400)
        except Exception:
            return self.reply({"error":"Service unavailable. Check the configured endpoints."},502)
        self.reply(answer)


def listener(host="0.0.0.0", port=None, secret_dir=Path("/run/secrets")):
    mode = os.getenv("TLS_ENABLED", "true").strip().lower()
    if mode not in ("true", "false"):
        raise Problem("TLS_ENABLED must be true or false")
    ctx = None
    if mode == "true":
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(secret_dir/"tls.crt", secret_dir/"tls.key")
    if port is None:
        port = 8443 if ctx else 8080
    mcp = None
    if any(os.getenv(k) for k in mcp_api.CONFIG):
        if not all(os.getenv(k) for k in mcp_api.CONFIG):
            raise Problem("Configure all MCP variables or leave them all blank")
        resource = endpoint("MCP_PUBLIC_URL")
        issuer = endpoint("MCP_KEYCLOAK_ISSUER")
        if url.urlsplit(resource).path != "/mcp":
            raise Problem("MCP_PUBLIC_URL must end in /mcp on the public HTTPS origin")
        mcp = mcp_api.Keycloak(resource, issuer, os.environ["MCP_CLIENT_ID"],
                               os.environ["MCP_ALLOWED_SUB"],
                               lambda: read(client(), issuer + "/protocol/openid-connect/certs",
                                            headers={"User-Agent": "LocalShelf/1.0"}, timeout=6))
    server = ThreadingHTTPServer((host, port), Handler)
    server.mcp = mcp
    if ctx:
        server.socket = ctx.wrap_socket(server.socket, server_side=True)
    return server


def main():
    os.umask(0o077)
    auth = DashboardAuth()
    shelf = Shelf(Services())
    server = listener()
    server.shelf = shelf
    server.auth = auth

    def worker():
        full = True
        next_full = 0
        while True:
            shelf.wake.clear()
            try:
                if full or time.monotonic() >= next_full:
                    shelf.poll()
                    next_full = time.monotonic() + 30
                else:
                    shelf.poll_torrents()
                shelf.worker_status = "running"
                delay = min(shelf.poll_interval(), max(0, next_full-time.monotonic()))
            except Exception:
                shelf.worker_status = "retrying"
                print("Worker could not refresh transfers. Retrying in 30 seconds.", flush=True)
                delay = 30
            full = shelf.wake.wait(delay)
    threading.Thread(target=worker,daemon=True).start()
    server.serve_forever()


if __name__ == "__main__":
    main()
