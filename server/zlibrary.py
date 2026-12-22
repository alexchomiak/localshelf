"""Python adaptation of selmant/shelfbridge internal/sources/zlib/search.go.
See SHELFBRIDGE-LICENSE. Use only for material authorized for download.
"""
from html.parser import HTMLParser
from http.cookies import SimpleCookie
import ipaddress
import json
import socket
import http.client as http_client
import re
import time
import threading
import urllib.parse as url
import urllib.request as http
import urllib.error


USER_AGENT = "LocalShelf/1.0"


class DownloadProblem(ValueError):
    """Only fixed messages suitable for the request history."""


class PublicHTTPS(http_client.HTTPSConnection):
    """Connect to a validated public IP, keeping hostname-based TLS verification."""
    def connect(self):
        if self.port != 443:
            raise DownloadProblem("Unsupported file server port")
        addresses = socket.getaddrinfo(self.host, 443, type=socket.SOCK_STREAM)
        for *_, addr in addresses:
            ip = ipaddress.ip_address(addr[0])
            if not ip.is_global or ip.is_multicast or ip.is_reserved:
                raise DownloadProblem("Unsafe file server address")
        def dial(target, timeout, source_address=None):
            last = None
            for *_, addr in addresses:
                try:
                    return socket.create_connection((addr[0],443),timeout,source_address)
                except OSError as exc:
                    last = exc
            raise last or OSError("No file server address")
        self._create_connection = dial
        super().connect()


class FileHandler(http.HTTPSHandler):
    def https_open(self, request):
        return self.do_open(PublicHTTPS,request)


class NoFileRedirect(http.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class Cards(HTMLParser):
    def __init__(self):
        super().__init__()
        self.books = []
        self.card = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "z-bookcard" or "data-book_id" in a or "book-item" in (a.get("class") or "").split():
            self.card = dict(id=a.get("data-book_id") or a.get("id"), title=a.get("title") or "",
                             author=a.get("author") or "", extension=a.get("extension") or "",
                             filename=a.get("filename") or "", filesize=a.get("filesize") or 0)
            self.books.append(self.card)
            self.field = None
        elif self.card:
            labels = (a.get("class") or "").split() + [tag, a.get("slot")]
            for field, names in (("title", ("book-title","title","h3")), ("author", ("book-author","authors","author"))):
                if any(s in labels for s in names):
                    self.field = (field, tag)
                    self.card[field] = ""

    def handle_data(self, text):
        if self.card and self.field:
            self.card[self.field[0]] += text

    def handle_endtag(self, tag):
        if self.card and self.field and self.field[1] == tag:
            self.field = None
        if tag == "z-bookcard":
            self.card = None


class MissingSession(ValueError):
    """The cookie jar no longer has both account cookies for the API."""


class AccountHeaders(http.BaseHandler):
    # Run after HTTPCookieProcessor so only cookies valid for this request qualify.
    handler_order = 550

    def __init__(self, base):
        self.prefix = base + "/eapi/"

    def https_request(self, request):
        if request.full_url.startswith(self.prefix):
            cookies = SimpleCookie(request.get_header("Cookie", ""))
            for name in ("remix_userid", "remix_userkey"):
                if name not in cookies:
                    raise MissingSession("Login rejected")
                request.add_unredirected_header(name.replace("_", "-"), cookies[name].value)
        return request


class ZLibrary:
    def __init__(self, base, opener, read, credentials=None):
        self.base, self.opener, self.read = base, opener, read
        self.credentials = credentials
        self._lock = threading.RLock()
        self._client = None
        self._retry_after = 0

    def api_request(self, client, path, form=None):
        address = self.base + path
        for attempt in range(2):
            try:
                body = self.read(client, address, form, {"User-Agent": USER_AGENT})
                return json.loads(body)
            except urllib.error.HTTPError as exc:
                with exc:
                    # Replay only a method-preserving redirect to this exact URL.
                    location = exc.headers.get("Location")
                    if (attempt == 0 and exc.code in (307, 308) and location
                            and url.urljoin(address, location) == address):
                        continue
                    if path == "/rpc.php":
                        exc.provider_stage = "login"
                    elif path == "/eapi/user/profile":
                        exc.provider_stage = "profile check"
                    elif path.endswith("/file"):
                        exc.provider_stage = "file authorization after login"
                    raise

    def session(self):
        if not self.credentials:
            return self.opener()
        with self._lock:
            if self._client is not None:
                return self._client
            if time.monotonic() < self._retry_after:
                raise ValueError("Login cooldown")
            try:
                self._client = self._login()
            except Exception:
                self._retry_after = time.monotonic() + 60
                raise
            return self._client

    def _login(self):
        client = self.opener()
        client.add_handler(AccountHeaders(self.base))
        email, password = self.credentials
        response = self.api_request(client, "/rpc.php", {
            "action": "login", "email": email, "password": password,
            "site_mode": "books", "gg_json_mode": "1", "isSingleLogin": "1",
            "isModal": "true", "redirectUrl": "",
        })
        result = response.get("response")
        if response.get("errors") or not isinstance(result, dict) or result.get("validationError"):
            raise ValueError("Login rejected")
        profile = self.api_request(client, "/eapi/user/profile")
        if profile.get("success") != 1 or not isinstance(profile.get("user"), dict):
            raise ValueError("Login rejected")
        return client

    def _account_request(self, path, *args):
        # Serialize access to the shared opener. Only refresh an existing session
        # on explicit authentication failure, never on quota or permission errors.
        with self._lock:
            for attempt in range(2):
                cached = self._client is not None
                client = self.session()
                try:
                    return client, self.api_request(client, path, *args)
                except (MissingSession, urllib.error.HTTPError) as exc:
                    if isinstance(exc, urllib.error.HTTPError) and exc.code != 401:
                        raise
                    self._client = None
                    if not cached or attempt:
                        self._retry_after = time.monotonic() + 60
                        raise

    def search_html(self, client, path):
        # Some hosts set a session cookie and redirect once to the identical search URL.
        for attempt in range(2):
            try:
                return self.read(client, path)
            except urllib.error.HTTPError as exc:
                with exc:
                    if attempt == 0 and exc.code in (302, 307) and exc.headers.get("Location") == path:
                        continue
                    if exc.code in (403, 503) and b"checking your browser" in exc.read(65536).lower():
                        raise ValueError("Browser check required") from None
                    raise

    def pages(self, query):
        if not self.credentials:
            client = self.session()
        seen = set()
        for page in range(1, 101):
            if self.credentials:
                form = url.urlencode({"message": query, "page": page, "limit": 25,
                                      "extensions[]": ["epub", "pdf"]}, doseq=True).encode()
                _, payload = self._account_request("/eapi/book/search", form)
                if payload.get("success") != 1 or not isinstance(payload.get("books"), list):
                    raise ValueError("Search rejected")
                books = payload["books"]
            else:
                path = self.base + "/s/" + url.quote(query, safe="") + "?page=" + str(page)
                parser = Cards()
                parser.feed(self.search_html(client, path).decode("utf-8", "replace"))
                books = parser.books
            if not books:
                return
            before = len(seen)
            rows = []
            for book in books:
                ident = str(book.get("id", ""))
                if not re.fullmatch("[0-9]{1,20}", ident) or ident in seen:
                    continue
                seen.add(ident)
                ext = str(book.get("extension") or "").lower().strip(". ")
                title = str(book.get("title") or "").strip()
                if ext not in ("epub", "pdf") or not title:
                    continue
                size = str(book.get("filesize") or "0")
                reference = ident
                if self.credentials:
                    key = book.get("hash")
                    if not isinstance(key,str) or not re.fullmatch(r"[a-zA-Z0-9]{1,128}",key):
                        continue
                    reference += ":" + key
                name = str(book.get("filename") or "").split("/")[-1]
                rows.append((dict(title=title, author=book.get("author"), filename=name,
                                  size=int(size) if size.isdecimal() and len(size)<16 else 0,
                                  format=ext, guid=self.base+"/book/"+ident), (reference, ext)))
            if len(seen) == before:
                return
            if rows:
                yield rows
            if self.credentials:
                pagination = payload.get("pagination") or {}
                if "next" in pagination:
                    if not pagination["next"]:
                        return
                elif len(books) < 25:
                    return
            time.sleep(0.5)
        raise ValueError("Page limit reached")

    def download(self, reference, dest, limit):
        ident, _, key = reference.partition(":")
        if not re.fullmatch(r"[0-9]{1,20}", ident):
            raise DownloadProblem("Invalid book reference. Search again.")
        if self.credentials and not re.fullmatch(r"[a-zA-Z0-9]{1,128}",key):
            raise DownloadProblem("Missing book reference. Select the file again in Add Book.")
        if self.credentials:
            client, result = self._account_request(f"/eapi/book/{ident}/{key}/file")
            file = result.get("file")
            if result.get("success") != 1 or not isinstance(file,dict):
                raise DownloadProblem("Z-Library declined the file request. Check access and quota.")
            if file.get("allowDownload") in (False, 0, "0"):
                raise DownloadProblem("Z-Library disallowed the download. Check access and quota.")
            if file.get("extension") and str(file["extension"]).lower() != dest.suffix[1:].lower():
                raise DownloadProblem("Z-Library returned a different format. Select another file.")
            link = file.get("downloadLink")
            if not isinstance(link,str) or not link.strip():
                raise DownloadProblem("Z-Library returned no download link. Check your quota.")
            address = url.urljoin(self.base + "/",link)
        else:
            client = self.session()
            address = self.base + "/dl/" + ident
        # Only the authenticated API can authorize a public file host. A separate
        # opener never receives the account's cookie jar or API headers.
        external = None
        for _ in range(5):
            parts = url.urlsplit(address)
            if (parts.scheme != "https" or not parts.hostname or parts.username is not None
                    or re.search(r"[\s\\\x00-\x1f]", address)):
                raise DownloadProblem("Invalid HTTPS download link")
            if not address.startswith(self.base + "/"):
                if not self.credentials:
                    raise DownloadProblem("Unexpected download origin")
                if external is None:
                    external = http.build_opener(http.ProxyHandler({}),NoFileRedirect(),FileHandler())
            try:
                request = http.Request(address, headers={"User-Agent":USER_AGENT})
                if external is not None:
                    response = external.open(request,timeout=45)
                else:
                    with self._lock:
                        response = client.open(request,timeout=45)
            except urllib.error.HTTPError as exc:
                with exc:
                    if exc.code not in (301,302,303,307,308) or not exc.headers.get("Location"):
                        if not self.credentials:
                            exc.provider_stage = "anonymous file transfer"
                        elif external is not None:
                            exc.provider_stage = "external file transfer after login"
                        else:
                            exc.provider_stage = "file transfer after login"
                        raise
                    address = url.urljoin(address,exc.headers["Location"])
                continue
            with response, dest.open("xb") as out:
                if response.status != 200:
                    raise DownloadProblem("Incomplete file response")
                if response.headers.get_content_type() in ("text/html","application/json"):
                    raise DownloadProblem("Z-Library returned a web page or error instead of a book")
                written = 0
                while chunk := response.read(131072):
                    written += len(chunk)
                    if written > limit:
                        raise DownloadProblem("Book exceeds the size limit")
                    out.write(chunk)
                if not written or written != int(response.headers.get("Content-Length", written)):
                    raise DownloadProblem("Incomplete book file")
                return
        raise DownloadProblem("Too many file redirects")
