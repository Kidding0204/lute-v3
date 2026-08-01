"""Extract ordered text and validated image occurrences from EPUB documents."""

from collections import Counter
from dataclasses import dataclass
import logging
import posixpath
import re
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree
import zipfile

from bs4 import NavigableString, Tag
from openepub import Epub, EpubError

from lute.book.image_storage import StagedImage


logger = logging.getLogger(__name__)

TEXT_TAGS = {
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "p",
    "li",
    "blockquote",
    "pre",
    "td",
    "th",
}
FONT_OBFUSCATION_ALGORITHMS = {
    "http://www.idpf.org/2008/embedding",
    "http://ns.adobe.com/pdf/enc#RC",
}


@dataclass(frozen=True)
class TextBlock:
    """A text container preserved as one import block."""

    text: str
    block_kind: str = "paragraph"


@dataclass(frozen=True)
class ImageBlock:
    """One image occurrence and its accessible text."""

    image: StagedImage
    alt_text: str = ""
    caption: str = ""


@dataclass(frozen=True)
class EpubDocument:
    """Ordered import blocks with aggregate stable warning counts."""

    blocks: list
    warning_counts: dict


class EpubExtractionError(Exception):
    """The EPUB structure is unsafe or cannot be read."""


def validate_xml_safety(raw_xml):
    """Reject entity declarations before an EPUB XML document is parsed."""
    if b"<!ENTITY" in raw_xml.upper():
        raise EpubExtractionError("XML entity declarations are not allowed")


class EpubDocumentExtractor:
    """Turn an EPUB spine into import-only text and image blocks."""

    def __init__(self, staging):
        self.staging = staging
        self._warnings = Counter()
        self._protected_paths = set()

    def extract(self, stream):
        """Extract ordered blocks from a binary EPUB stream."""
        epub = None
        try:
            self._preflight(stream)
            stream.seek(0)
            epub = Epub(stream=stream)
            blocks = []
            for package in epub.iterpackages():
                validate_xml_safety(package.path.read_bytes())
                for item in package.iterspine():
                    item_path = posixpath.normpath(item.path.at).lstrip("/")
                    if item_path in self._protected_paths:
                        raise EpubExtractionError("protected EPUB content")
                    validate_xml_safety(item.content_bytes)
                    root = item.soup.find("body") or item.soup
                    blocks.extend(self._extract_children(root, item, epub.zip))
            return EpubDocument(blocks, dict(self._warnings))
        except (EpubError, OSError, ValueError, TypeError, zipfile.BadZipFile) as error:
            raise EpubExtractionError("Could not safely read EPUB content") from error
        finally:
            if epub is not None:
                epub.zip.close()

    def _preflight(self, stream):
        stream.seek(0)
        with zipfile.ZipFile(stream) as archive:
            for info in archive.infolist():
                lower_name = info.filename.lower()
                if lower_name.endswith((".xml", ".opf", ".xhtml", ".html")):
                    validate_xml_safety(archive.read(info))
            try:
                encryption_xml = archive.read("META-INF/encryption.xml")
            except KeyError:
                return
            validate_xml_safety(encryption_xml)
            self._protected_paths = self._read_protected_paths(encryption_xml)

    @staticmethod
    def _read_protected_paths(encryption_xml):
        try:
            root = ElementTree.fromstring(encryption_xml)
        except ElementTree.ParseError as error:
            raise EpubExtractionError("Could not safely read EPUB content") from error
        protected = set()
        for encrypted_data in root.iter():
            if not encrypted_data.tag.endswith("EncryptedData"):
                continue
            algorithm = None
            reference = None
            for element in encrypted_data.iter():
                if element.tag.endswith("EncryptionMethod"):
                    algorithm = element.attrib.get("Algorithm")
                elif element.tag.endswith("CipherReference"):
                    reference = element.attrib.get("URI")
            if reference and algorithm not in FONT_OBFUSCATION_ALGORITHMS:
                protected.add(posixpath.normpath(unquote(reference)).lstrip("/"))
        return protected

    def _extract_children(self, parent, item, archive):
        blocks = []
        for child in parent.children:
            if not isinstance(child, Tag):
                continue
            name = child.name.lower()
            if name == "figure":
                caption_tag = child.find("figcaption")
                caption = self._text_content(caption_tag) if caption_tag else ""
                for image in child.find_all("img"):
                    blocks.append(self._image_block(image, caption, item, archive))
            elif name in TEXT_TAGS:
                text = self._text_content(child)
                if text:
                    kind = (
                        "heading"
                        if name.startswith("h")
                        else "list_item"
                        if name == "li"
                        else "paragraph"
                    )
                    blocks.append(TextBlock(text, kind))
                for image in child.find_all("img"):
                    blocks.append(self._image_block(image, "", item, archive))
            elif name == "picture":
                fallback = child.find("img")
                if fallback is not None:
                    blocks.append(self._image_block(fallback, "", item, archive))
            elif name == "img":
                blocks.append(self._image_block(child, "", item, archive))
            elif name != "figcaption":
                blocks.extend(self._extract_children(child, item, archive))
        return blocks

    @staticmethod
    def _text_content(tag):
        if tag is None:
            return ""
        parts = []
        include_caption = tag.name == "figcaption"
        for descendant in tag.descendants:
            if isinstance(descendant, Tag) and descendant.name == "br":
                parts.append("\n")
            elif isinstance(descendant, NavigableString):
                excluded_parent = descendant.find_parent(
                    ["figcaption", "script", "style"]
                )
                if excluded_parent and not (
                    include_caption and excluded_parent.name == "figcaption"
                ):
                    continue
                parts.append(str(descendant))
        lines = [
            re.sub(r"\s+", " ", line).strip() for line in "".join(parts).split("\n")
        ]
        return "\n".join(line for line in lines if line)

    def _image_block(self, image_tag, caption, item, archive):
        source = image_tag.get("src", "")
        alt_text = image_tag.get("alt", "")
        staged, logged_path = self._stage_source(source, item, archive)
        if staged.unavailable_reason:
            self._warnings[staged.unavailable_reason] += 1
            logger.warning(
                "EPUB image occurrence unavailable: %s (%s)",
                logged_path,
                staged.unavailable_reason,
            )
        return ImageBlock(staged, alt_text, caption)

    def _stage_source(self, source, item, archive):
        try:
            parsed = urlsplit(source)
            decoded_path = unquote(parsed.path)
        except (TypeError, ValueError, UnicodeError) as error:
            raise EpubExtractionError("unsafe EPUB resource path") from error
        if parsed.scheme or parsed.netloc or decoded_path.startswith("/"):
            return StagedImage(unavailable_reason="external"), decoded_path or source

        base_dir = posixpath.dirname(item.path.at)
        resolved = posixpath.normpath(posixpath.join(base_dir, decoded_path))
        if resolved == ".." or resolved.startswith("../"):
            raise EpubExtractionError("unsafe EPUB resource path")
        resolved = resolved.lstrip("/")
        if resolved in self._protected_paths:
            raise EpubExtractionError("protected EPUB content")
        return self.staging.stage_archive_entry(archive, resolved), resolved
