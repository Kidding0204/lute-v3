"""Helpers for generating small EPUB fixtures."""
# pylint: disable=line-too-long,missing-function-docstring

from io import BytesIO
import mimetypes
import zipfile

from PIL import Image


CONTAINER_XML = """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles><rootfile full-path="EPUB/package.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>"""

PACKAGE_TEMPLATE = """<?xml version="1.0" encoding="UTF-8"?>
<package version="3.0" unique-identifier="book-id" xmlns="http://www.idpf.org/2007/opf">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="book-id">test-book</dc:identifier>
    <dc:title>Test Book</dc:title>
    <dc:language>en</dc:language>
    <meta property="dcterms:modified">2026-08-01T00:00:00Z</meta>
  </metadata>
  <manifest>{manifest}</manifest>
  <spine>{spine}</spine>
</package>"""

XHTML_TEMPLATE = """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Chapter</title></head><body>{body}</body></html>"""


def image_bytes(image_format="PNG", size=(12, 8), color="red"):
    output = BytesIO()
    Image.new("RGB", size, color).save(output, format=image_format)
    return output.getvalue()


def write_epub(path, chapters, resources=None, extra_entries=None):
    """Write a valid EPUB; chapters is an ordered mapping of href to body markup."""
    resources = resources or {}
    extra_entries = extra_entries or {}
    manifest = []
    spine = []
    for index, href in enumerate(chapters):
        item_id = f"chapter-{index}"
        manifest.append(
            f'<item id="{item_id}" href="{href}" media-type="application/xhtml+xml"/>'
        )
        spine.append(f'<itemref idref="{item_id}"/>')
    for index, href in enumerate(resources):
        media_type = mimetypes.guess_type(href)[0] or "application/octet-stream"
        manifest.append(
            f'<item id="resource-{index}" href="{href}" media-type="{media_type}"/>'
        )

    package = PACKAGE_TEMPLATE.format(
        manifest="\n".join(manifest), spine="\n".join(spine)
    )
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("mimetype", "application/epub+zip", zipfile.ZIP_STORED)
        archive.writestr("META-INF/container.xml", CONTAINER_XML)
        archive.writestr("EPUB/package.opf", package)
        for href, body in chapters.items():
            archive.writestr(f"EPUB/{href}", XHTML_TEMPLATE.format(body=body))
        for href, content in resources.items():
            archive.writestr(f"EPUB/{href}", content)
        for archive_path, content in extra_entries.items():
            archive.writestr(archive_path, content)
    return path
