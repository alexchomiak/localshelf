"""Single-household Local Shelf connector. No automatic author or feed scans."""
import contextlib
import hashlib
import hmac
from http.cookiejar import CookieJar
import json
import os
from pathlib import Path, PurePosixPath
import re
import secrets
import shutil
import sqlite3
import ssl
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse as url
import urllib.request as http
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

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


def secret(name):
    value = (Path("/run/secrets") / name).read_text().rstrip("\r\n")
    if not value or "\n" in value or "\r" in value:
        raise Problem("Missing or invalid secret file")
    return value


def endpoint(name):
    value = os.environ[name].rstrip("/")
    parts = url.urlsplit(value)
    if (parts.scheme != "https" or not parts.hostname or parts.username is not None
            or parts.query or parts.fragment or "\\" in value):
        raise Problem(name + " must be an HTTPS base URL without credentials")
    return value


class NoRedirect(http.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def client():
    return http.build_opener(http.ProxyHandler({}), NoRedirect(),
                             http.HTTPCookieProcessor(CookieJar()))


def read(opener, address, data=None, headers=None):
    if not address.startswith("https://"):
        raise Problem("HTTPS required")
    if isinstance(data, dict):
        data = url.urlencode(data).encode()
    req = http.Request(address, data=data, headers=headers or {})
    with opener.open(req, timeout=45) as response:
        body = response.read(8 * 1024 * 1024 + 1)
        if len(body) > 8 * 1024 * 1024:
            raise Problem("Upstream response too large")
        return body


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
        self.prowlarr = endpoint("PROWLARR_URL")
        self.qbit = endpoint("QBIT_URL")
        self.calibre = endpoint("CALIBRE_URL")
        self.library = os.environ["CALIBRE_LIBRARY_ID"]
        self.root = PurePosixPath(os.environ["QBIT_DOWNLOAD_ROOT"])
        if not self.root.is_absolute() or self.root == PurePosixPath("/") or ".." in self.root.parts:
            raise Problem("Set a dedicated absolute qBittorrent download root")
        self.category = os.getenv("QBIT_CATEGORY", CATEGORY)
        self.api_key = secret("prowlarr_key")
        self.q_user = secret("qbit_user")
        self.q_pass = secret("qbit_password")
        self.cal_user = secret("calibre_user")
        self.cal_pass = secret("calibre_password")
        self.indexers = [int(i) for i in os.environ["INDEXER_IDS"].split(",")]

    def search(self, term):
        params = {"query": term, "categories": [7020], "indexerIds": self.indexers, "type": "search"}
        result = read(client(), self.prowlarr + "/api/v1/search?" + url.urlencode(params, doseq=True),
                      headers={"X-Api-Key": self.api_key})
        return [(row, source(row, self.prowlarr)) for row in json.loads(result)]

    def qb(self):
        opener = client()
        def call(route, data=None, headers=None):
            return read(opener, self.qbit + "/api/v2/" + route, data,
                        {"Referer": self.qbit + "/", **(headers or {})})
        if call("auth/login", {"username": self.q_user, "password": self.q_pass}).strip() != b"Ok.":
            raise Problem("qBittorrent login failed")
        return call

    def check(self, name):
        if name == "prowlarr":
            body = read(client(), self.prowlarr + "/api/v1/indexer",
                        headers={"X-Api-Key": self.api_key})
            enabled = {x["id"] for x in json.loads(body) if x.get("enable")}
            if not set(self.indexers).issubset(enabled):
                raise Problem("One or more configured indexers are missing or disabled.")
            return "Configured indexers enabled"
        if name == "qbit":
            if self.category not in json.loads(self.qb()("torrents/categories")):
                raise Problem("The configured category is missing.")
            return "Login and category verified"
        if name == "calibre":
            # Same remote CLI and library as import. Read at most one title.
            p = self.calibre_call("list", ["--limit", "1", "--fields", "title"])
            if p.returncode:
                raise Problem("Check the Content Server, library ID and login.")
            return "Library readable"
        raise Problem("Unknown integration")

    def enqueue(self, link, tag):
        qb = self.qb()
        if self.category not in json.loads(qb("torrents/categories")):
            raise Problem("Create the dedicated qBittorrent category first")
        boundary = secrets.token_hex(20)
        body = bytearray()
        def field(name, content, file=False):
            extra = '; filename="book.torrent"\r\nContent-Type: application/x-bittorrent' if file else ""
            body.extend((f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"{extra}\r\n\r\n').encode())
            body.extend(content + b"\r\n")
        field("tags", tag.encode())
        field("category", self.category.encode())
        if link.startswith("magnet:?"):
            field("urls", link.encode())
        else:
            torrent = read(client(), link, headers={"X-Api-Key": self.api_key})
            if not torrent.startswith(b"d") or not torrent.endswith(b"e"):
                raise Problem("Unsupported release response")
            field("torrents", torrent, True)
        body.extend(f"--{boundary}--\r\n".encode())
        reply = qb("torrents/add", bytes(body), {"Content-Type": "multipart/form-data; boundary=" + boundary})
        if reply.strip() not in (b"Ok.", b""):
            raise Problem("qBittorrent rejected this release")

    def transfers(self):
        return json.loads(self.qb()("torrents/info?" + url.urlencode({"category": self.category})))

    def calibre_call(self, action, args):
        cmd = ["calibredb", action, "--with-library", self.calibre + "/#" + self.library,
               "--username", self.cal_user, "--password", "<stdin>", *args]
        return subprocess.run(cmd, input=self.cal_pass + "\n", text=True, capture_output=True,
                              timeout=180, env={**os.environ, "LANG": "C.UTF-8", "CALIBRE_OVERRIDE_LANG": "en"})

    def add(self, path):
        p = self.calibre_call("add", [str(path)])
        if not p.returncode and re.search(r"Added book ids:\s*\d+", p.stdout):
            return "imported"
        if "already exist in the database" in p.stdout + p.stderr:
            return "duplicate"
        raise Problem("Check Calibre import and account permissions")


def validate(path):
    if not 0 < path.stat().st_size <= MAX:
        raise Problem("Book exceeds the size limit or is empty")
    if path.suffix.lower() == ".pdf":
        with path.open("rb") as f:
            if f.read(5) != b"%PDF-":
                raise Problem("Invalid PDF")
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


class Shelf:
    def __init__(self, services, state="/state", mount="/downloads"):
        self.services = services
        self.mount = Path(mount)
        self.db = Path(state) / "requests.sqlite"
        self.cache = {}
        self.lock = threading.Lock()
        self.checks = {}
        self.worker_status = "starting"
        with self.connect() as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS jobs(
                id TEXT PRIMARY KEY, fingerprint TEXT UNIQUE, title TEXT,
                status TEXT, created INTEGER, progress INTEGER, note TEXT)""")
            conn.execute("""CREATE TABLE IF NOT EXISTS kindle_key(
                slot INTEGER PRIMARY KEY CHECK(slot=1), digest BLOB NOT NULL)""")
            conn.execute("UPDATE jobs SET status='review',note='Check Calibre before retrying' WHERE status='importing'")

    @contextlib.contextmanager
    def connect(self):
        with contextlib.closing(sqlite3.connect(self.db, timeout=10)) as conn:
            conn.row_factory = sqlite3.Row
            with conn:
                yield conn

    def search(self, term):
        if not isinstance(term, str) or not 2 <= len(term.strip()) <= 160:
            raise Problem("Enter a title or author")
        releases = self.services.search(term.strip())
        now = time.time()
        results = []
        with self.lock:
            self.cache = {k:v for k,v in self.cache.items() if v[0] > now}
            for row, link in releases:
                size = int(row.get("size") or 0)
                if not link or not 0 < size <= MAX or row.get("rejected"):
                    continue
                key = secrets.token_hex(12)
                title = str(row["title"])[:240]
                identity = str(row.get("infoHash") or row.get("guid") or link)
                fingerprint = hashlib.sha256(identity.encode()).hexdigest()
                self.cache[key] = (now+900, title, fingerprint, link)
                results.append(dict(id=key, title=title, size=size, seeders=int(row.get("seeders") or 0)))
                if len(results) >= 40:
                    break
            while len(self.cache) > 400:
                self.cache.pop(next(iter(self.cache)))
        return {"items": results}

    def request(self, key):
        with self.lock:
            selection = self.cache.get(key)
            if not selection or selection[0] < time.time():
                raise Problem("Selection expired. Search again.")
            _, title, fp, link = selection
            uid = secrets.token_hex(10)
            with self.connect() as db:
                old = db.execute("SELECT id,status FROM jobs WHERE fingerprint=?", (fp,)).fetchone()
                if old:
                    return dict(old)
                db.execute("INSERT INTO jobs VALUES(?,?,?,?,?,?,?)",
                           (uid,fp,title,"submitting",int(time.time()),0,""))
        try:
            self.services.enqueue(link, "ls-"+uid)
        except Exception:
            self.update(uid,"review",0,"Check qBittorrent before resubmitting")
            raise Problem("Could not confirm submission. Check Requests.") from None
        self.update(uid,"queued",0)
        return {"id":uid,"status":"queued"}

    def update(self, uid, status, progress, note=""):
        with self.connect() as db:
            db.execute("UPDATE jobs SET status=?,progress=?,note=? WHERE id=?", (status,progress,note,uid))

    def jobs(self):
        with self.connect() as db:
            return {"items":[dict(j) for j in db.execute(
                "SELECT id,title,status,progress,note FROM jobs ORDER BY rowid DESC LIMIT 50")]}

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
                "SELECT id,title,status,created,progress,note FROM jobs"+where+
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

    def recheck(self, uid):
        if not isinstance(uid,str):
            raise Problem("Select a request to recheck.")
        with self.connect() as db:
            updated = db.execute("UPDATE jobs SET status='queued',note='' WHERE id=? AND status='review'",(uid,))
            if updated.rowcount != 1:
                raise Problem("Only requests awaiting review can be rechecked.")
        return {"status":"queued"}

    def poll(self):
        with self.connect() as db:
            pending = db.execute("SELECT * FROM jobs WHERE status IN ('queued','downloading','submitting')").fetchall()
        if not pending:
            return
        rows = self.services.transfers()
        for job in pending:
            uid = job["id"]
            if job["status"] == "submitting" and time.time()-job["created"] < 180:
                continue
            matches = [r for r in rows if "ls-"+uid in [s.strip() for s in r.get("tags","").split(",")]]
            if not matches:
                if time.time()-job["created"] > 600:
                    self.update(uid,"review",0,"Transfer missing. Check tag, category or duplicates")
                continue
            row = matches[0]
            if len(matches)!=1 or row.get("state") in ("error","missingFiles"):
                self.update(uid,"review",0,"Check this transfer in qBittorrent")
                continue
            if row["progress"] < 1 or row.get("amount_left",0) or row["state"] not in (
                    "uploading","stalledUP","queuedUP","pausedUP","stoppedUP","forcedUP"):
                self.update(uid,"downloading",int(100*row["progress"]))
                continue
            self.update(uid,"importing",100)
            try:
                src = book_file(row["content_path"], self.services.root, self.mount)
                if src.stat().st_size > MAX:
                    raise Problem("Book exceeds the size limit")
                with tempfile.TemporaryDirectory() as tmp:
                    copy = Path(tmp)/("book"+src.suffix.lower())
                    shutil.copyfile(src,copy)
                    validate(copy)
                    self.update(uid,self.services.add(copy),100)
            except Exception as e:
                self.update(uid,"review",100,str(e) if isinstance(e,Problem) else "Check file, path and Calibre")


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def do_GET(self):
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

    def reply(self, data, code=200):
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type","application/json")
        self.send_header("Cache-Control","no-store")
        self.send_header("Content-Length",str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        try:
            header = self.headers.get("Authorization", "").encode()
            if not hmac.compare_digest(header, self.server.auth):
                if (self.path not in (PREFIX+"search", PREFIX+"request", PREFIX+"requests")
                        or not self.server.shelf.kindle_auth(header)):
                    return self.reply({"error":"Check the Discover access token"},401)
            n = int(self.headers.get("Content-Length",0))
            if not 0 < n <= 2048 or self.headers.get_content_type()!="application/json":
                return self.reply({"error":"Invalid request"},400)
            args = json.loads(self.rfile.read(n))
            if not isinstance(args,dict):
                raise Problem("Invalid request")
            shelf = self.server.shelf
            if self.path == PREFIX+"dashboard":
                answer = shelf.dashboard(args)
            elif self.path == PREFIX+"kindle-key":
                answer = shelf.manage_key(args.get("action"))
            elif self.path == PREFIX+"check":
                answer = shelf.check(args.get("service"))
            elif self.path == PREFIX+"recheck":
                answer = shelf.recheck(args.get("id"))
            elif self.path == PREFIX+"search":
                answer = shelf.search(args.get("query"))
            elif self.path == PREFIX+"request":
                answer = shelf.request(args.get("id"))
            elif self.path == PREFIX+"requests":
                answer = shelf.jobs()
            else:
                return self.reply({"error":"Unknown action"},404)
        except Problem as exc:
            return self.reply({"error":str(exc)},400)
        except Exception:
            return self.reply({"error":"Service unavailable. Check the configured endpoints."},502)
        self.reply(answer)


def main():
    os.umask(0o077)
    token = secret("discover_token")
    if not re.fullmatch("[A-Za-z0-9_-]{24,128}", token):
        raise Problem("Set a 24–128 character random URL-safe token")
    shelf = Shelf(Services())
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain("/run/secrets/tls.crt","/run/secrets/tls.key")
    server = ThreadingHTTPServer(("0.0.0.0",8443),Handler)
    server.socket = ctx.wrap_socket(server.socket, server_side=True)
    server.shelf = shelf
    server.auth = ("Bearer "+token).encode()

    def worker():
        while True:
            try:
                shelf.poll()
                shelf.worker_status = "running"
            except Exception:
                shelf.worker_status = "retrying"
                print("Worker could not refresh transfers. Retrying in 30 seconds.")
            time.sleep(30)
    threading.Thread(target=worker,daemon=True).start()
    server.serve_forever()


if __name__ == "__main__":
    main()
