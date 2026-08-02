"""Media-aware EPUB pagination tests."""
# pylint: disable=missing-function-docstring,redefined-outer-name
# pylint: disable=use-implicit-booleaness-not-comparison

from lute.book.epub import ImageBlock, TextBlock
from lute.book.epub_pagination import EpubPaginator
from lute.book.image_storage import StagedImage


def image(name="image.png"):
    return ImageBlock(StagedImage(name, "image/png", None), "alt", "caption")


def test_paragraph_pagination_anchors_images(spanish):
    blocks = [TextBlock("Uno dos."), image(), TextBlock("Tres cuatro.")]
    pages = EpubPaginator(spanish, "paragraphs", 50).paginate(blocks)
    assert [page.text for page in pages] == ["Uno dos.\n\nTres cuatro."]
    assert pages[0].images[0].paragraph_index == 1
    assert pages[0].images[0].sequence == 0


def test_paragraph_pagination_preserves_legacy_epub_spacing(spanish):
    blocks = [TextBlock("Uno dos."), TextBlock("Tres cuatro."), image()]

    pages = EpubPaginator(spanish, "paragraphs", 50).paginate(blocks)

    assert pages[0].text == "Uno dos.\n\nTres cuatro."
    assert pages[0].images[0].paragraph_index == 3


def test_image_after_flushed_text_stays_on_previous_page(spanish):
    blocks = [TextBlock("Uno dos tres cuatro."), image(), TextBlock("Cinco seis.")]
    pages = EpubPaginator(spanish, "paragraphs", 2).paginate(blocks)
    assert len(pages) == 2
    assert pages[0].images[0].paragraph_index == 1
    assert pages[1].images == []


def test_leading_images_attach_before_first_text(spanish):
    pages = EpubPaginator(spanish, "paragraphs", 50).paginate(
        [image("one.png"), image("two.png"), TextBlock("Texto.")]
    )
    assert [anchor.paragraph_index for anchor in pages[0].images] == [0, 0]
    assert [anchor.sequence for anchor in pages[0].images] == [0, 1]


def test_sentence_mode_attaches_after_final_fragment(spanish):
    blocks = [TextBlock("Uno dos tres. Cuatro cinco seis."), image()]
    pages = EpubPaginator(spanish, "sentences", 2).paginate(blocks)
    assert len(pages) == 2
    assert pages[1].images[0].paragraph_index == 1


def test_trailing_image_attaches_after_last_paragraph(spanish):
    pages = EpubPaginator(spanish, "paragraphs", 50).paginate(
        [TextBlock("Texto."), image()]
    )
    assert pages[0].images[0].paragraph_index == 1


def test_image_only_section_attaches_to_completed_page(spanish):
    pages = EpubPaginator(spanish, "paragraphs", 0).paginate(
        [TextBlock("Uno."), image(), TextBlock("Dos.")]
    )
    assert len(pages) == 2
    assert [anchor.image.filename for anchor in pages[0].images] == ["image.png"]
    assert pages[1].images == []


def test_unavailable_and_multiple_images_keep_boundary_order(spanish):
    unavailable = ImageBlock(
        StagedImage(None, "image/svg+xml", "unsupported"), "vector", "caption"
    )
    pages = EpubPaginator(spanish, "paragraphs", 50).paginate(
        [TextBlock("Texto."), image("one.png"), unavailable, image("two.png")]
    )
    anchors = pages[0].images
    assert [anchor.paragraph_index for anchor in anchors] == [1, 1, 1]
    assert [anchor.sequence for anchor in anchors] == [0, 1, 2]
    assert anchors[1].image.unavailable_reason == "unsupported"


def test_empty_blocks_produce_no_pages(spanish):
    assert EpubPaginator(spanish, "paragraphs", 50).paginate([]) == []
