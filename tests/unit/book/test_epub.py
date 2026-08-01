"""Ordered EPUB extraction tests."""
# pylint: disable=line-too-long,missing-function-docstring

from collections import OrderedDict

import pytest

from lute.book.epub import (
    EpubDocumentExtractor,
    EpubExtractionError,
    ImageBlock,
    TextBlock,
    validate_xml_safety,
)
from lute.book.image_storage import BookImageStorage
from tests.epub_utils import image_bytes, write_epub


def extract(tmp_path, chapters, resources):
    epub_path = write_epub(tmp_path / "book.epub", chapters, resources)
    storage = BookImageStorage(tmp_path / "final", tmp_path / "temp")
    with epub_path.open("rb") as stream, storage.staging() as staging:
        return EpubDocumentExtractor(staging).extract(stream)


def test_extracts_text_and_images_in_spine_order(tmp_path):
    chapters = OrderedDict(
        [
            (
                "one.xhtml",
                "<p>Before.</p><figure><img src='images/red.png' alt='Red'/><figcaption>A red square</figcaption></figure><p>After.</p>",
            ),
            ("two.xhtml", "<h2>Next</h2>"),
        ]
    )
    document = extract(tmp_path, chapters, {"images/red.png": image_bytes("PNG")})
    assert [type(block) for block in document.blocks] == [
        TextBlock,
        ImageBlock,
        TextBlock,
        TextBlock,
    ]
    assert document.blocks[0].text == "Before."
    assert document.blocks[1].alt_text == "Red"
    assert document.blocks[1].caption == "A red square"
    assert document.blocks[2].text == "After."
    assert document.blocks[3].text == "Next"


def test_inline_image_moves_after_containing_paragraph(tmp_path):
    document = extract(
        tmp_path,
        OrderedDict([("one.xhtml", "<p>Before <img src='image.png'/> after.</p>")]),
        {"image.png": image_bytes("PNG")},
    )
    assert isinstance(document.blocks[0], TextBlock)
    assert document.blocks[0].text == "Before after."
    assert isinstance(document.blocks[1], ImageBlock)


def test_external_and_svg_images_become_placeholders(tmp_path):
    document = extract(
        tmp_path,
        OrderedDict(
            [
                (
                    "one.xhtml",
                    "<p>Text.</p><img src='https://example.com/a.png' alt='remote'/><img src='cover.svg' alt='cover'/>",
                )
            ]
        ),
        {"cover.svg": b"<svg xmlns='http://www.w3.org/2000/svg'/>"},
    )
    images = [block for block in document.blocks if isinstance(block, ImageBlock)]
    assert [image.image.unavailable_reason for image in images] == [
        "external",
        "unsupported",
    ]
    assert document.warning_counts == {"external": 1, "unsupported": 1}


def test_repeated_resource_reuses_file_but_emits_each_occurrence(tmp_path):
    document = extract(
        tmp_path,
        OrderedDict(
            [("one.xhtml", "<p>A.</p><img src='same.png'/><img src='same.png'/>")]
        ),
        {"same.png": image_bytes("PNG")},
    )
    images = [block for block in document.blocks if isinstance(block, ImageBlock)]
    assert len(images) == 2
    assert images[0].image.filename == images[1].image.filename


def test_image_only_chapter_stays_in_spine_order(tmp_path):
    document = extract(
        tmp_path,
        OrderedDict(
            [
                ("one.xhtml", "<p>Before.</p>"),
                ("images.xhtml", "<img src='middle.png'/>"),
                ("two.xhtml", "<p>After.</p>"),
            ]
        ),
        {"middle.png": image_bytes("PNG")},
    )
    assert [type(block) for block in document.blocks] == [
        TextBlock,
        ImageBlock,
        TextBlock,
    ]


def test_leading_and_trailing_images_are_retained(tmp_path):
    document = extract(
        tmp_path,
        OrderedDict(
            [("one.xhtml", "<img src='a.png'/><p>Text.</p><img src='b.png'/>")]
        ),
        {"a.png": image_bytes("PNG"), "b.png": image_bytes("PNG")},
    )
    assert [type(block) for block in document.blocks] == [
        ImageBlock,
        TextBlock,
        ImageBlock,
    ]


def test_picture_uses_fallback_img(tmp_path):
    document = extract(
        tmp_path,
        OrderedDict(
            [
                (
                    "one.xhtml",
                    "<p>Text.</p><picture><source srcset='alt.webp'/><img src='fallback.png'/></picture>",
                )
            ]
        ),
        {"alt.webp": image_bytes("WEBP"), "fallback.png": image_bytes("PNG")},
    )
    images = [block for block in document.blocks if isinstance(block, ImageBlock)]
    assert len(images) == 1
    assert images[0].image.media_type == "image/png"


def test_missing_entry_remains_an_image_block(tmp_path):
    document = extract(
        tmp_path,
        OrderedDict([("one.xhtml", "<p>Text.</p><img src='missing.png'/>")]),
        {},
    )
    image = next(block for block in document.blocks if isinstance(block, ImageBlock))
    assert image.image.unavailable_reason == "missing"


def test_query_and_fragment_are_removed_before_lookup(tmp_path):
    document = extract(
        tmp_path,
        OrderedDict(
            [("one.xhtml", "<p>Text.</p><img src='image.png?version=1#view'/>")]
        ),
        {"image.png": image_bytes("PNG")},
    )
    image = next(block for block in document.blocks if isinstance(block, ImageBlock))
    assert image.image.media_type == "image/png"


@pytest.mark.parametrize(
    "src",
    [
        "/images/a.png",
        "https://example.com/a.png",
        "file:///tmp/a.png",
        "data:image/png;base64,AA==",
    ],
)
def test_non_relative_sources_become_external_placeholders(tmp_path, src):
    document = extract(
        tmp_path, OrderedDict([("one.xhtml", f"<p>Text.</p><img src='{src}'/>")]), {}
    )
    image = next(block for block in document.blocks if isinstance(block, ImageBlock))
    assert image.image.unavailable_reason == "external"


@pytest.mark.parametrize(
    "src", ["../../../outside.png", "%2e%2e/%2e%2e/%2e%2e/outside.png"]
)
def test_traversal_rejects_document(tmp_path, src):
    with pytest.raises(EpubExtractionError, match="unsafe EPUB resource path"):
        extract(
            tmp_path,
            OrderedDict([("chapters/one.xhtml", f"<p>Text.</p><img src='{src}'/>")]),
            {},
        )


def test_encrypted_content_resource_is_fatal(tmp_path):
    encryption_xml = b"""<?xml version='1.0'?>
    <encryption xmlns='urn:oasis:names:tc:opendocument:xmlns:container'>
      <EncryptedData xmlns='http://www.w3.org/2001/04/xmlenc#'>
        <EncryptionMethod Algorithm='http://www.w3.org/2001/04/xmlenc#aes256-cbc'/>
        <CipherData><CipherReference URI='EPUB/one.xhtml'/></CipherData>
      </EncryptedData>
    </encryption>"""
    path = write_epub(
        tmp_path / "protected.epub",
        OrderedDict([("one.xhtml", "<p>Text.</p>")]),
        extra_entries={"META-INF/encryption.xml": encryption_xml},
    )
    storage = BookImageStorage(tmp_path / "final", tmp_path / "temp")
    with path.open("rb") as stream, storage.staging() as staging:
        with pytest.raises(EpubExtractionError, match="protected EPUB content"):
            EpubDocumentExtractor(staging).extract(stream)


def test_xml_entity_declaration_is_rejected():
    malicious_xml = b"<!DOCTYPE package [<!ENTITY xxe SYSTEM 'file:///etc/passwd'>]>"
    with pytest.raises(EpubExtractionError, match="XML entity declarations"):
        validate_xml_safety(malicious_xml)
