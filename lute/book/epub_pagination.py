"""Paginate EPUB text blocks while preserving image boundary anchors."""

from dataclasses import dataclass, field

from lute.book.epub import ImageBlock, TextBlock


@dataclass(frozen=True)
class PendingImageAnchor:
    """An image occurrence awaiting persistence on a text page."""

    image: object
    paragraph_index: int
    sequence: int
    alt_text: str = ""
    caption: str = ""


@dataclass
class ImportedPage:
    """Pure page text and its ordered image boundary anchors."""

    text: str
    images: list = field(default_factory=list)


@dataclass(frozen=True)
class _TextUnit:
    text: str
    word_count: int
    ends_paragraph: bool


class EpubPaginator:
    """Build text pages using the existing token threshold semantics."""

    def __init__(self, language, split_by, threshold):
        self.language = language
        self.split_by = split_by
        self.threshold = threshold

    def paginate(self, blocks):  # pylint: disable=too-many-branches
        """Return ordered imported pages for text and image blocks."""
        pages = []
        leading_images = []
        current_text = ""
        current_images = []
        current_word_count = 0
        paragraph_count = 0
        starts_new_paragraph = False

        def add_anchor(target_images, boundary, block):
            sequence = sum(
                1 for anchor in target_images if anchor.paragraph_index == boundary
            )
            target_images.append(
                PendingImageAnchor(
                    block.image,
                    boundary,
                    sequence,
                    block.alt_text,
                    block.caption,
                )
            )

        def flush():
            nonlocal current_text, current_images, current_word_count
            nonlocal paragraph_count, starts_new_paragraph
            if current_text.strip():
                pages.append(ImportedPage(current_text.strip(), current_images))
            current_text = ""
            current_images = []
            current_word_count = 0
            paragraph_count = 0
            starts_new_paragraph = False

        for block in blocks:
            if isinstance(block, ImageBlock):
                if current_text:
                    add_anchor(current_images, paragraph_count, block)
                elif pages:
                    boundary = pages[-1].text.count("\n") + 1
                    add_anchor(pages[-1].images, boundary, block)
                else:
                    leading_images.append(block)
                continue
            if not isinstance(block, TextBlock):
                continue

            for unit in self._units(block):
                if not unit.text.strip():
                    continue
                if not current_text and leading_images:
                    for image in leading_images:
                        add_anchor(current_images, 0, image)
                    leading_images = []
                if current_text and starts_new_paragraph:
                    current_text += "\n\n"
                    paragraph_count += 1
                current_text += unit.text
                current_word_count += unit.word_count
                if unit.ends_paragraph:
                    paragraph_count += 1
                starts_new_paragraph = unit.ends_paragraph
                if current_word_count > self.threshold:
                    flush()

        flush()
        return pages

    def _units(self, block):
        tokens = self.language.parser.get_parsed_tokens(block.text, self.language)
        if self.split_by == "paragraphs":
            return [
                _TextUnit(
                    block.text.strip(),
                    sum(1 for token in tokens if token.is_word),
                    True,
                )
            ]
        if self.split_by != "sentences":
            raise RuntimeError("Unhandled type " + self.split_by)

        groups = []
        current = []
        for token in tokens:
            current.append(token)
            if token.is_end_of_sentence:
                groups.append(current)
                current = []
        if current:
            groups.append(current)
        units = []
        for index, group in enumerate(groups):
            text = "".join(token.token for token in group)
            text = text.replace("\r", "").replace("¶", "")
            units.append(
                _TextUnit(
                    text,
                    sum(1 for token in group if token.is_word),
                    index == len(groups) - 1,
                )
            )
        return units
