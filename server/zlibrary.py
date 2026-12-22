"""Python adaptation of selmant/shelfbridge internal/sources/zlib/search.go.
See SHELFBRIDGE-LICENSE. Use only for material authorized for download.
"""
from html.parser import HTMLParser
import json
import re
import time
import urllib.parse as url
import urllib.request as http
import urllib.error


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


class ZLibrary:
    def __init__(self, base, opener, read, credentials=None):
        self.base, self.opener, self.read = base, opener, read
        self.credentials = credentials

    def session(self):
        client = self.opener()
        if self.credentials:
            email, password = self.credentials
            response = json.loads(self.read(client, self.base + "/rpc.php",
                dict(email=email, password=password, action="login", gg_json_mode="1"),
                {"X-Requested-With":"XMLHttpRequest"}))
            if response.get("errors") or not response.get("response", {}).get("user_id"):
                raise ValueError("Login rejected")
        return client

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
        client = self.session()
        seen = set()
        for page in range(1, 101):
            if self.credentials:
                payload = json.loads(self.read(client, self.base + "/eapi/book/search",
                                               dict(message=query, limit=25, page=page)))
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
                name = str(book.get("filename") or "").split("/")[-1]
                rows.append((dict(title=title, author=book.get("author"), filename=name,
                                  size=int(size) if size.isdecimal() and len(size)<16 else 0,
                                  format=ext, guid=self.base+"/book/"+ident), (ident, ext)))
            if len(seen) == before:
                return
            if rows:
                yield rows
            if self.credentials and len(books) < 25:
                return
            time.sleep(0.5)
        raise ValueError("Page limit reached")

    def download(self, ident, dest, limit):
        if not re.fullmatch("[0-9]{1,20}", ident):
            raise ValueError("Invalid book ID")
        client = self.session()
        address = self.base + "/dl/" + ident
        for _ in range(5):
            try:
                response = client.open(http.Request(address), timeout=45)
            except urllib.error.HTTPError as exc:
                with exc:
                    if exc.code not in (301,302,303,307,308) or not exc.headers.get("Location"):
                        raise
                    address = url.urljoin(address, exc.headers["Location"])
                    if not address.startswith(self.base + "/") or "\\" in address:
                        raise ValueError("Unexpected download origin")
                continue
            with response, dest.open("xb") as out:
                if response.status != 200:
                    raise ValueError("Incomplete response")
                written = 0
                while chunk := response.read(131072):
                    written += len(chunk)
                    if written > limit:
                        raise ValueError("Download too large")
                    out.write(chunk)
                if written != int(response.headers.get("Content-Length", written)):
                    raise ValueError("Incomplete file")
                return
        raise ValueError("Redirect limit")
