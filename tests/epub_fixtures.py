"""Generate synthetic archives for tests/check_epub.lua on a KOReader device."""
import sys
import zipfile
from pathlib import Path


def fixtures(root):
    for name in ("standard", "compressed", "reordered", "unicode", "wrong", "missing"):
        with zipfile.ZipFile(root / (name + ".part"), "w") as z:
            if name == "reordered":
                z.writestr("extra", b"x" * 128)
            z.writestr("mimetype", "text/html" if name == "wrong" else "application/epub+zip",
                       compress_type=zipfile.ZIP_DEFLATED if name == "compressed" else zipfile.ZIP_STORED)
            if name != "missing":
                z.writestr("META-INF/container.xml", '<container><rootfiles><rootfile full-path="book.opf"/></rootfiles></container>')
            if name == "unicode":
                z.writestr("images/café.png", b"x")
            z.writestr("book.opf", "<package/>")
            z.writestr("chapter.xhtml", "<p>Sample chapter</p>", compress_type=zipfile.ZIP_DEFLATED)
    data = (root / "standard.part").read_bytes()
    (root / "truncated.part").write_bytes(data[:-22])
    (root / "corrupt.part").write_bytes(data.replace(b"<package/>", b"<damaged/>"))
    (root / "html.part").write_bytes(b"<html>Sign in</html>")


if __name__ == "__main__":
    fixtures(Path(sys.argv[1]))
