import io
from email.message import Message
import json
import os
import shutil
import subprocess
import tempfile
import ssl
import threading
import urllib.error
import urllib.request
import unittest
import zipfile
from pathlib import Path, PurePosixPath
from unittest.mock import patch

from server import bridge as b


def epub(path):
    with zipfile.ZipFile(path, "w") as f:
        f.writestr("mimetype", "application/epub+zip")
        f.writestr("META-INF/container.xml", '''<?xml version="1.0"?>
        <container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
        <rootfiles><rootfile full-path="content.opf" media-type="application/oebps-package+xml"/></rootfiles>
        </container>''')
        f.writestr("content.opf", '''<package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="id">
        <metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Test Orchard</dc:title>
        <dc:creator>Sample Writer</dc:creator><dc:identifier id="id">test-id</dc:identifier>
        <dc:language>en</dc:language></metadata>
        <manifest><item id="text" href="text.xhtml" media-type="application/xhtml+xml"/></manifest>
        <spine><itemref idref="text"/></spine></package>''')
        f.writestr("text.xhtml", '<html xmlns="http://www.w3.org/1999/xhtml"><body>Fixture</body></html>')


class Fake:
    root = PurePosixPath("/data/books")

    def __init__(self):
        self.tags = []
        self.imports = 0
        self.progress = 0.5

    def search(self, term):
        return [({"size": 1500, "title":"Test Orchard","guid":"stable"}, "magnet:?xt=urn:btih:sample")]

    def enqueue(self, link, tag):
        self.tags.append(tag)

    def transfers(self):
        return [dict(tags=self.tags[0],progress=self.progress,state="stalledUP",
                     content_path="/data/books/test.epub")]

    def add_with_id(self, path):
        return self.add(path), "57"

    def add(self, path):
        self.imports += 1
        assert path.name=="book.epub"
        return "imported"


class Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.api = Fake()
        self.s = b.Shelf(self.api,self.path,self.path)
        self.id = self.s.search("Orchard")["items"][0]["id"]

    def test_library_pages(self):
        services = b.Services.__new__(b.Services)
        rows = [{"id":2*i, "title":str(i), "authors":"Writer", "path":"private"} for i in range(1,32)]
        with patch.object(services, "calibre_call", return_value=subprocess.CompletedProcess([],0,json.dumps(rows))):
            page = services.library_search()
            self.assertEqual(len(page["items"]),30)
            self.assertTrue(page["more"])
            self.assertEqual(page["cursor"],"60")
            self.assertNotIn("path",page["items"][0])

    def test_mcp_tools(self):
        def rpc(method, params=None):
            return b.mcp_api.rpc(dict(jsonrpc="2.0",id=1,method=method,params=params or {}),self.s,b.Problem)
        def call(name,**args):
            return rpc("tools/call",dict(name=name,arguments=args))
        tools=rpc("tools/list")["result"]["tools"]
        self.assertEqual(len(tools),5)
        self.assertEqual([t["name"] for t in tools if not t["annotations"]["readOnlyHint"]],["request_book"])
        self.assertEqual(rpc("unsupported")["error"]["code"],-32601)
        self.assertEqual(call("search_library",cursor="1 or formats:PDF")["error"]["code"],-32602)
        with patch.object(self.api, "library_search", create=True, return_value={"items": [], "more": False}) as lookup:
            self.assertFalse(call("search_library")["result"]["isError"])
            lookup.assert_called_once_with(None, None)
            call("search_library",query="Writer",cursor="42")
            lookup.assert_called_with("Writer", "42")
        self.assertEqual(call("delete")["error"]["code"],-32602)
        self.assertEqual(call("list_book_options",query="Test",cursor="a"*32)["error"]["code"],-32602)
        self.assertEqual(call("request_book",option_id="https://example.org/file")["error"]["code"],-32602)
        self.assertTrue(call("request_book",option_id=self.id)["result"]["isError"])
        self.assertFalse(self.api.tags)
        with patch.object(b,"read",return_value=b'{"docs":[{"title":"Test","author_name":["Sample"]}]}'):
            self.assertEqual(call("search_books",query="Test")["result"]["structuredContent"]["items"][0]["query"],"Test Sample")
        class Direct:
            base="https://fixture.example"
            def pages(self,term):
                yield [({"title":"PDF","format":"pdf","guid":"pdf"},("11","pdf")),
                       ({"title":"Direct","format":"epub","guid":"epub"},("12","epub"))]
        self.api.zlib=Direct()
        rows=[({"title":title,"size":42},"magnet:?xt=urn:btih:PRIVATE"+str(i)) for i,title in
              enumerate(["Unknown","Book [PDF]","Book EPUB + MOBI","Book.epub.pdf","Book EPUB AZW3"])]
        rows.extend([({"title":"Book [EPUB]","size":42,"guid":"epub"+str(i)},"magnet:?xt=urn:btih:PRIVATE")
                     for i in range(65)])
        self.api.search=lambda term:rows
        batch=call("list_book_options",query="Test")["result"]["structuredContent"]
        items=[]
        for _ in range(10):
            items.extend(batch["items"])
            if not batch["more"]:
                break
            batch=call("list_book_options",cursor=batch["cursor"])["result"]["structuredContent"]
        self.assertEqual(len(items),66)
        self.assertTrue(all(item["format"]=="epub" for item in items))
        self.assertNotIn("PRIVATE",str(items))
        self.assertNotIn("cursor",batch)
        option=next(row["id"] for row in items if row["source"]=="Prowlarr")
        self.assertIsNone(b.mcp_api.rpc(dict(jsonrpc="2.0",method="tools/call",
                          params=dict(name="request_book",arguments=dict(option_id=option))),self.s,b.Problem))
        self.assertFalse(self.api.tags)
        request=call("request_book",option_id=option)["result"]["structuredContent"]
        self.assertEqual(request["status"],"queued")
        self.assertEqual(call("request_book",option_id=option)["result"]["structuredContent"],request)
        self.assertEqual(len(self.api.tags),1)
        self.assertEqual(call("get_request",request_id=request["id"])["result"]["structuredContent"]["status"],"queued")
        # An indexer can mislabel a PDF. Enforce the import rule even after restart.
        (self.path/"test.pdf").write_bytes(b"%PDF-1.4\n%%EOF")
        self.s=b.Shelf(self.api,self.path,self.path)
        with patch.object(self.api,"transfers",return_value=[dict(tags=self.api.tags[0],progress=1,
                         state="stalledUP",content_path="/data/books/test.pdf")]):
            self.s.poll()
        self.assertIn("requires EPUB",self.s.jobs()["items"][0]["note"])
        self.assertEqual(self.api.imports,0)

    def check_mcp_https(self,server,trust):
        import time
        import jwt
        from cryptography.hazmat.primitives.asymmetric import rsa
        base=f"https://127.0.0.1:{server.server_port}"
        resource,issuer=base+"/mcp","https://fixture.example/realms/test"
        def send(payload=None,headers=None,path="/mcp"):
            request=urllib.request.Request(base+path,headers={"Content-Type":"application/json",**(headers or {})},
                                            data=json.dumps(payload).encode() if payload is not None else None)
            with urllib.request.urlopen(request,context=trust,timeout=5) as response:
                return response.status,json.load(response) if response.status==200 else None
        def rejected(code,*args,**kwargs):
            with self.assertRaises(urllib.error.HTTPError) as exc:
                send(*args,**kwargs)
            self.assertEqual(exc.exception.code,code)
            return exc.exception.headers
        rejected(404,{})
        key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
        jwk=json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
        config = dict(MCP_PUBLIC_URL=resource, MCP_KEYCLOAK_ISSUER=issuer,
                      MCP_CLIENT_ID="chatgpt", MCP_ALLOWED_SUB="owner")
        with patch.dict(os.environ, config, clear=True), b.listener("127.0.0.1", 0, self.path) as configured:
            server.mcp = configured.mcp
        def certs(req, timeout):
            self.assertEqual(req.full_url, issuer + "/protocol/openid-connect/certs")
            self.assertEqual(timeout, 6)
            self.assertFalse(req.has_header("Authorization"))
            if req.get_header("User-agent") != "LocalShelf/1.0":
                raise urllib.error.HTTPError(req.full_url, 403, "private-error", {}, None)
            return io.BytesIO(json.dumps({"keys":[dict(jwk,kid="fixture")]}).encode())
        log = "localshelf.mcp.auth"
        def diagnostic(reason):
            self.assertEqual([r.getMessage() for r in captured.records],
                             ["localshelf.mcp.auth reason=" + reason])
        for path in b.mcp_api.METADATA:
            self.assertEqual(send(path=path)[1]["resource"],resource)
        with self.assertLogs(log) as captured:
            self.assertIn("resource_metadata",rejected(401,{})["WWW-Authenticate"])
        diagnostic("missing_authorization")
        def auth(**overrides):
            claims=dict(iss=issuer,aud=[resource],exp=int(time.time())+90,iat=int(time.time()),
                        azp="chatgpt",typ="Bearer",sub="owner",scope="openid localshelf")
            token=jwt.encode(dict(claims,**overrides),key,algorithm="RS256",headers={"kid":"fixture"})
            return {"Authorization":"Bearer "+token}
        headers=auth()
        # Exercise the real listener callback and urllib request construction offline.
        with patch.object(b.http.OpenerDirector, "open", side_effect=certs):
            with self.assertRaises(urllib.error.HTTPError):
                b.read(b.client(), issuer + "/protocol/openid-connect/certs", timeout=6)
            self.assertTrue(server.mcp.authorized(headers["Authorization"]))
        for invalid, reason in [
            (dict(aud="other"), "invalid_audience"), (dict(iss="other"), "invalid_issuer"),
            (dict(exp=1), "expired_token"), (dict(sub="other"), "invalid_subject"),
            (dict(azp="other"), "invalid_client"), (dict(scope="openid"), "missing_scope"),
            (dict(typ="ID"), "invalid_token_type"), (dict(nbf=int(time.time())+600), "token_not_yet_valid"),
        ]:
            with self.assertLogs(log) as captured:
                rejected(401,{},auth(**invalid))
            diagnostic(reason)
        wrong_key = rsa.generate_private_key(public_exponent=65537,key_size=2048)
        invalid = jwt.encode({}, wrong_key, algorithm="RS256", headers={"kid":"fixture"})
        with self.assertLogs(log) as captured:
            rejected(401,{},{"Authorization":"Bearer "+invalid})
        diagnostic("invalid_signature")
        for failure, reason in [
            (urllib.error.HTTPError("https://private.invalid",403,"private-error",{},None),
             "jwks_http_error status=403"),
            (TimeoutError("private-error"), "jwks_fetch_failed"),
            (b"private-invalid-json", "jwks_invalid"),
            (b'{"keys":[]}', "jwks_no_compatible_keys"),
        ]:
            server.mcp.keys.clear()
            server.mcp.refresh_after = server.mcp.expires = 0
            with patch.object(server.mcp, "fetch_keys") as fetch, self.assertLogs(log) as captured:
                if isinstance(failure, Exception):
                    fetch.side_effect = failure
                else:
                    fetch.return_value = failure
                rejected(401,{},headers)
            diagnostic(reason)
        server.mcp.refresh_after = 0
        with patch.object(b.http.OpenerDirector, "open", side_effect=certs):
            self.assertTrue(server.mcp.authorized(headers["Authorization"]))
        rejected(403,{},dict(headers,Origin="https://other.example"))
        rejected(405,headers=headers)
        rejected(400,{},dict(headers,**{"MCP-Protocol-Version":"unknown"}))
        msg=dict(jsonrpc="2.0",id="init",method="initialize",params={"protocolVersion":"2025-11-25"})
        self.assertEqual(send(msg,headers)[1]["result"]["protocolVersion"],"2025-11-25")
        self.assertEqual(send(dict(jsonrpc="2.0",method="notifications/initialized"),headers)[0],202)
        self.assertEqual(len(send(dict(msg,method="tools/list",params={}),headers)[1]["result"]["tools"]),5)
        rejected(401,{},headers,"/discover/api/dashboard")

    def test_tls_defaults(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(FileNotFoundError):
                b.listener("127.0.0.1", 0, self.path)
            os.environ["TLS_ENABLED"] = "fales"
            with self.assertRaises(b.Problem):
                b.listener("127.0.0.1", 0, self.path)

    @unittest.skipUnless(os.getenv("RUN_CALIBRE_TEST"),"Docker proxy test")
    def test_private_proxy(self):
        with patch.dict(os.environ, {"TLS_ENABLED":"false", "QBIT_URL":"http://qbit.test"}):
            with self.assertRaises(b.Problem):
                b.endpoint("QBIT_URL")
            server=b.listener("127.0.0.1", 0, self.path)
        with patch.dict(os.environ,{"ADMIN_PASSWORD":"fixture-password"}):
            server.auth=b.DashboardAuth()
        server.shelf=self.s
        threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base="http://127.0.0.1:%d/discover/"%server.server_port
        headers={"Content-Type":"application/json"}
        for proto in ("", "http", "http, https", "https"):
            req=urllib.request.Request(base,headers={"X-Forwarded-Proto":proto} if proto else {})
            with urllib.request.urlopen(req,timeout=5) as res:
                self.assertIn(b"<title>Local Shelf</title>",res.read())
        req=urllib.request.Request(base+"api/requests",data=b"{}",headers=headers)
        with self.assertRaises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(req,timeout=5)
        self.assertEqual(error.exception.code,401)
        login=urllib.request.Request(base+"api/login",data=b'{"password":"fixture-password"}',headers=headers)
        with urllib.request.urlopen(login,timeout=5) as res:
            req.add_header("Authorization","Bearer "+json.load(res)["token"])
        with urllib.request.urlopen(req,timeout=5) as res:
            self.assertEqual(json.load(res)["items"],[])

    @unittest.skipUnless(os.getenv("RUN_CALIBRE_TEST"),"Docker loopback test")
    def test_tls_api(self):
        cert, key = self.path/"test.crt", self.path/"test.key"
        subprocess.run(["openssl","req","-x509","-newkey","rsa:2048","-nodes",
                        "-subj","/CN=localhost","-addext","subjectAltName=IP:127.0.0.1",
                        "-days","1","-keyout",str(key),"-out",str(cert)],check=True,capture_output=True)
        cert.rename(self.path/"tls.crt")
        key.rename(self.path/"tls.key")
        cert = self.path/"tls.crt"
        with patch.dict(os.environ, {}, clear=True):
            server=b.listener("127.0.0.1", 0, self.path)
        with patch.dict(os.environ,{"ADMIN_PASSWORD":"fixture-password"}):
            server.auth=b.DashboardAuth()
        server.shelf=self.s
        threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        trust=ssl.create_default_context(cafile=str(cert))
        self.check_mcp_https(server,trust)
        session="Bearer "+server.auth.login("fixture-password")
        def call(action,payload,auth=session):
            req=urllib.request.Request("https://127.0.0.1:%d/discover/api/"%server.server_port+action,
                data=json.dumps(payload).encode(),headers={"Authorization":auth,"Content-Type":"application/json"})
            with urllib.request.urlopen(req,context=trust,timeout=5) as response:
                return json.load(response)
        with self.assertRaises(urllib.error.HTTPError) as e:
            call("search",{"query":"Sample"},"Bearer incorrect")
        self.assertEqual(e.exception.code,401)
        with self.assertRaises(urllib.error.HTTPError) as denied:
            call("login", {"password":"incorrect"}, "")
        self.assertEqual(denied.exception.code,401)
        def ui(route, cookie="", browser=True, payload=None):
            headers={"Content-Type":"application/json","Cookie":cookie}
            if browser:
                headers["X-LocalShelf-UI"]="1"
            req=urllib.request.Request(f"https://127.0.0.1:{server.server_port}/discover/api/"+route,
                                       data=json.dumps(payload or {}).encode(),headers=headers)
            with urllib.request.urlopen(req,context=trust,timeout=5) as res:
                return json.load(res),res.headers.get("Set-Cookie","")
        result, raw = ui("login",payload={"password":"fixture-password"})
        self.assertEqual(result,{"signed_in":True})
        for flag in ("Secure","HttpOnly","SameSite=Strict","Path=/","Max-Age=43200"):
            self.assertIn(flag,raw)
        cookie = raw.split(";")[0]
        self.assertIn("counts",ui("dashboard",cookie)[0])
        with self.assertRaises(urllib.error.HTTPError) as denied:
            ui("dashboard",cookie,False)
        self.assertEqual(denied.exception.code,401)
        self.assertIn("Max-Age=0",ui("logout",cookie)[1])
        with self.assertRaises(urllib.error.HTTPError) as denied:
            ui("dashboard",cookie)
        self.assertEqual(denied.exception.code,401)
        admin="Bearer "+call("login",{"password":"fixture-password"}, "")["token"]
        self.assertIn("counts",call("dashboard",{},admin))
        call("logout",{},admin)
        with self.assertRaises(urllib.error.HTTPError) as denied:
            call("dashboard",{},admin)
        self.assertEqual(denied.exception.code,401)
        key=call("search",{"query":"Sample"})["items"][0]["id"]
        self.assertEqual(call("request",{"id":key})["status"],"queued")
        self.assertEqual(call("requests",{})["items"][0]["title"],"Test Orchard")

        base = "https://127.0.0.1:%d/discover/" % server.server_port
        with urllib.request.urlopen(base, context=trust) as response:
            self.assertIn("frame-ancestors 'none'", response.headers["Content-Security-Policy"])
            js = response.read().decode().split('src="/discover/')[1].split('"')[0]
        with urllib.request.urlopen(base + js, context=trust) as response:
            self.assertEqual(response.headers.get_content_type(), "text/javascript")
            self.assertTrue(response.read())
        self.assertEqual(call("dashboard", {})["counts"]["active"], 1)
        for action in ("dashboard", "check", "recheck"):
            with self.assertRaises(urllib.error.HTTPError) as denied:
                call(action, {}, "Bearer wrong")
            self.assertEqual(denied.exception.code, 401)

        key = call("kindle-key", {"action":"generate"})["key"]
        device = "Bearer " + key
        self.assertTrue(call("dashboard", {})["kindle_enabled"])
        self.assertNotIn(key, str(call("dashboard", {})))
        selection = call("search", {"query":"Sample"}, device)["items"][0]["id"]
        call("request", {"id":selection}, device)
        self.assertTrue(call("requests", {}, device)["items"])
        for route in ("dashboard", "kindle-key", "check", "recheck"):
            with self.assertRaises(urllib.error.HTTPError) as denied:
                call(route, {"action":"generate"}, device)
            self.assertEqual(denied.exception.code, 401)
        path = self.path / "fixture.epub"
        epub(path)
        def upload(auth, name="Shelf%20book.epub"):
            req=urllib.request.Request(base+"api/upload",data=path.read_bytes(), headers={
                "Authorization":auth,"Content-Type":"application/octet-stream","X-File-Name":name})
            with urllib.request.urlopen(req,context=trust,timeout=10) as res:
                return json.load(res)
        with self.assertRaises(urllib.error.HTTPError) as denied:
            upload(device)
        self.assertEqual(denied.exception.code,401)
        with self.assertRaises(urllib.error.HTTPError) as invalid:
            upload(session,"..%2Fbook.epub")
        self.assertEqual(invalid.exception.code,400)
        self.assertEqual(upload(session)["status"],"imported")
        self.assertTrue(upload(session)["existing"])
        row=call("requests",{},device)["items"][0]
        self.assertEqual((row["title"],row["status"],row["local_file"]),("Shelf book","imported",1))
        with self.assertRaises(urllib.error.HTTPError) as denied:
            call("delete",{"id":row["id"]},device)
        self.assertEqual(denied.exception.code,401)
        self.assertTrue(call("delete",{"id":row["id"]})["deleted"])
        self.assertFalse(call("requests",{"ids":[row["id"]]},device)["items"])
        call("kindle-key", {"action":"revoke"})
        with self.assertRaises(urllib.error.HTTPError) as denied:
            call("requests", {}, device)
        self.assertEqual(denied.exception.code, 401)

    def test_inbox(self):
        folder = self.path / "inbox"
        folder.mkdir()
        self.s.inbox = folder
        path = folder / "Sample.epub"
        path.write_bytes(b"working")
        (folder / "linked.epub").symlink_to(path)
        (folder / "part.epub.crdownload").write_bytes(b"partial")
        self.s.poll()
        epub(path)
        self.s.poll()
        self.assertEqual(self.s.jobs()["items"],[])
        self.s.poll()
        self.assertEqual(self.api.imports,1)
        original = path.read_bytes()
        path.rename(folder / "New name.epub")
        restarted = b.Shelf(self.api,self.path,self.path)
        restarted.inbox = folder
        restarted.poll()
        restarted.poll()
        result = restarted.import_file("again.epub",io.BytesIO(original),len(original))
        self.assertTrue(result["existing"])
        self.assertEqual(self.api.imports,1)
        self.assertEqual(len(restarted.jobs()["items"]),1)
        self.assertEqual((folder / "New name.epub").read_bytes(),original)

        restarted.delete_request(result["id"])
        again = b.Shelf(self.api,self.path,self.path)
        again.inbox = folder
        again.poll()
        again.poll()
        self.assertEqual(self.api.imports,1)
        self.assertFalse(again.jobs()["items"])
        self.assertEqual((folder / "New name.epub").read_bytes(),original)

    def test_delete_request(self):
        uid = self.s.request(self.id)["id"]
        for status in ("queued","submitting","downloading","importing"):
            self.s.update(uid,status,0)
            with self.assertRaisesRegex(b.Problem,"Active"):
                self.s.delete_request(uid)
        self.s.update(uid,"review",0)
        self.s.delete_request(uid)
        self.assertEqual(self.api.tags,["ls-"+uid])
        self.assertEqual(self.s.dashboard({})["counts"]["all"],0)
        with self.assertRaises(b.Problem):
            self.s.delete_request(uid)
        self.api.zlib = b.ZLibrary("https://fixture.example",b.client,b.read)
        key=self.s.selection("Z-Library",{"title":"Sample","guid":"sample"},("123","epub"),set())["id"]
        for status in ("imported","duplicate"):
            uid=self.s.request(key)["id"]
            self.s.update(uid,status,100,calibre_id="57")
            self.s.delete_request(uid)
            with self.s.connect() as db:
                for table in ("jobs","direct_books","calibre_imports"):
                    self.assertIsNone(db.execute("SELECT 1 FROM "+table).fetchone())

    def test_inbox_partial_pdf(self):
        self.s.inbox = self.path / "inbox"
        self.s.inbox.mkdir()
        path = self.s.inbox / "Sample.PDF"
        path.write_bytes(b"%PDF-1.4 incomplete")
        self.s.poll()
        self.s.poll()
        self.assertEqual(self.api.imports,0)
        self.assertEqual(self.s.jobs()["items"][0]["status"],"review")

    def test_upload_review(self):
        for size in (0, b.MAX+1, 10):
            with self.assertRaises(b.Problem):
                self.s.import_file("short.pdf",io.BytesIO(b"x"),size)
        result = self.s.import_file("bad.epub",io.BytesIO(b"x"),1)
        self.assertEqual(result["status"],"review")
        with self.assertRaises(b.Problem):
            self.s.recheck(result["id"])
        self.s.poll()
        self.assertEqual(self.api.imports,0)
        self.assertEqual(self.s.dashboard({})["items"][0]["local_file"],1)

    def test_admin_password(self):
        with patch.dict(os.environ,{},clear=True), patch.object(b,"SECRET_DIR",self.path):
            with self.assertRaises(b.Problem):
                b.DashboardAuth()
            (self.path/"discover_token").write_text("legacy-fixture-password-1234")
            self.assertTrue(b.DashboardAuth().authorized(b"Bearer legacy-fixture-password-1234"))
            os.environ["ADMIN_PASSWORD"]="fixture-password"
            auth=b.DashboardAuth()
            self.assertFalse(auth.authorized(b"Bearer legacy-fixture-password-1234"))
            self.assertFalse(auth.authorized(b"Bearer fixture-password"))
            self.assertIsNone(auth.login("invalid"))
            header=("Bearer "+auth.login("fixture-password")).encode()
            self.assertTrue(auth.authorized(header))
            with patch.object(b.time, "monotonic",return_value=b.time.monotonic()+43201):
                self.assertFalse(auth.authorized(header))

    def test_kindle_key(self):
        key = self.s.manage_key("generate")["key"]
        header = ("Bearer " + key).encode()
        self.assertNotIn(key.encode(), self.s.db.read_bytes())
        self.s = b.Shelf(self.api, self.path, self.path)
        self.assertTrue(self.s.kindle_auth(header))
        self.s.manage_key("generate")
        self.assertFalse(self.s.kindle_auth(header))
        self.s.manage_key("revoke")
        self.assertFalse(self.s.dashboard({})["kindle_enabled"])

    def test_dashboard(self):
        uid = self.s.request(self.id)["id"]
        self.assertEqual(self.s.dashboard({"query":"oRCh"})["total"], 1)
        self.assertEqual(self.s.dashboard({"group":"review"})["total"], 0)
        with self.assertRaises(b.Problem):
            self.s.recheck(uid)
        self.s.update(uid, "review", 0, "Verify transfer")
        page = self.s.dashboard({"group":"review", "page":5})
        self.assertEqual(page["page"], 1)
        self.assertEqual(page["counts"]["review"], 1)
        self.assertNotIn("fingerprint", page["items"][0])
        for bad in ({"group":"invalid"}, {"limit":51}, {"page":False}):
            with self.assertRaises(b.Problem):
                self.s.dashboard(bad)
        self.s.recheck(uid)
        self.s.poll()
        self.assertEqual(len(self.api.tags), 1)
        self.assertEqual(self.s.dashboard({})["items"][0]["progress"], 50)
        self.api.check = lambda name: "OK"
        self.assertTrue(self.s.check("calibre")["ok"])
        with patch.object(self.api, "check", side_effect=ValueError("private details")):
            self.assertFalse(self.s.check("qbit")["ok"])
        self.assertNotIn("private details", str(self.s.dashboard({})))

    def test_two_stage_search(self):
        with patch.object(b,"read",return_value=b'{"docs":[{"title":"Orchard","author_name":["Writer"],"cover_i":123}]}'):
            self.assertEqual(self.s.books("Orchard")["items"][0]["cover_id"],"123")
            self.assertEqual(self.s.books("Orchard")["items"][0]["query"], "Orchard Writer")
        gate = threading.Event()
        self.addCleanup(gate.set)
        class Source:
            base = "https://fixture.example"
            def pages(self, term):
                gate.wait(5)
                yield [({"title":"Test", "filename":"A.epub","size":0, "format":"epub",
                         "guid":"direct-1"}, ("456","epub"))]
            def download(self, ident, path, limit):
                assert ident=="456"
                epub(path)
        self.api.zlib=Source()
        first=self.s.options({"query":"Orchard"})
        self.assertTrue(first["more"])
        self.assertEqual(first["items"][0]["source"],"Prowlarr")
        gate.set()
        items=[]
        while first["more"]:
            first=self.s.options({"cursor":first["cursor"]})
            items.extend(first["items"])
        self.assertEqual(items[0]["source"],"Z-Library")
        self.assertEqual(items[0]["filename"],"A.epub")
        key=items[0]["id"]
        self.assertFalse(self.api.tags)
        self.assertEqual(self.s.request(key),self.s.request(key))
        self.assertTrue(self.s.wake.is_set())
        self.s=b.Shelf(self.api,self.path,self.path)
        self.s.poll()
        self.assertEqual(self.api.imports,1)
        self.assertEqual(self.s.jobs()["items"][0]["status"], "imported")
        self.assertEqual(self.s.jobs(["unknown"])["items"], [])
        self.assertEqual(self.s.jobs()["items"][0]["calibre_id"],"57")
        self.assertEqual(self.s.dashboard({})["items"][0]["direct"], 1)
        self.assertFalse(self.api.tags)

    def test_stream_over_40_and_failure(self):
        class Failed:
            def pages(self,query):
                raise ValueError("private")
        self.api.zlib=Failed()
        self.api.search=lambda q: [({"title":"Book","size":3,"guid":str(i)},"magnet:test") for i in range(150)]
        result=self.s.options({"query":"books"})
        items=result["items"]
        while result["more"]:
            result=self.s.options({"cursor":result["cursor"]})
            items.extend(result["items"])
        self.assertEqual(result["failed"],["Z-Library (Unexpected response)"])
        self.assertEqual(len(items),150)

    def test_auto_indexers(self):
        env = dict(QBIT_DOWNLOAD_ROOT="/downloads/books", CALIBRE_LIBRARY_ID="test")
        rows = [{"id": i, "enable": i != 3, "protocol":"usenet" if i==4 else "torrent"}
                for i in range(1,5)]
        with patch.dict(os.environ, env, clear=True), patch.object(b, "secret",return_value="fixture"), \
                patch.object(b,"endpoint",return_value="https://example.test"), \
                patch.object(b,"read",return_value=json.dumps(rows)) as read:
            service = b.Services()
            self.assertEqual(service.enabled_indexers(), [1,2])
            self.assertIn("2",service.check("prowlarr"))
            os.environ["INDEXER_IDS"]=" "
            self.assertEqual(b.Services().enabled_indexers(), [1,2])
            os.environ["INDEXER_IDS"]="2, 3"
            restricted = b.Services()
            self.assertEqual(restricted.enabled_indexers(), [2])
            with self.assertRaises(b.Problem):
                restricted.check("prowlarr")
            os.environ["INDEXER_IDS"]="2,invalid"
            with self.assertRaises(b.Problem):
                b.Services()
            self.s.services=service
            def run():
                r=self.s.options({"query":"test"})
                while r["more"]:
                    r=self.s.options({"cursor":r["cursor"]})
                return r
            with patch.object(service, "pages", return_value=[]) as pages:
                run()
                self.assertEqual(sorted(c.args[1] for c in pages.call_args_list),[1,2])
                pages.reset_mock()
                read.return_value=json.dumps([rows[1]])
                run()
                self.assertEqual([c.args[1] for c in pages.call_args_list],[2])
                read.return_value="[]"
                self.assertEqual(run()["failed"], ["Prowlarr"])
                with self.assertRaises(b.Problem):
                    service.check("prowlarr")

    def test_paged_indexer(self):
        services = b.Services.__new__(b.Services)
        services.prowlarr = "https://indexer.example"
        services.api_key = "fixture"
        page = [{"guid":str(i),"title":"Title"} for i in range(100)]
        with patch.object(b,"read", side_effect=[json.dumps(page),json.dumps([{"guid":"101"}])]) as mock:
            self.assertEqual([len(rows) for rows in services.pages("Sample",7)], [100,1])
            self.assertIn("offset=100",mock.call_args.args[1])
            self.assertIn("indexerIds=7",mock.call_args.args[1])

    def test_anonymous_search_redirect(self):
        base="https://fixture.example"
        path=base+"/s/Test?page=1"
        def redirect(target):
            return urllib.error.HTTPError(path,307,"private",{"Location":target},None)
        blocked=urllib.error.HTTPError(path,503,"private",{},io.BytesIO(b"Checking your browser"))
        with patch.object(b,"read",side_effect=[redirect(path),blocked]) as read:
            provider=b.ZLibrary(base,b.client,read)
            with self.assertRaises(ValueError) as error:
                list(provider.pages("Test"))
            self.assertEqual(b.search_failure(error.exception),"Browser check required")
            self.assertEqual(read.call_count,2)
            self.assertEqual(read.call_args_list[0],read.call_args_list[1])
        with patch.object(b,"read",side_effect=redirect("https://other.example")) as read:
            with self.assertRaises(urllib.error.HTTPError) as error:
                list(b.ZLibrary(base,b.client,read).pages("Test"))
            self.assertEqual(b.search_failure(error.exception),"HTTP 307")
            self.assertEqual(read.call_count,1)

    def test_provider_api(self):
        base = "https://fixture.example"
        calls = []
        class Fixture(urllib.request.BaseHandler):
            handler_order = 100
            def https_open(self, req):
                calls.append(req)
                headers = Message()
                if len(calls) == 1:
                    headers["Location"] = base+"/rpc.php"
                    headers["Set-Cookie"] = "session=fixture; Secure; Path=/"
                    code, data = 307, {}
                elif len(calls) == 2:
                    headers["Set-Cookie"] = "remix_userid=1; Secure; Path=/"
                    headers["Set-Cookie"] = "remix_userkey=sample; Secure; Path=/"
                    code, data = 200, {"response":{}}
                elif len(calls) == 3:
                    code, data = 200, {"success":1, "user":{"id":1}}
                else:
                    code, data = 200, {"success":1, "pagination":{"next":False},
                                      "books":[{"id":1,"hash":"test123","title":"Test","extension":"pdf","filesize":10}]}
                res = urllib.response.addinfourl(io.BytesIO(json.dumps(data).encode()),headers,req.full_url,code)
                res.msg = "fixture"
                return res

        client = b.client()
        client.add_handler(Fixture())
        provider=b.ZLibrary(base,lambda:client,b.read,("user","fixture"))
        self.assertEqual(list(provider.pages("Test"))[0][0][1],("1:test123","pdf"))
        self.assertEqual([r.selector for r in calls],
                         ["/rpc.php","/rpc.php","/eapi/user/profile","/eapi/book/search"])
        self.assertEqual(calls[0].data,calls[1].data)
        self.assertEqual(calls[1].get_header("Cookie"),"session=fixture")
        for req in calls[2:]:
            self.assertEqual(req.get_header("Remix-userid"),"1")
            self.assertEqual(req.get_header("Remix-userkey"),"sample")
        self.assertEqual(b.url.parse_qs(calls[-1].data.decode())["extensions[]"],["epub","pdf"])
        client.open(base+"/other").close()
        self.assertIsNone(calls[-1].get_header("Remix-userkey"))

    def test_provider_session_reuse(self):
        from concurrent.futures import ThreadPoolExecutor
        calls = []
        def read(client, address, *args):
            calls.append((client, address))
            if address.endswith("/rpc.php"):
                return b'{"response":{}}'
            if address.endswith("/profile"):
                return b'{"success":1,"user":{}}'
            if address.endswith("/file"):
                return b'{"success":1,"file":{"allowDownload":false}}'
            return b'{"success":1,"books":[]}'
        provider = b.ZLibrary("https://fixture.example", b.client, read, ("user","fixture"))
        with ThreadPoolExecutor(max_workers=5) as pool:
            self.assertEqual(list(pool.map(lambda i: list(provider.pages(str(i))), range(5))), [[]]*5)
        with self.assertRaisesRegex(b.DownloadProblem, "disallowed"):
            provider.download("123:abc", self.path/"book.epub", 100)
        self.assertEqual(len(set(client for client,_ in calls)), 1)
        self.assertEqual(sum(addr.endswith("/rpc.php") for _,addr in calls), 1)
        self.assertEqual(sum(addr.endswith("/profile") for _,addr in calls), 1)

    def test_provider_session_refresh(self):
        from server.zlibrary import MissingSession
        provider = b.ZLibrary("https://fixture.example", b.client, b.read, ("user","fixture"))
        def denied(code):
            return urllib.error.HTTPError("https://fixture.example", code, "fixture", {}, None)
        empty = {"success":1,"books":[]}
        with patch.object(provider, "_login", side_effect=b.client) as login, patch.object(provider, "api_request") as api:
            api.side_effect = [empty, MissingSession("Login rejected"), empty, denied(403),
                               denied(401), empty, denied(401), denied(401)]
            for expected in (1,2):
                self.assertEqual(list(provider.pages("Test")), [])
                self.assertEqual(login.call_count, expected)
            with self.assertRaises(urllib.error.HTTPError):
                list(provider.pages("Test"))
            self.assertEqual(login.call_count, 2)
            self.assertEqual(list(provider.pages("Test")), [])
            self.assertEqual(login.call_count, 3)
            with self.assertRaises(urllib.error.HTTPError):
                list(provider.pages("Test"))
            with self.assertRaisesRegex(ValueError, "Login cooldown"):
                list(provider.pages("Test"))
            self.assertEqual(login.call_count, 4)

    def test_provider_login_cooldown(self):
        provider = b.ZLibrary("https://fixture.example", b.client, b.read, ("user","fixture"))
        with patch.object(provider, "_login", side_effect=[ValueError("Login rejected"), b.client()]) as login, \
                patch("server.zlibrary.time.monotonic", side_effect=[0, 1, 60, 61]):
            with self.assertRaisesRegex(ValueError, "Login rejected"):
                provider.session()
            with self.assertRaisesRegex(ValueError, "Login cooldown"):
                provider.session()
            self.assertIs(provider.session(), provider.session())
            self.assertEqual(login.call_count, 2)

    def test_provider_download(self):
        from server import zlibrary as z
        provider=self.api.zlib=b.ZLibrary("https://fixture.example",b.client,b.read,("user","fixture"))
        def select(ref):
            row={"guid":"unique","title":"Test"}
            return self.s.selection("Z-Library",row,(ref,"epub"),set())["id"]
        uid=self.s.request(select("456"))["id"]
        self.s.poll()
        self.assertIn("Missing book reference",self.s.jobs()["items"][0]["note"])
        self.assertEqual(self.s.request(select("456:abc"))["id"],uid)
        file=self.path/"sample.epub"
        epub(file)
        link="https://cdn.example/file?token=private"
        data={"success":1,"file":{"allowDownload":True,"extension":"epub","downloadLink":link}}
        response=urllib.response.addinfourl(io.BytesIO(file.read_bytes()),Message(),link,200)
        response.msg="OK"
        with patch.object(provider,"session") as session, patch.object(provider,"api_request",return_value=data) as api, patch.object(z.FileHandler,"https_open",return_value=response) as fetch:
            self.s.poll()
            api.assert_called_once_with(session.return_value,"/eapi/book/456/abc/file")
            session.return_value.open.assert_not_called()
            self.assertIsNone(fetch.call_args.args[0].get_header("Cookie"))
            self.assertIsNone(fetch.call_args.args[0].get_header("Remix-userkey"))
            job=self.s.jobs()["items"][0]
            self.assertEqual((job["status"],job["calibre_id"]),("imported","57"))
            self.assertNotIn("private",str(job))
            for props,reason in [({"allowDownload":False},"disallowed"),({"extension":"pdf"},"different format"),
                                 ({"downloadLink":"http://cdn.example/x"},"HTTPS")]:
                api.return_value={"success":1,"file":dict(data["file"],**props)}
                with self.assertRaisesRegex(b.DownloadProblem,reason):
                    provider.download("456:abc",file,100)
            fetch.assert_called_once()
        with patch.object(z.socket,"getaddrinfo",return_value=[(None,None,None,None,("127.0.0.1",443))]):
            with self.assertRaisesRegex(b.DownloadProblem,"Unsafe"):
                z.PublicHTTPS("cdn.example").connect()

    def test_provider_http_stages(self):
        base="https://fixture.example"
        def denied():
            return urllib.error.HTTPError(base+"/SECRET",403,"PRIVATE",{},io.BytesIO(b"SECRET"))
        for step in ("login","profile check","file authorization after login",
                     "file transfer after login","external file transfer after login","anonymous file transfer"):
            with self.subTest(step=step):
                anonymous=step.startswith("anonymous")
                provider=self.api.zlib=b.ZLibrary(base,b.client,b.read,None if anonymous else ("user","SECRET"))
                key=self.s.selection("Z-Library",{"title":"PRIVATE","guid":step},
                                     ("123" if anonymous else "123:abc","epub"),set())["id"]
                uid=self.s.request(key)["id"]
                def read(client,address,*args):
                    if address.endswith("/rpc.php") and step!="login":
                        return b'{"response":{}}'
                    if address.endswith("/profile") and step!="profile check":
                        return b'{"success":1,"user":{}}'
                    if address.endswith("/file") and "transfer" in step:
                        host="https://cdn.example" if step.startswith("external") else base
                        return json.dumps({"success":1,"file":{"downloadLink":host+"/SECRET"}})
                    raise denied()
                provider.read=read
                with patch.object(urllib.request.OpenerDirector,"open",side_effect=denied()), patch("sys.stdout",new_callable=io.StringIO) as log:
                    self.s.poll()
                job=self.s.jobs([uid])["items"][0]
                self.assertEqual(job["status"],"review")
                self.assertIn(step+" failed (HTTP 403)",job["note"])
                self.assertIn(step,log.getvalue())
                self.assertNotRegex(log.getvalue()+job["note"],"PRIVATE|SECRET|https://")
                self.assertEqual(self.api.imports,0)

    def test_provider_rejects_redirect_and_failed_profile(self):
        base="https://fixture.example"
        for target in ("https://other.example/rpc.php",base+"/other","http://fixture.example/rpc.php"):
            error=urllib.error.HTTPError(base+"/rpc.php",307,"redirect",{"Location":target},None)
            with patch.object(b,"read",side_effect=error) as read:
                with self.assertRaises(urllib.error.HTTPError):
                    b.ZLibrary(base,b.client,read,("user","fixture")).session()
                self.assertEqual(read.call_count,1)
        with patch.object(b,"read",side_effect=[b'{"response":{}}',b'{"success":0}']) as read:
            with self.assertRaisesRegex(ValueError,"Login rejected"):
                list(b.ZLibrary(base,b.client,read,("user","fixture")).pages("Test"))
            self.assertEqual(read.call_count,2)

    def test_provider(self):
        fixture=b'<z-bookcard id="11" extension="epub"><h3>My Title</h3></z-bookcard>'
        provider=b.ZLibrary("https://fixture.example",b.client,lambda *a: fixture)
        pages=list(provider.pages("Sample"))
        self.assertEqual(len(pages),1)
        self.assertEqual(pages[0][0][0]["title"],"My Title")
        self.assertEqual(pages[0][0][1],("11","epub"))
        with patch.object(provider,"session") as session:
            session.return_value.open.side_effect=urllib.error.HTTPError(
                "https://fixture.example",302,"redirect",{"Location":"https://other.example/file"},None)
            with self.assertRaises(ValueError):
                provider.download("11", self.path/"blocked", 100)
            self.assertEqual(session.return_value.open.call_count,1)

    def test_foreground_polling(self):
        uid = self.s.request(self.id)["id"]
        self.s.wake.clear()
        with patch.object(b.time,"monotonic",return_value=100) as clock:
            self.s.jobs([uid])
            self.s.jobs(["missing"],True)
            self.assertEqual(self.s.poll_interval(),30)
            self.s.jobs([uid],True)
            self.assertTrue(self.s.wake.is_set())
            self.s.wake.clear()
            self.assertEqual(self.s.poll_interval(),5)
            clock.return_value=106
            self.s.jobs([uid],True)
            self.assertFalse(self.s.wake.is_set())
            clock.return_value=111
            self.assertEqual(self.s.poll_interval(),5)
            clock.return_value=117
            self.assertEqual(self.s.poll_interval(),30)
            with patch.object(self.api,"transfers",return_value=[dict(tags="ls-"+uid,state="queuedDL",progress=0)]):
                self.s.poll_torrents()
            self.assertEqual(self.s.jobs([uid])["items"][0]["status"],"queued")
            self.s.poll_torrents()
            self.assertEqual(self.s.jobs([uid])["items"][0]["progress"],50)
            self.s.update(uid,"imported",100)
            self.s.jobs([uid],True)
            self.assertEqual(self.s.poll_interval(),30)

    def test_flow(self):
        self.assertFalse(self.api.tags)
        result = self.s.request(self.id)
        self.assertEqual(result,self.s.request(self.id))
        self.assertEqual(len(self.api.tags),1)
        self.s.poll()
        self.assertEqual(self.s.jobs()["items"][0]["progress"],50)
        self.api.progress = 1
        file = self.path/"test.epub"
        epub(file)
        original = file.read_bytes()
        self.s = b.Shelf(self.api,self.path,self.path)
        self.s.poll()
        self.s.poll()
        self.assertEqual(self.api.imports,1)
        self.assertEqual(self.s.jobs()["items"][0]["status"],"imported")
        self.assertEqual(file.read_bytes(),original)
        self.assertNotIn(b"magnet:",self.s.db.read_bytes())

    def test_invalid(self):
        self.s.request(self.id)
        self.api.progress = 1
        (self.path/"test.epub").write_bytes(b"partial")
        self.s.poll()
        self.assertEqual(self.api.imports,0)
        self.assertEqual(self.s.jobs()["items"][0]["status"],"review")

    def test_path_mapping(self):
        root = self.api.root
        folder = self.path/"folder"
        folder.mkdir()
        for p in ["../x","/data/other/foo","/data/books/../x","/data/books","/data/books/folder"]:
            with self.assertRaises(b.Problem):
                b.book_file(p,root,self.path)
        epub(folder/"a.epub")
        epub(folder/"b.epub")
        with self.assertRaises(b.Problem):
            b.book_file("/data/books/folder",root,self.path)
        (folder/"link.pdf").symlink_to(self.path/"requests.sqlite")
        with self.assertRaises(b.Problem):
            b.book_file("/data/books/folder/link.pdf",root,self.path)

    def test_http_only_for_local_download_services(self):
        for name in ("PROWLARR_URL","QBIT_URL","CALIBRE_URL"):
            for value in ("http://192.168.0.37:9696", "http://10.1.2.3:8080/qbit",
                          "http://172.31.0.1", "http://[fd00::1]:8090", "http://127.0.0.1"):
                with patch.dict(os.environ,{name:value}):
                    self.assertEqual(b.endpoint(name), value)
            for value in ("http://example.org","http://8.8.8.8", "http://169.254.169.254",
                          "http://172.32.0.1", "http://192.168.0.37@other.test",
                          "http://user@192.168.0.37", "http://192.168.0.37:65536",
                          "http://192.168.0.37?token=x", "http://192.168.0.37.example.org"):
                with patch.dict(os.environ,{name:value}), self.assertRaises(b.Problem):
                    b.endpoint(name)
        with patch.dict(os.environ,{"ZLIBRARY_URL":"http://192.168.0.37"}), self.assertRaises(b.Problem):
            b.endpoint("ZLIBRARY_URL")
        origin="http://192.168.0.37:9696"
        with self.assertRaises(b.Problem):
            b.read(None,origin+"/api/v1/indexer")
        for other in (origin+"0/file","http://192.168.0.37:8080/file","https://example.org/file"):
            with self.assertRaises(b.Problem):
                b.read(None,other,service_base=origin)

    @unittest.skipUnless(os.getenv("RUN_CALIBRE_TEST"),"Docker loopback test")
    def test_local_http_integration(self):
        calls=[]
        class Local(b.BaseHTTPRequestHandler):
            def log_message(self,*args):
                pass
            def do_GET(self):
                calls.append((self.path,self.headers.get("X-Api-Key"),self.headers.get("Authorization")))
                if self.path=="/redirect":
                    self.send_response(302)
                    self.send_header("Location","/wrong")
                    self.end_headers()
                    return
                self.send_response(200)
                self.end_headers()
                self.wfile.write({
                    "/api/v1/indexer": b'[{"enable":true,"protocol":"torrent","id":7}]',
                    "/api/v2/torrents/categories": b'{"localshelf":{}}',
                    "/download": b"d4:test1:ae",
                    "/api/v2/torrents/add": b"Ok.",
                }.get(self.path,b"[]"))
            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                self.do_GET()
        server=b.ThreadingHTTPServer(("127.0.0.1",0),Local)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        root=f"http://127.0.0.1:{server.server_port}"
        svc=b.Services.__new__(b.Services)
        svc.prowlarr=svc.qbit=root
        svc.api_key="indexer-fixture"
        svc.q_key="client-fixture"
        svc.category="localshelf"
        svc.indexers=set()
        self.assertEqual(svc.enabled_indexers(),[7])
        self.assertEqual(list(svc.pages("Example",7)),[])
        self.assertEqual(svc.search("Example"),[])
        with self.assertRaisesRegex(b.Problem,"indexer redirects"):
            svc.enqueue(root+"/redirect","ls-123")
        self.assertNotIn("/wrong",[path for path,_,_ in calls])
        self.assertIn("verified",svc.check("qbit"))
        self.assertEqual(svc.transfers(),[])
        svc.enqueue(root+"/download","ls-123")
        self.assertEqual(calls[-1][0],"/api/v2/torrents/add")
        for path,api_key,auth in calls:
            if path.startswith("/api/v2/"):
                self.assertEqual((api_key,auth),(None,"Bearer client-fixture"))
            else:
                self.assertEqual((api_key,auth),("indexer-fixture",None))

    def test_sources(self):
        origin="https://index.example"
        for u in ["http://index.example/a","https://index.example.bad/a","file:///tmp/a"]:
            self.assertIsNone(b.source(dict(protocol="torrent",downloadUrl=u),origin))
        with patch.dict(os.environ,{"QBIT_URL":"http://qbit.local"}):
            with self.assertRaises(b.Problem):
                b.endpoint("QBIT_URL")
        with self.assertRaises(b.Problem):
            self.s.request("unknown")
        self.assertNotIn("magnet:",json.dumps(self.s.search("sample")))

    def test_environment_credentials(self):
        env = dict(PROWLARR_URL="https://prowlarr.test", QBIT_URL="https://qbit.test",
                   CALIBRE_URL="http://192.168.0.37:8080", CALIBRE_LIBRARY_ID="books",
                   QBIT_DOWNLOAD_ROOT="/books", PROWLARR_API_KEY="fixture-prowlarr",
                   QBIT_API_KEY="fixture-qbit", CALIBRE_USERNAME="fixture-user",
                   CALIBRE_PASSWORD="fixture-pass")
        with patch.dict(os.environ,env,clear=True), patch.object(b,"SECRET_DIR",self.path):
            (self.path/"prowlarr_key").write_text("legacy")
            services=b.Services()
            self.assertEqual(services.api_key,"fixture-prowlarr")
            self.assertFalse(hasattr(services,"q_pass"))
            with patch.object(b,"read",side_effect=[b'{"localshelf":{}}', b'{"localshelf":{}}',
                                                   b"Ok.", b"[]"]) as mock:
                services.check("qbit")
                services.enqueue("magnet:?xt=urn:btih:sample","ls-123")
                services.transfers()
                for call in mock.call_args_list:
                    self.assertNotIn("auth/login",call.args[1])
                    self.assertEqual(call.args[3]["Authorization"],"Bearer fixture-qbit")
            with patch.object(b.subprocess,"run") as proc:
                services.calibre_call("list",[])
                self.assertIn("http://192.168.0.37:8080/#books",proc.call_args.args[0])
                self.assertFalse(set(proc.call_args.kwargs["env"]) & set(b.CREDENTIALS.values()))
            os.environ.update(QBIT_USERNAME="user",QBIT_PASSWORD="pass")
            with patch.object(b,"read",side_effect=OSError()) as mock:
                with self.assertRaises(OSError):
                    b.Services().transfers()
                self.assertEqual(mock.call_count,1)
            del os.environ["QBIT_API_KEY"]
            del os.environ["PROWLARR_API_KEY"]
            legacy=b.Services()
            self.assertIsNone(legacy.q_key)
            self.assertEqual(legacy.api_key,"legacy")
            self.assertEqual(legacy.q_user,"user")
            os.environ["QBIT_API_KEY"]="broken\nheader"
            with self.assertRaises(b.Problem):
                b.Services()

    def test_prowlarr_magnet_and_qbit_responses(self):
        svc=b.Services.__new__(b.Services)
        svc.prowlarr="https://fixture.test"
        svc.qbit="https://client.test"
        svc.api_key="fixture-key"
        svc.q_key="fixture-client"
        svc.category="localshelf"
        location="magnet:?xt=urn:btih:"+"1"*40
        for response in (b"Ok.",b"",b'{"success_count":1,"pending_count":0,"failure_count":0}',
                         b'{"success_count":0,"pending_count":1,"failure_count":0}'):
            redirect=urllib.error.HTTPError(svc.prowlarr,301,"redirect",{"Location":location},None)
            with patch.object(b,"read",side_effect=[b'{"localshelf":{}}',redirect,response]) as read:
                svc.enqueue(svc.prowlarr+"/1/download","ls-test")
                self.assertEqual(read.call_count,3)
                self.assertIn(location.encode(),read.call_args.args[2])
                self.assertNotIn(b"fixture-key",read.call_args.args[2])
        for response in (b"Fails.",b'{"success_count":0,"pending_count":0,"failure_count":1}',b'{}'):
            with patch.object(b,"read",side_effect=[b'{"localshelf":{}}',response]):
                with self.assertRaisesRegex(b.Problem,"did not accept"):
                    svc.enqueue(location,"ls-test")

    def test_transfer_logs(self):
        svc=b.Services.__new__(b.Services)
        svc.prowlarr="https://fixture.example"
        svc.qbit="https://client.example"
        svc.api_key=svc.q_key="SECRET"
        svc.category="localshelf"
        self.s.services=svc
        link=svc.prowlarr+"/download?apikey=SECRET"
        key=self.s.selection("Prowlarr",{"title":"PRIVATE","size":1024},link,set())["id"]
        for step in ("prowlarr","add"):
            failure=urllib.error.HTTPError(link,403,"SECRET",{},None)
            responses=[b'{"localshelf":{}}']
            if step=="add":
                responses=[b'[]',*responses,b"d4:test1:ae\r\n"]
            with patch.object(b,"read",side_effect=[*responses,failure]), patch("sys.stdout",new_callable=io.StringIO) as log:
                with self.assertRaisesRegex(b.Problem,"HTTP 403"):
                    self.s.request(key,None if step=="prowlarr" else uid)
                uid=self.s.jobs()["items"][0]["id"]
                events=log.getvalue()
                self.assertIn("ls-"+uid,events)
                self.assertIn('"stage": "'+step+'"',events)
                self.assertIn("HTTP 403",events)
                self.assertNotRegex(events,"SECRET|PRIVATE|https://")
                if step=="prowlarr":
                    self.assertNotIn('"stage": "add"',events)
                    self.assertTrue(self.s.request(key)["retry_available"])

    def test_missing_transfer_and_explicit_retry(self):
        with patch.object(self.api,"transfers",return_value=[]):
            result=self.s.request(self.id)
            self.assertEqual(result["status"],"submitting")
            with patch.object(b.time,"time",return_value=10**10):
                self.s.poll()
        uid=result["id"]
        self.assertEqual(self.s.jobs()["items"][0]["status"],"review")
        self.assertTrue(self.s.request(self.id)["retry_available"])
        self.assertEqual(self.s.request(self.id,uid)["status"],"queued")
        self.assertEqual(len(self.api.tags),1)
        self.s.update(uid,"review",0,"Check qBittorrent before resubmitting")
        self.api.tags=[]
        with patch.object(self.api,"transfers",side_effect=[[],[{"tags":"ls-"+uid}]]):
            self.assertTrue(self.s.request(self.id)["retry_available"])
            self.assertEqual(self.s.request(self.id,uid)["status"],"queued")
        self.assertEqual(self.api.tags,["ls-"+uid])

    def test_api_calls(self):
        services=b.Services.__new__(b.Services)
        services.qbit="https://qbit.example"
        services.category="localshelf"
        services.q_key=None
        services.q_user=services.q_pass="fixture"
        with patch.object(b,"read",side_effect=[b"Ok.",b'{"localshelf":{}}',b"Ok."]) as mock:
            services.enqueue("magnet:?xt=urn:btih:sample","ls-123")
            _,address,payload,headers=mock.call_args.args
            self.assertTrue(address.endswith("/torrents/add"))
            self.assertIn(b"ls-123",payload)
            self.assertIn(b"localshelf",payload)
            self.assertNotIn(b"fixture",payload)

    @unittest.skipUnless(shutil.which("calibredb") and os.getenv("RUN_CALIBRE_TEST"),"Docker image test")
    def test_real_calibre(self):
        path=self.path/"fixture.epub"
        epub(path)
        library=self.path/"library"
        library.mkdir()
        services=b.Services.__new__(b.Services)
        services.calibre="https://unused.example"
        services.library="test"
        services.cal_user=services.cal_pass="dummy"
        actual=subprocess.run
        def local(command,**kw):
            # Swap only the remote connection options for a throwaway library.
            return actual(command[:3]+[str(library)]+command[8:],**kw)
        with patch.object(b.subprocess,"run",side_effect=local):
            self.s.services = services
            self.s.inbox = self.path / "inbox"
            self.s.inbox.mkdir()
            shutil.copyfile(path,self.s.inbox / "orchard.epub")
            self.s.poll()
            self.s.poll()
            self.assertEqual(self.s.jobs()["items"][0]["status"],"imported")
            with path.open("rb") as stream:
                self.assertTrue(self.s.import_file("same.epub",stream,path.stat().st_size)["existing"])
            self.assertEqual(services.add(path),"duplicate")
            self.assertEqual(services.library_search("Orchard Writer")["items"][0]["title"],"Test Orchard")
            self.assertFalse(services.library_search("NoMatch")["items"])
            first = services.library_search()
            self.assertEqual(len(first["items"]), 1)
            self.assertFalse(first["more"])
            cursor = str(first["items"][0]["id"])
            self.assertEqual(services.library_search(cursor=cursor), {"items":[], "more":False})
            self.assertEqual(services.calibre_call("add", ["--empty", "--title", "No EPUB"]).returncode, 0)
            self.assertEqual(services.library_search(), first)
        self.assertEqual(len(list(library.rglob("*.epub"))),1)


if __name__=="__main__":
    unittest.main()
