# EPUB Inline Images Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Preserve supported images from newly imported EPUB files and render them in reading order without changing Lute's pure-text term processing.

**Architecture:** Parse spine XHTML into import-only text and image blocks, validate image bytes into a staging directory, and paginate the ordered blocks into pure `Text` records plus `TextImage` paragraph anchors. The reading service merges anchors with its existing tokenized paragraphs, while a dedicated route serves only database-owned files from per-book directories.

**Tech Stack:** Python 3.8+, Flask, Flask-SQLAlchemy, SQLite migrations, openepub, BeautifulSoup, Pillow, Jinja, pytest, pytest-bdd, Playwright.

---

## File Structure

New files:

- `lute/book/image_storage.py`: archive image validation, deduplication, staging, installation, rollback, and per-book directory removal.
- `lute/book/epub.py`: import-only block types and ordered spine/XHTML extraction.
- `lute/book/epub_pagination.py`: conversion of import blocks into text pages and pending image anchors.
- `lute/bookimage/__init__.py`: book image package marker.
- `lute/bookimage/routes.py`: ownership-checked image delivery.
- `lute/templates/read/epub_image.html`: available and unavailable figure markup.
- `lute/db/schema/migrations/20260801_create_textimages.sql`: persistent image anchor table and index.
- `tests/epub_utils.py`: generated EPUB and raster-image fixtures shared by unit and browser tests.
- `tests/orm/test_TextImage.py`: ORM relationship and cascade behavior.
- `tests/unit/book/test_image_storage.py`: validation, limits, deduplication, and staging lifecycle.
- `tests/unit/book/test_epub.py`: EPUB block extraction and resource resolution.
- `tests/unit/book/test_epub_pagination.py`: paragraph/sentence pagination and image placement.
- `tests/integration/test_bookimages.py`: route and rendered-page integration coverage.
- `docs/BACKUPS.md`: database plus media restore requirements.

Modified files:

- `pyproject.toml`, `uv.lock`: add Pillow and resolve dependencies.
- `lute/config/app_config.py`, `lute/app_factory.py`: configure/create `bookimages` and register its blueprint.
- `lute/models/book.py`: add `TextImage` and the ordered `Text.images` relationship.
- `lute/book/model.py`: carry imported pages and map pending anchors to ORM rows.
- `lute/book/service.py`: choose the media-aware EPUB path and coordinate file/database transactions.
- `lute/read/service.py`, `lute/read/routes.py`: return tokenized paragraphs together with clamped image anchors.
- `lute/templates/read/page_content.html`, `lute/static/css/styles.css`: interleave responsive figures with paragraphs.
- `lute/book/routes.py`: delete book media after a successful database deletion.
- `lute/backup/service.py`: mirror `bookimages_backup`.
- `tests/unit/config/test_app_config.py`, `tests/integration/test_main.py`: configuration and startup directory checks.
- `tests/unit/book/test_Repository.py`, `tests/unit/book/test_service.py`: page mapping and transactional import tests.
- `tests/unit/read/test_service.py`, `tests/unit/backup/test_backup.py`: anchor grouping and backup coverage.
- `tests/acceptance/conftest.py`, `tests/acceptance/reading.feature`: desktop/mobile end-to-end image behavior.
- `docs/README.md`: link the backup/restore note.

### Task 1: Persistence, Configuration, and Dependency Foundation

**Files:**
- Modify: `pyproject.toml`
- Modify: `uv.lock`
- Create: `lute/db/schema/migrations/20260801_create_textimages.sql`
- Modify: `lute/models/book.py`
- Modify: `lute/config/app_config.py`
- Modify: `lute/app_factory.py`
- Create: `tests/orm/test_TextImage.py`
- Modify: `tests/unit/config/test_app_config.py`
- Modify: `tests/integration/test_main.py`

- [ ] **Step 1: Write failing model and configuration tests**

Create `tests/orm/test_TextImage.py`:

```python
"""TextImage persistence tests."""

from sqlalchemy import text as sqltext

from lute.db import db
from lute.models.book import TextImage
from tests.utils import make_book


def test_text_images_are_ordered_and_deleted_with_text(app_context, english):
    book = make_book("Illustrated", "First.\nSecond.", english)
    page = book.texts[0]
    page.images.extend(
        [
            TextImage("second.png", "image/png", 1, 2, "second", "caption 2"),
            TextImage("first.jpg", "image/jpeg", 1, 1, "first", "caption 1"),
        ]
    )
    db.session.add(book)
    db.session.commit()

    assert [image.filename for image in page.images] == ["first.jpg", "second.png"]

    db.session.delete(page)
    db.session.commit()
    count = db.session.execute(sqltext("select count(*) from textimages")).scalar_one()
    assert count == 0


def test_unavailable_image_has_no_filename(app_context, english):
    book = make_book("Illustrated", "Text.", english)
    image = TextImage(None, "image/svg+xml", 0, 0, "cover", "")
    image.unavailable_reason = "unsupported"
    book.texts[0].images.append(image)
    db.session.add(book)
    db.session.commit()

    assert image.filename is None
    assert image.unavailable_reason == "unsupported"
```

Extend `test_valid_config` in `tests/unit/config/test_app_config.py`:

```python
assert app_config.bookimagespath == "data_path/bookimages"
```

Extend `test_init_no_existing_database` in `tests/integration/test_main.py`:

```python
assert os.path.isdir(testconfig.bookimagespath)
```

- [ ] **Step 2: Run the focused tests and verify the expected failures**

Run:

```bash
pytest tests/orm/test_TextImage.py tests/unit/config/test_app_config.py tests/integration/test_main.py -q
```

Expected: collection fails because `TextImage` and `AppConfig.bookimagespath` do not exist.

- [ ] **Step 3: Add the schema migration and ORM model**

Create `lute/db/schema/migrations/20260801_create_textimages.sql`:

```sql
BEGIN TRANSACTION;

PRAGMA foreign_keys=on;

CREATE TABLE textimages (
  "TiID" INTEGER PRIMARY KEY,
  "TiTxID" INTEGER NOT NULL,
  "TiFilename" TEXT NULL,
  "TiMediaType" VARCHAR(50) NULL,
  "TiParagraphIndex" INTEGER NOT NULL DEFAULT 0 CHECK ("TiParagraphIndex" >= 0),
  "TiSequence" INTEGER NOT NULL DEFAULT 0 CHECK ("TiSequence" >= 0),
  "TiAltText" TEXT NULL,
  "TiCaption" TEXT NULL,
  "TiUnavailableReason" VARCHAR(20) NULL,
  FOREIGN KEY("TiTxID") REFERENCES "texts" ("TxID") ON DELETE CASCADE
);

CREATE INDEX IdxTextImagesTxBoundary
ON textimages ("TiTxID", "TiParagraphIndex", "TiSequence", "TiID");

PRAGMA foreign_keys=off;

COMMIT;
```

Define `TextImage` immediately before `Text` in `lute/models/book.py`, then add the relationship on `Text`:

```python
class TextImage(db.Model):
    """An EPUB image occurrence anchored to a text paragraph boundary."""

    __tablename__ = "textimages"

    id = db.Column("TiID", db.Integer, primary_key=True)
    text_id = db.Column(
        "TiTxID", db.Integer, db.ForeignKey("texts.TxID"), nullable=False
    )
    filename = db.Column("TiFilename", db.String, nullable=True)
    media_type = db.Column("TiMediaType", db.String(50), nullable=True)
    paragraph_index = db.Column("TiParagraphIndex", db.Integer, nullable=False, default=0)
    sequence = db.Column("TiSequence", db.Integer, nullable=False, default=0)
    alt_text = db.Column("TiAltText", db.Text, nullable=True)
    caption = db.Column("TiCaption", db.Text, nullable=True)
    unavailable_reason = db.Column("TiUnavailableReason", db.String(20), nullable=True)

    text = db.relationship("Text", back_populates="images")

    def __init__(
        self,
        filename,
        media_type,
        paragraph_index,
        sequence,
        alt_text="",
        caption="",
    ):
        self.filename = filename
        self.media_type = media_type
        self.paragraph_index = paragraph_index
        self.sequence = sequence
        self.alt_text = alt_text
        self.caption = caption


# Add inside Text:
images = db.relationship(
    "TextImage",
    back_populates="text",
    order_by=(
        TextImage.paragraph_index,
        TextImage.sequence,
        TextImage.id,
    ),
    cascade="all, delete-orphan",
)
```

- [ ] **Step 4: Add the media directory configuration and dependency**

Add `Pillow>=10,<13` to `pyproject.toml`. In `AppConfig._load_config`, add:

```python
self.bookimagespath = os.path.join(self.datapath, "bookimages")
```

Add this record to `_setup_app_dirs` in `lute/app_factory.py`:

```python
[
    app_config.bookimagespath,
    "Imported EPUB images. Each subfolder is a book ID.",
],
```

Regenerate the lockfile:

```bash
uv lock
```

Expected: `uv.lock` contains a resolved Pillow package and `lute3` lists it as a dependency.

- [ ] **Step 5: Run the focused tests**

Run:

```bash
pytest tests/orm/test_TextImage.py tests/unit/config/test_app_config.py tests/integration/test_main.py -q
```

Expected: all selected tests pass.

- [ ] **Step 6: Commit the persistence foundation**

```bash
git add pyproject.toml uv.lock lute/db/schema/migrations/20260801_create_textimages.sql lute/models/book.py lute/config/app_config.py lute/app_factory.py tests/orm/test_TextImage.py tests/unit/config/test_app_config.py tests/integration/test_main.py
git commit -m "feat: add EPUB image persistence foundation"
```

### Task 2: Safe Image Staging and Validation

**Files:**
- Create: `lute/book/image_storage.py`
- Create: `tests/unit/book/test_image_storage.py`

- [ ] **Step 1: Write failing tests for supported formats, deduplication, and unavailable resources**

Create `tests/unit/book/test_image_storage.py` with ZIP-backed cases using Pillow-generated bytes:

```python
"""EPUB image staging tests."""

from io import BytesIO
from pathlib import Path
import zipfile

import pytest
from PIL import Image

from lute.book.image_storage import BookImageStorage, ImageImportLimitError


def image_bytes(image_format):
    output = BytesIO()
    Image.new("RGB", (4, 3), "red").save(output, format=image_format)
    return output.getvalue()


def archive_with(tmp_path, entries):
    archive_path = tmp_path / "images.epub"
    with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in entries.items():
            archive.writestr(name, content)
    return zipfile.ZipFile(archive_path)


@pytest.mark.parametrize(
    "archive_name,image_format,media_type,extension",
    [
        ("image.bin", "JPEG", "image/jpeg", ".jpg"),
        ("image.bin", "PNG", "image/png", ".png"),
        ("image.bin", "GIF", "image/gif", ".gif"),
        ("image.bin", "WEBP", "image/webp", ".webp"),
    ],
)
def test_stage_detects_content_not_extension(
    tmp_path, archive_name, image_format, media_type, extension
):
    storage = BookImageStorage(tmp_path / "final", tmp_path / "temp")
    with archive_with(tmp_path, {archive_name: image_bytes(image_format)}) as archive:
        with storage.staging() as staging:
            result = staging.stage_archive_entry(archive, archive_name)
            assert result.media_type == media_type
            assert result.filename.endswith(extension)
            assert (staging.path / result.filename).is_file()


def test_stage_deduplicates_archive_resource(tmp_path):
    storage = BookImageStorage(tmp_path / "final", tmp_path / "temp")
    with archive_with(tmp_path, {"image.png": image_bytes("PNG")}) as archive:
        with storage.staging() as staging:
            first = staging.stage_archive_entry(archive, "image.png")
            second = staging.stage_archive_entry(archive, "image.png")
            assert first == second
            assert len(list(staging.path.iterdir())) == 1


@pytest.mark.parametrize(
    "name,content,reason",
    [
        ("cover.svg", b"<svg xmlns='http://www.w3.org/2000/svg'/>", "unsupported"),
        ("broken.png", b"not an image", "invalid"),
    ],
)
def test_stage_returns_unavailable_resource(tmp_path, name, content, reason):
    storage = BookImageStorage(tmp_path / "final", tmp_path / "temp")
    with archive_with(tmp_path, {name: content}) as archive:
        with storage.staging() as staging:
            result = staging.stage_archive_entry(archive, name)
            assert result.filename is None
            assert result.unavailable_reason == reason
```

- [ ] **Step 2: Add failing tests for limits and install rollback**

Append tests that monkeypatch module constants to small values and cover every limit plus install/commit cleanup:

```python
def test_individual_size_limit_returns_oversized_placeholder(tmp_path, monkeypatch):
    monkeypatch.setattr("lute.book.image_storage.MAX_IMAGE_BYTES", 5)
    storage = BookImageStorage(tmp_path / "final", tmp_path / "temp")
    with archive_with(tmp_path, {"image.png": image_bytes("PNG")}) as archive:
        with storage.staging() as staging:
            result = staging.stage_archive_entry(archive, "image.png")
            assert result.unavailable_reason == "oversized"


def test_total_limit_is_fatal(tmp_path, monkeypatch):
    monkeypatch.setattr("lute.book.image_storage.MAX_TOTAL_BYTES", 5)
    storage = BookImageStorage(tmp_path / "final", tmp_path / "temp")
    with archive_with(tmp_path, {"image.png": image_bytes("PNG")}) as archive:
        with storage.staging() as staging:
            with pytest.raises(ImageImportLimitError, match="total image data"):
                staging.stage_archive_entry(archive, "image.png")


def test_resource_count_limit_is_fatal(tmp_path, monkeypatch):
    monkeypatch.setattr("lute.book.image_storage.MAX_IMAGE_COUNT", 0)
    storage = BookImageStorage(tmp_path / "final", tmp_path / "temp")
    with archive_with(tmp_path, {"image.png": image_bytes("PNG")}) as archive:
        with storage.staging() as staging:
            with pytest.raises(ImageImportLimitError, match="image resource count"):
                staging.stage_archive_entry(archive, "image.png")


def test_compression_ratio_limit_returns_invalid_placeholder(tmp_path, monkeypatch):
    monkeypatch.setattr("lute.book.image_storage.MAX_COMPRESSION_RATIO", 0.5)
    storage = BookImageStorage(tmp_path / "final", tmp_path / "temp")
    with archive_with(tmp_path, {"image.png": image_bytes("PNG")}) as archive:
        with storage.staging() as staging:
            result = staging.stage_archive_entry(archive, "image.png")
            assert result.unavailable_reason == "invalid"


def test_decompression_bomb_returns_invalid_placeholder(tmp_path, monkeypatch):
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 1)
    storage = BookImageStorage(tmp_path / "final", tmp_path / "temp")
    with archive_with(tmp_path, {"image.png": image_bytes("PNG")}) as archive:
        with storage.staging() as staging:
            result = staging.stage_archive_entry(archive, "image.png")
            assert result.unavailable_reason == "invalid"


def test_uncommitted_install_is_removed(tmp_path):
    final_root = tmp_path / "final"
    storage = BookImageStorage(final_root, tmp_path / "temp")
    with archive_with(tmp_path, {"image.png": image_bytes("PNG")}) as archive:
        with storage.staging() as staging:
            staging.stage_archive_entry(archive, "image.png")
            staging.install(42)
        assert not (final_root / "42").exists()


def test_committed_install_survives_context_exit(tmp_path):
    final_root = tmp_path / "final"
    storage = BookImageStorage(final_root, tmp_path / "temp")
    with archive_with(tmp_path, {"image.png": image_bytes("PNG")}) as archive:
        with storage.staging() as staging:
            staged = staging.stage_archive_entry(archive, "image.png")
            staging.install(42)
            staging.mark_committed()
        assert (final_root / "42" / staged.filename).is_file()


def test_remove_missing_book_is_a_noop(tmp_path):
    storage = BookImageStorage(tmp_path / "final", tmp_path / "temp")
    storage.remove_book(42)
```

Run:

```bash
pytest tests/unit/book/test_image_storage.py -q
```

Expected: collection fails because `lute.book.image_storage` does not exist.

- [ ] **Step 3: Implement the staging API and exact safety policy**

Create `lute/book/image_storage.py` with this public surface:

```python
MAX_IMAGE_BYTES = 32 * 1024 * 1024
MAX_TOTAL_BYTES = 512 * 1024 * 1024
MAX_IMAGE_COUNT = 5000
MAX_COMPRESSION_RATIO = 200

FORMAT_DATA = {
    "JPEG": ("image/jpeg", ".jpg"),
    "PNG": ("image/png", ".png"),
    "GIF": ("image/gif", ".gif"),
    "WEBP": ("image/webp", ".webp"),
}


@dataclass(frozen=True)
class StagedImage:
    filename: str = None
    media_type: str = None
    unavailable_reason: str = None


class ImageImportLimitError(Exception):
    """A fatal EPUB extraction limit was exceeded."""


class BookImageStorage:
    def __init__(self, root, temp_root):
        self.root = Path(root)
        self.temp_root = Path(temp_root)

    def staging(self):
        return ImageStaging(self.root, self.temp_root)

    def remove_book(self, book_id):
        book_path = self.root / str(book_id)
        if book_path.exists():
            shutil.rmtree(book_path)
```

Implement `ImageStaging` so that:

- `__enter__` creates both roots and a unique `lute-epub-` staging directory with `tempfile.mkdtemp`.
- `stage_archive_entry` deduplicates by normalized archive path before counting or reading.
- a missing entry returns `StagedImage(unavailable_reason="missing")`;
- SVG by extension or leading XML/SVG content returns `unsupported` without installation;
- entries over 32 MiB return `oversized`; a compression ratio over 200:1, decompression-bomb rejection, encrypted entries, CRC/read failures, or invalid Pillow bytes return `invalid`;
- more than 5,000 unique referenced resources or more than 512 MiB total uncompressed bytes raises `ImageImportLimitError`;
- `Image.open(BytesIO(data)).verify()` detects the format, and only `FORMAT_DATA` values are written;
- random names use `uuid.uuid4().hex` plus the detected extension;
- Pillow decompression-bomb warnings are promoted to errors inside validation;
- `install(book_id)` atomically moves the staging directory to the per-book directory with `os.replace`;
- `mark_committed()` prevents `__exit__` from deleting the installed directory;
- every exceptional or uncommitted exit removes both remaining staging data and an installed final directory.
- a module logger records the normalized internal resource path and exception details for skipped invalid/oversized resources; `StagedImage` and user-facing warning text contain only the stable reason code.

- [ ] **Step 4: Run storage tests and lint the module**

Run:

```bash
pytest tests/unit/book/test_image_storage.py -q
pylint lute/book/image_storage.py tests/unit/book/test_image_storage.py
```

Expected: all tests pass and pylint exits successfully.

- [ ] **Step 5: Commit safe image staging**

```bash
git add lute/book/image_storage.py tests/unit/book/test_image_storage.py
git commit -m "feat: validate and stage EPUB images"
```

### Task 3: Ordered EPUB Block Extraction

**Files:**
- Create: `tests/epub_utils.py`
- Create: `lute/book/epub.py`
- Create: `tests/unit/book/test_epub.py`

- [ ] **Step 1: Add a generated EPUB fixture helper**

Create `tests/epub_utils.py` with `image_bytes` and `write_epub` helpers. `write_epub` must write `mimetype`, `META-INF/container.xml`, `EPUB/package.opf`, ordered XHTML chapters, and manifest image entries. Use this callable contract:

```python
from io import BytesIO
import mimetypes
import zipfile

from PIL import Image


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
```

Define the three XML/XHTML constants in the same file with valid EPUB 3 namespaces and metadata (`dc:identifier`, `dc:title`, `dc:language`, and `dcterms:modified`).

- [ ] **Step 2: Write failing extraction tests**

Create `tests/unit/book/test_epub.py`:

```python
"""Ordered EPUB extraction tests."""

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
    document = extract(
        tmp_path, chapters, {"images/red.png": image_bytes("PNG")}
    )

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
```

Add these ordering, fallback, and lookup cases:

```python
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
```

Add this path-policy test so absolute and URI resources remain non-fatal while traversal rejects the complete import:

```python
@pytest.mark.parametrize(
    "src",
    ["/images/a.png", "https://example.com/a.png", "file:///tmp/a.png", "data:image/png;base64,AA=="],
)
def test_non_relative_sources_become_external_placeholders(tmp_path, src):
    document = extract(
        tmp_path,
        OrderedDict([("one.xhtml", f"<p>Text.</p><img src='{src}'/>")]),
        {},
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
            OrderedDict(
                [("chapters/one.xhtml", f"<p>Text.</p><img src='{src}'/>")]
            ),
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
```

- [ ] **Step 3: Run extraction tests and verify failure**

Run:

```bash
pytest tests/unit/book/test_epub.py -q
```

Expected: collection fails because `lute.book.epub` does not exist.

- [ ] **Step 4: Implement the extractor and import-only types**

Create these stable types in `lute/book/epub.py`:

```python
@dataclass(frozen=True)
class TextBlock:
    text: str
    block_kind: str = "paragraph"


@dataclass(frozen=True)
class ImageBlock:
    image: StagedImage
    alt_text: str = ""
    caption: str = ""


@dataclass(frozen=True)
class EpubDocument:
    blocks: list
    warning_counts: dict


class EpubExtractionError(Exception):
    """The EPUB structure is unsafe or cannot be read."""


def validate_xml_safety(raw_xml):
    """Reject entity declarations before an EPUB XML document is parsed."""
    if b"<!ENTITY" in raw_xml.upper():
        raise EpubExtractionError("XML entity declarations are not allowed")
```

Implement `EpubDocumentExtractor(staging).extract(stream)` using the existing public `openepub.Epub`, `iterpackages()`, `iterspine()`, each XHTML item's `soup`, `path`, and the EPUB ZIP handle. Always close `epub.zip` in `finally`.

Use these extraction rules directly in code:

- recurse through XHTML body containers;
- emit `h1`-`h6`, `p`, `li`, `blockquote`, `pre`, `td`, and `th` once as `TextBlock` values; set `block_kind` to `heading` for headings, `list_item` for `li`, and `paragraph` for the other text containers;
- normalize repeated whitespace while preserving `<br>` as a newline;
- process a `figure` once, attach its `figcaption` to each contained image, and do not emit the caption as text;
- emit images inside a text block immediately after that block;
- use the fallback `<img src>` inside `picture` and ignore alternate `source` entries;
- parse `src` with `urllib.parse.urlsplit`, reject any scheme/netloc as `external`, and reject `data:`/`file:` similarly;
- resolve URL-decoded relative paths with `posixpath.normpath` against `item.path.at`'s directory;
- return an `external` placeholder when the decoded source path is absolute;
- raise `EpubExtractionError("unsafe EPUB resource path")` when normalization escapes the archive root with `../`;
- implement `validate_xml_safety(raw_xml)` and call it before package or XHTML parsing so `<!ENTITY` declarations raise `EpubExtractionError("XML entity declarations are not allowed")` before expansion;
- inspect `META-INF/encryption.xml` with the same entity-safe XML path; allow only the IDPF and Adobe font-obfuscation algorithms, and raise `EpubExtractionError("protected EPUB content")` for encrypted spine or image resources;
- call `staging.stage_archive_entry(epub.zip, resolved_path)` for an internal resource;
- increment warning counts from every image occurrence whose `unavailable_reason` is set;
- log the normalized source path and internal exception details for each unavailable occurrence without copying source markup into the warning-count object;
- catch `EpubError`, `BadZipFile`, malformed path data, and unreadable streams and re-raise `EpubExtractionError` with a non-HTML message.

- [ ] **Step 5: Run extraction tests**

Run:

```bash
pytest tests/unit/book/test_epub.py tests/unit/book/test_image_storage.py -q
```

Expected: all selected tests pass.

- [ ] **Step 6: Commit ordered EPUB extraction**

```bash
git add tests/epub_utils.py lute/book/epub.py tests/unit/book/test_epub.py
git commit -m "feat: extract ordered EPUB image blocks"
```

### Task 4: Media-Aware Pagination and ORM Mapping

**Files:**
- Create: `lute/book/epub_pagination.py`
- Create: `tests/unit/book/test_epub_pagination.py`
- Modify: `lute/book/model.py`
- Modify: `tests/unit/book/test_Repository.py`

- [ ] **Step 1: Write failing paginator tests**

Create `tests/unit/book/test_epub_pagination.py`:

```python
"""Media-aware EPUB pagination tests."""

from lute.book.epub import ImageBlock, TextBlock
from lute.book.epub_pagination import EpubPaginator
from lute.book.image_storage import StagedImage


def image(name="image.png"):
    return ImageBlock(StagedImage(name, "image/png", None), "alt", "caption")


def test_paragraph_pagination_anchors_images(spanish):
    blocks = [TextBlock("Uno dos."), image(), TextBlock("Tres cuatro.")]
    pages = EpubPaginator(spanish, "paragraphs", 50).paginate(blocks)

    assert [page.text for page in pages] == ["Uno dos.\nTres cuatro."]
    assert pages[0].images[0].paragraph_index == 1
    assert pages[0].images[0].sequence == 0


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
```

- [ ] **Step 2: Run paginator tests and verify failure**

Run:

```bash
pytest tests/unit/book/test_epub_pagination.py -q
```

Expected: collection fails because `lute.book.epub_pagination` does not exist.

- [ ] **Step 3: Implement pagination types and algorithm**

Create `lute/book/epub_pagination.py` with these stable types:

```python
@dataclass(frozen=True)
class PendingImageAnchor:
    image: StagedImage
    paragraph_index: int
    sequence: int
    alt_text: str = ""
    caption: str = ""


@dataclass
class ImportedPage:
    text: str
    images: list = field(default_factory=list)
```

Implement `EpubPaginator(language, split_by, threshold).paginate(blocks)` as an ordered accumulator:

- tokenize every `TextBlock` with `language.parser.get_parsed_tokens`;
- paragraph mode treats one complete `TextBlock` as a flushable unit;
- sentence mode cuts tokens after `is_end_of_sentence`, while the final unit from a source block carries `ends_paragraph=True`;
- append a unit before testing the threshold, matching existing `token_group_generator` behavior (`word_count > threshold` flushes);
- join sentence fragments within one source paragraph without adding a newline, and join completed source paragraphs with `\n`;
- track the paragraph count in each page independently;
- attach an image to the current page when it already has text;
- if the current page is empty but a completed page exists, attach the image to the completed page's final boundary;
- if no text page exists yet, queue leading images and attach them at boundary `0` of the first text page;
- assign sequence numbers per `(page, paragraph_index)` in encounter order;
- return no pages when there is no usable text.

- [ ] **Step 4: Write a failing repository mapping test**

Append to `tests/unit/book/test_Repository.py`:

```python
def test_repository_maps_imported_pages_and_images(app_context, english, repo):
    from lute.book.epub_pagination import ImportedPage, PendingImageAnchor
    from lute.book.image_storage import StagedImage

    book = Book()
    book.title = "Illustrated"
    book.language_id = english.id
    book.imported_pages = [
        ImportedPage(
            "First.\nSecond.",
            [
                PendingImageAnchor(
                    StagedImage("image.png", "image/png", None),
                    1,
                    0,
                    "alt",
                    "caption",
                )
            ],
        )
    ]

    dbbook = repo.add(book)
    repo.commit()

    assert dbbook.texts[0].text == "First.\nSecond."
    assert dbbook.texts[0].images[0].filename == "image.png"
    assert dbbook.texts[0].images[0].paragraph_index == 1
```

Run:

```bash
pytest tests/unit/book/test_Repository.py::test_repository_maps_imported_pages_and_images -q
```

Expected: failure because `Book` and `Repository` do not handle `imported_pages`.

- [ ] **Step 5: Map imported pages in the book repository**

In `lute/book/model.py`:

- import `TextImage` as `DBTextImage`;
- initialize `Book.imported_pages = None`;
- in `_build_db_book`, use `_split_pages` only when `book.imported_pages is None`;
- otherwise create each `DBText` from `ImportedPage.text`, then append one `DBTextImage` per pending anchor and copy `unavailable_reason`.

Use this mapping shape:

```python
image = DBTextImage(
    anchor.image.filename,
    anchor.image.media_type,
    anchor.paragraph_index,
    anchor.sequence,
    anchor.alt_text,
    anchor.caption,
)
image.unavailable_reason = anchor.image.unavailable_reason
dbtext.images.append(image)
```

- [ ] **Step 6: Run paginator and repository regression tests**

Run:

```bash
pytest tests/unit/book/test_epub_pagination.py tests/unit/book/test_Repository.py -q
```

Expected: all selected tests pass, including existing plain-text page splitting cases.

- [ ] **Step 7: Commit media-aware pagination**

```bash
git add lute/book/epub_pagination.py tests/unit/book/test_epub_pagination.py lute/book/model.py tests/unit/book/test_Repository.py
git commit -m "feat: paginate EPUB text with image anchors"
```

### Task 5: Transactional EPUB Import Orchestration

**Files:**
- Modify: `lute/book/service.py`
- Modify: `tests/unit/book/test_service.py`

- [ ] **Step 1: Write failing end-to-end service tests**

Add these imports to `tests/unit/book/test_service.py` (merge them with the existing imports), then add the service cases:

```python
from collections import OrderedDict
from pathlib import Path

import pytest
from flask import get_flashed_messages

from lute.models.book import Book as DBBook, TextImage
from lute.book.service import BookImportException, Service
from tests.epub_utils import image_bytes, write_epub
```

```python
def test_import_epub_persists_text_images_and_files(
    tmp_path, app, app_context, spanish
):
    epub_path = write_epub(
        tmp_path / "illustrated.epub",
        OrderedDict(
            [
                (
                    "chapter.xhtml",
                    "<p>Antes.</p><img src='images/red.png' alt='red'/><p>Despues.</p>",
                )
            ]
        ),
        {"images/red.png": image_bytes("PNG")},
    )
    book = Book()
    book.title = "Illustrated"
    book.language_id = spanish.id
    book.text_source_path = str(epub_path)

    imported = Service().import_book(book, db.session)

    assert imported.texts[0].text == "Antes.\nDespues."
    image = imported.texts[0].images[0]
    assert image.paragraph_index == 1
    assert image.media_type == "image/png"
    assert os.path.isfile(
        os.path.join(app.env_config.bookimagespath, str(imported.id), image.filename)
    )


def test_import_epub_summarizes_unavailable_images(
    tmp_path, app, app_context, spanish
):
    epub_path = write_epub(
        tmp_path / "partial.epub",
        OrderedDict(
            [
                (
                    "chapter.xhtml",
                    "<p>Texto.</p><img src='cover.svg'/><img src='https://example.com/a.png'/>",
                )
            ]
        ),
        {"cover.svg": b"<svg xmlns='http://www.w3.org/2000/svg'/>"},
    )
    book = Book()
    book.title = "Partial"
    book.language_id = spanish.id
    book.text_source_path = str(epub_path)

    with app.test_request_context():
        imported = Service().import_book(book, db.session)

        reasons = [image.unavailable_reason for image in imported.texts[0].images]
        assert reasons == ["unsupported", "external"]
        messages = [
            message for _, message in get_flashed_messages(with_categories=True)
        ]
        assert messages == [
            "EPUB imported with unavailable images: 1 external, 1 unsupported."
        ]
```

- [ ] **Step 2: Write failing rollback and compatibility tests**

Add `test_import_epub_commit_failure_rolls_back_database_and_files`, patching `lute.book.model.Repository.commit` to raise after installation:

```python
def test_import_epub_commit_failure_rolls_back_database_and_files(
    tmp_path, app, app_context, spanish, monkeypatch
):
    epub_path = write_epub(
        tmp_path / "rollback.epub",
        OrderedDict(
            [("chapter.xhtml", "<p>Texto.</p><img src='image.png'/>")]
        ),
        {"image.png": image_bytes("PNG")},
    )
    book = Book()
    book.title = "Rollback"
    book.language_id = spanish.id
    book.text_source_path = str(epub_path)

    def fail_commit(_repository):
        raise RuntimeError("forced commit failure")

    monkeypatch.setattr("lute.book.model.Repository.commit", fail_commit)
    with pytest.raises(RuntimeError, match="forced commit failure"):
        Service().import_book(book, db.session)

    assert db.session.query(DBBook).filter_by(title="Rollback").count() == 0
    assert db.session.query(TextImage).count() == 0
    assert not any(
        path.name.isdigit()
        for path in Path(app.env_config.bookimagespath).iterdir()
        if path.is_dir()
    )
    assert not any(
        path.name.startswith("lute-epub-")
        for path in Path(app.env_config.temppath).iterdir()
    )


def test_text_only_epub_keeps_existing_text(app_context, spanish):
    sample = (
        Path(__file__).resolve().parents[2]
        / "acceptance"
        / "sample_files"
        / "Hola.epub"
    )
    book = Book()
    book.title = "Text only"
    book.language_id = spanish.id
    book.text_source_path = str(sample)

    imported = Service().import_book(book, db.session)

    assert [text.text for text in imported.texts] == ["Tengo un amigo."]
    assert imported.texts[0].images == []


def test_image_only_epub_remains_empty_book_error(tmp_path, app_context, spanish):
    epub_path = write_epub(
        tmp_path / "image-only.epub",
        OrderedDict([("image.xhtml", "<img src='image.png'/>")]),
        {"image.png": image_bytes("PNG")},
    )
    book = Book()
    book.title = "Image only"
    book.language_id = spanish.id
    book.text_source_path = str(epub_path)

    with pytest.raises(BookImportException, match="is empty"):
        Service().import_book(book, db.session)
```

The existing `test_create_book_from_file_paths` remains the explicit TXT compatibility check.

Run:

```bash
pytest tests/unit/book/test_service.py -q
```

Expected: illustrated EPUB assertions fail because the service still calls `Epub.get_text()`.

- [ ] **Step 3: Refactor EPUB source detection without changing other import types**

Import `contextmanager` and add this source context manager to `lute/book/service.py`. It preserves the existing rule that a supplied stream takes precedence over a path and keeps any copied stream alive for the whole import:

```python
@contextmanager
def _open_text_source(book):
    if book.text_stream is not None:
        if book.text_stream_filename is None:
            raise BookImportException("Must set text_stream_filename")
        stream = book.text_stream
        try:
            seekable = stream.seekable()
        except (AttributeError, OSError):
            seekable = False
        if seekable:
            stream.seek(0)
            yield book.text_stream_filename, stream
            return
        with TemporaryFile() as copied:
            shutil.copyfileobj(stream, copied)
            copied.seek(0)
            yield book.text_stream_filename, copied
            return

    if book.text_source_path is not None:
        if not os.path.exists(book.text_source_path):
            raise BookImportException(
                f"Missing file {book.text_source_path} given in text_source_path"
            )
        with open(book.text_source_path, "rb") as stream:
            yield book.text_source_path, stream
            return

    yield None, None
```

Use `_open_text_source(book)` around the complete text import. Detect EPUB only with `filename is not None and os.path.splitext(filename)[1].lower() == ".epub"`.

Keep `FileTextExtraction.get_file_content` unchanged for TXT, PDF, SRT, and VTT. Route EPUB sources through a new private method with this orchestration:

```python
def _prepare_epub(self, book, filename, stream, session, staging):
    try:
        document = EpubDocumentExtractor(staging).extract(stream)
        language = LanguageRepository(session).find(book.language_id)
        book.imported_pages = EpubPaginator(
            language,
            book.split_by,
            book.threshold_page_tokens,
        ).paginate(document.blocks)
    except (EpubExtractionError, ImageImportLimitError) as exc:
        raise BookImportException(
            message=f"Could not parse {filename} (error: {str(exc)})",
            cause=exc,
        ) from exc

    if not book.imported_pages:
        raise BookImportException(f"{filename} is empty.")
    return document.warning_counts
```

- [ ] **Step 4: Coordinate database flush, file installation, commit, and rollback**

Construct `BookImageStorage` from `current_app.env_config.bookimagespath` and `temppath`. For EPUB imports only, use this order inside `Service.import_book`:

```python
storage = BookImageStorage(
    current_app.env_config.bookimagespath,
    current_app.env_config.temppath,
)
with storage.staging() as staging:
    warning_counts = self._prepare_epub(book, filename, stream, session, staging)
    repo = Repository(session)
    dbbook = repo.add(book)
    try:
        session.flush()
        staging.install(dbbook.id)
        repo.commit()
        staging.mark_committed()
    except Exception:
        session.rollback()
        raise
```

After successful commit, emit at most one `notice` flash. Sort reason names for deterministic tests and format counts as `"EPUB imported with unavailable images: 1 external, 1 unsupported."` Do not include archive markup or raw exception traces in the message.

Preserve existing audio handling and the non-EPUB `Repository.add`/commit path.

- [ ] **Step 5: Run import service and acceptance import regressions**

Run:

```bash
pytest tests/acceptance/test_book.py --collect-only -q
pytest tests/unit/book/test_Repository.py tests/unit/book/test_service.py -q
```

Expected: collection succeeds and all selected unit tests pass.

- [ ] **Step 6: Commit transactional EPUB import**

```bash
git add lute/book/service.py tests/unit/book/test_service.py
git commit -m "feat: import EPUB images transactionally"
```

### Task 6: Reading-Page Rendering and Protected Image Route

**Files:**
- Create: `lute/bookimage/__init__.py`
- Create: `lute/bookimage/routes.py`
- Modify: `lute/app_factory.py`
- Modify: `lute/read/service.py`
- Modify: `lute/read/routes.py`
- Create: `lute/templates/read/epub_image.html`
- Modify: `lute/templates/read/page_content.html`
- Modify: `lute/static/css/styles.css`
- Create: `tests/integration/test_bookimages.py`
- Modify: `tests/unit/read/test_service.py`

- [ ] **Step 1: Write failing reading-content grouping tests**

Add to `tests/unit/read/test_service.py`:

```python
def test_page_content_groups_and_clamps_images(english, app_context):
    book = Book()
    book.title = "Illustrated"
    book.language_id = english.id
    book.text = "First.\nSecond."
    dbbook = Repository(db.session).add(book)
    page = dbbook.texts[0]
    page.images.extend(
        [
            TextImage("before.png", "image/png", 0, 0, "", ""),
            TextImage("middle.png", "image/png", 1, 0, "", ""),
            TextImage("after.png", "image/png", 99, 0, "", ""),
        ]
    )
    db.session.commit()

    content = Service(db.session).get_page_content(dbbook, 1, False)

    assert len(content.paragraphs) == 2
    assert [image.filename for image in content.images_by_boundary[0]] == [
        "before.png"
    ]
    assert [image.filename for image in content.images_by_boundary[1]] == [
        "middle.png"
    ]
    assert [image.filename for image in content.images_by_boundary[2]] == [
        "after.png"
    ]
```

Run:

```bash
pytest tests/unit/read/test_service.py::test_page_content_groups_and_clamps_images -q
```

Expected: failure because `get_page_content` does not exist.

- [ ] **Step 2: Add a backward-compatible reading page DTO**

Define in `lute/read/service.py`:

```python
@dataclass(frozen=True)
class ReadingPageContent:
    paragraphs: list
    images_by_boundary: dict
```

Add `get_page_content(dbbook, pagenum, track_page_open)` which calls the existing `_get_reading_data`, groups `text.images` into a `defaultdict(list)`, and clamps every saved boundary with:

```python
boundary = min(max(image.paragraph_index, 0), len(paragraphs))
images_by_boundary[boundary].append(image)
```

Keep `get_paragraphs` and `start_reading` returning only the paragraph list so existing callers and tests remain compatible. Update `/read/start_reading` and `/read/refresh_page` to call `get_page_content` and pass both `paragraphs` and `images_by_boundary` to the template.

- [ ] **Step 3: Write failing route and rendered-order integration tests**

Create `tests/integration/test_bookimages.py`. Add the imports for `Path`, `BeautifulSoup`, `db`, `Book`, `TextImage`, `image_bytes`, and `make_book`, then define the shared fixture helper:

```python
def make_illustrated_book(app, language, filename="image.png"):
    book = make_book("Illustrated", "First.\nSecond.", language)
    db.session.add(book)
    db.session.flush()
    book_dir = Path(app.env_config.bookimagespath) / str(book.id)
    book_dir.mkdir(parents=True, exist_ok=True)
    (book_dir / filename).write_bytes(image_bytes("PNG"))
    image = TextImage(filename, "image/png", 1, 0, "red <square>", "caption")
    book.texts[0].images.append(image)
    db.session.commit()
    return book, image
```

Use it to test delivery and rendered order:

```python
def test_serves_owned_image_and_renders_it_in_order(
    app, app_context, client, english
):
    book, image = make_illustrated_book(app, english)
    response = client.get(f"/bookimages/{book.id}/{image.filename}")
    assert response.status_code == 200
    assert response.mimetype == "image/png"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["Cache-Control"] == "private, max-age=86400"

    html = client.get(f"/read/start_reading/{book.id}/1").data.decode("utf-8")
    soup = BeautifulSoup(html, "html.parser")
    children = [
        node.name for node in soup.find_all(["p", "figure"], recursive=False)
    ]
    assert children == ["p", "figure", "p"]
    assert soup.select_one("figure.epub-image img")["alt"] == "red <square>"
    assert soup.select_one("figure.epub-image figcaption").text == "caption"
```

Add the ownership, missing-file, and path-name test; the path assertions deliberately include both separator styles:

```python
def test_route_rejects_unowned_missing_and_path_names(
    app, app_context, client, english
):
    owner, image = make_illustrated_book(app, english, "owned.png")
    other = make_book("Other", "Other.", english)
    db.session.add(other)
    db.session.commit()

    assert client.get(f"/bookimages/{other.id}/{image.filename}").status_code == 404
    image_path = (
        Path(app.env_config.bookimagespath) / str(owner.id) / image.filename
    )
    image_path.unlink()
    assert client.get(f"/bookimages/{owner.id}/{image.filename}").status_code == 404
    assert client.get(f"/bookimages/{owner.id}/..%2Fsecret.png").status_code == 404
    assert client.get(f"/bookimages/{owner.id}/..%5Csecret.png").status_code == 404


def test_unavailable_image_is_noninteractive(app_context, client, english):
    book = make_book("Placeholder", "Text.", english)
    image = TextImage(None, "image/svg+xml", 1, 0, "vector", "caption")
    image.unavailable_reason = "unsupported"
    book.texts[0].images.append(image)
    db.session.add(book)
    db.session.commit()

    soup = BeautifulSoup(
        client.get(f"/read/start_reading/{book.id}/1").data, "html.parser"
    )
    figure = soup.select_one("figure.epub-image-unavailable")
    assert figure.select_one("a") is None
    assert figure.select_one(".epub-image-unavailable-label").text.strip() == (
        "Image unavailable"
    )
    assert "vector" in figure.get_text()
    assert "caption" in figure.get_text()


def test_refresh_page_preserves_figures(app, app_context, client, english):
    book, _ = make_illustrated_book(app, english)
    html = client.get(f"/read/refresh_page/{book.id}/1").data
    assert BeautifulSoup(html, "html.parser").select_one("figure.epub-image")
```

Run:

```bash
pytest tests/integration/test_bookimages.py -q
```

Expected: 404 for the new route and missing figure markup.

- [ ] **Step 4: Implement the protected image blueprint**

Create `lute/bookimage/routes.py` with blueprint name `bookimages` and URL prefix `/bookimages`. The route accepts `<int:bookid>/<string:filename>`, rejects names containing `/` or `\\` or differing from `os.path.basename(filename)`, and queries through `TextImage.text`/`Text.book` ownership before reading disk.

Return `abort(404)` for every ownership/path/file failure. For success:

```python
response = send_file(
    full_path,
    mimetype=image.media_type,
    as_attachment=False,
    max_age=86400,
)
response.headers["X-Content-Type-Options"] = "nosniff"
response.headers["Cache-Control"] = "private, max-age=86400"
return response
```

Import/register `bookimage_bp` in `lute/app_factory.py` beside the existing user image/audio blueprints.

- [ ] **Step 5: Render figures at paragraph boundaries**

Create `lute/templates/read/epub_image.html`:

```html
<figure class="epub-image{% if image.filename is none %} epub-image-unavailable{% endif %}">
  {% if image.filename is not none %}
  <a href="{{ url_for('bookimages.get_image', bookid=image.text.book.id, filename=image.filename) }}"
     target="_blank" rel="noopener">
    <img src="{{ url_for('bookimages.get_image', bookid=image.text.book.id, filename=image.filename) }}"
         alt="{{ image.alt_text or '' }}" loading="lazy" decoding="async">
  </a>
  {% else %}
  <div class="epub-image-placeholder" role="img" aria-label="{{ image.alt_text or 'Image unavailable' }}">
    <span class="epub-image-unavailable-label">Image unavailable</span>
    {% if image.alt_text %}<span class="epub-image-alt-text">{{ image.alt_text }}</span>{% endif %}
  </div>
  {% endif %}
  {% if image.caption %}<figcaption>{{ image.caption }}</figcaption>{% endif %}
</figure>
```

Update `page_content.html` to render boundary `0` before the paragraph loop and boundary `loop.index` after every paragraph. Use a small Jinja macro or repeated include, and keep the existing paragraph internals byte-for-byte so dictionary tools and word selection are unaffected.

Add restrained styles to `styles.css`:

```css
figure.epub-image {
    margin: 1rem auto;
    max-width: 100%;
    text-align: center;
}

figure.epub-image img {
    display: block;
    width: auto;
    height: auto;
    max-width: 100%;
    max-height: 80vh;
    margin: 0 auto;
    object-fit: contain;
}

figure.epub-image figcaption,
.epub-image-placeholder {
    max-width: 100%;
    margin-top: 0.4rem;
    overflow-wrap: anywhere;
    color: var(--font-color);
    font-size: 0.9rem;
}

.epub-image-placeholder {
    padding: 0.75rem;
    border: 1px solid currentColor;
}
```

- [ ] **Step 6: Run rendering, route, and existing read tests**

Run:

```bash
pytest tests/unit/read tests/integration/test_bookimages.py -q
```

Expected: all selected tests pass.

- [ ] **Step 7: Commit reading-page image rendering**

```bash
git add lute/bookimage lute/app_factory.py lute/read/service.py lute/read/routes.py lute/templates/read/epub_image.html lute/templates/read/page_content.html lute/static/css/styles.css tests/integration/test_bookimages.py tests/unit/read/test_service.py
git commit -m "feat: render protected EPUB images in reading pages"
```

### Task 7: Book Deletion, Backup, and Restore Documentation

**Files:**
- Modify: `lute/book/service.py`
- Modify: `lute/book/routes.py`
- Modify: `lute/backup/service.py`
- Modify: `tests/integration/test_bookimages.py`
- Modify: `tests/unit/backup/test_backup.py`
- Create: `docs/BACKUPS.md`
- Modify: `docs/README.md`

- [ ] **Step 1: Write failing book-deletion integration tests**

Add `import logging` and `from lute.book.image_storage import BookImageStorage` to `tests/integration/test_bookimages.py`, then append these cases using that file's illustrated-book helper. They prove the database commit happens before cleanup and a cleanup failure cannot resurrect deleted rows:

```python
def test_delete_book_removes_rows_and_image_directory(
    app, app_context, client, english
):
    book, image = make_illustrated_book(app, english, "delete-me.png")
    book_id = book.id
    filename = image.filename
    book_dir = Path(app.env_config.bookimagespath) / str(book_id)
    assert book_dir.is_dir()

    response = client.post(f"/book/delete/{book_id}")

    assert response.status_code == 302
    assert db.session.get(Book, book_id) is None
    assert db.session.query(TextImage).filter_by(filename=filename).count() == 0
    assert not book_dir.exists()


def test_delete_book_cleanup_failure_is_nonfatal(
    app, app_context, client, english, monkeypatch, caplog
):
    book, _ = make_illustrated_book(app, english, "undeletable.png")
    book_id = book.id

    def fail_remove(_storage, _book_id):
        raise OSError("permission denied")

    monkeypatch.setattr(BookImageStorage, "remove_book", fail_remove)
    with caplog.at_level(logging.WARNING):
        response = client.post(f"/book/delete/{book_id}", follow_redirects=True)

    assert response.status_code == 200
    assert db.session.get(Book, book_id) is None
    assert b"book was deleted, but its imported images could not be removed" in response.data.lower()
    assert "Could not remove imported images for deleted book" in caplog.text


def test_deleting_page_keeps_shared_file_until_book_deletion(
    app, app_context, english
):
    book = make_book("Shared", ["First.", "Second."], english)
    db.session.add(book)
    db.session.flush()
    filename = "shared.png"
    book_dir = Path(app.env_config.bookimagespath) / str(book.id)
    book_dir.mkdir(parents=True, exist_ok=True)
    (book_dir / filename).write_bytes(image_bytes("PNG"))
    book.texts[0].images.append(TextImage(filename, "image/png", 1, 0))
    book.texts[1].images.append(TextImage(filename, "image/png", 1, 0))
    db.session.commit()

    db.session.delete(book.texts[0])
    db.session.commit()

    assert (book_dir / filename).is_file()
    assert db.session.query(TextImage).filter_by(filename=filename).count() == 1
```

- [ ] **Step 2: Run deletion tests and verify failure**

Run:

```bash
pytest tests/integration/test_bookimages.py -k "delete_book or shared_file" -q
```

Expected: FAIL because the route leaves the image directory behind and emits neither the cleanup warning nor its log record.

- [ ] **Step 3: Route book deletion through a filesystem-aware service**

Add this method to `lute/book/service.py`:

```python
def delete_book(self, dbbook, session):
    """Commit a book deletion, then best-effort remove its imported images."""
    book_id = dbbook.id
    session.delete(dbbook)
    session.commit()

    storage = BookImageStorage(
        current_app.env_config.bookimagespath,
        current_app.env_config.temppath,
    )
    try:
        storage.remove_book(book_id)
    except OSError:
        current_app.logger.warning(
            "Could not remove imported images for deleted book %s",
            book_id,
            exc_info=True,
        )
        flash(
            "The book was deleted, but its imported images could not be removed.",
            "notice",
        )
```

Replace the direct delete/commit calls in `lute/book/routes.py::delete` with:

```python
BookService().delete_book(b, db.session)
```

Keep `BookImageStorage.remove_book` idempotent as specified in Task 2. Run:

```bash
pytest tests/integration/test_bookimages.py -k "delete_book or shared_file" -q
```

Expected: all three selected tests pass.

- [ ] **Step 4: Write the failing book-image backup test**

Update `fixture_backup_directory` in `tests/unit/backup/test_backup.py` to clean `testconfig.bookimagespath` as well as `userimagespath`. Extend `test_backup_writes_file_to_output_dir` with a per-book image:

```python
book_images = os.path.join(testconfig.bookimagespath, "42")
os.makedirs(book_images, exist_ok=True)
with open(os.path.join(book_images, "illustration.png"), "wb") as output:
    output.write(b"validated image")

service = Service(db.session)
service.create_backup(testconfig, backup_settings)

assert len(os.listdir(bkp_dir)) == 3  # database and two media directories
assert os.path.exists(
    os.path.join(bkp_dir, "bookimages_backup", "42", "illustration.png")
)
assert os.path.exists(
    os.path.join(bkp_dir, "userimages_backup", "1", "file.txt")
)
```

Run:

```bash
pytest tests/unit/backup/test_backup.py::test_backup_writes_file_to_output_dir -q
```

Expected: FAIL because `bookimages_backup/42/illustration.png` is absent.

- [ ] **Step 5: Mirror imported book images during every backup**

Generalize the helper in `lute/backup/service.py` and call it for both media roots before creating the database backup:

```python
self._mirror_images_dir(
    app_config.userimagespath,
    settings.backup_dir,
    "userimages_backup",
)
self._mirror_images_dir(
    app_config.bookimagespath,
    settings.backup_dir,
    "bookimages_backup",
)


def _mirror_images_dir(self, source_dir, outdir, backup_name):
    """Copy one media tree into its stable backup directory."""
    target_dir = os.path.abspath(os.path.join(outdir, backup_name))
    if not os.path.exists(target_dir):
        os.mkdir(target_dir)
    shutil.copytree(source_dir, target_dir, dirs_exist_ok=True)
```

Run:

```bash
pytest tests/unit/backup/test_backup.py tests/integration/test_bookimages.py -q
```

Expected: all selected tests pass.

- [ ] **Step 6: Document a consistent database-and-media restore**

Create `docs/BACKUPS.md` with this exact operational content:

```markdown
# Backup and Restore

Lute backups contain separate pieces that belong to one snapshot:

- `lute_backup_<timestamp>.db.gz` is the compressed SQLite database.
- `userimages_backup/` contains term images.
- `bookimages_backup/` contains imported EPUB illustrations.

To restore, stop Lute, decompress the selected database backup over the configured
database file, copy the contents of `userimages_backup/` to the configured
`userimages` directory, and copy the contents of `bookimages_backup/` to the
configured `bookimages` directory. Restore the database and `bookimages_backup`
from the same backup snapshot; image ownership and filenames are recorded in the
database. Restart Lute only after every part has been restored.

Older backups without `bookimages_backup/` can still restore books and text, but
cannot recover EPUB illustrations imported after inline-image support was added.
```

Replace `docs/README.md` with:

```markdown
Docs are in the [GitHub wiki](https://github.com/jzohrab/lute-v3/wiki).

Repository documentation:

- [Backup and restore](BACKUPS.md)
```

- [ ] **Step 7: Commit deletion and backup support**

```bash
git add lute/book/service.py lute/book/routes.py lute/backup/service.py tests/integration/test_bookimages.py tests/unit/backup/test_backup.py docs/BACKUPS.md docs/README.md
git commit -m "feat: manage EPUB images in deletion and backups"
```

### Task 8: Generated EPUB Browser Acceptance and Full Verification

**Files:**
- Modify: `tests/acceptance/conftest.py`
- Modify: `tests/acceptance/reading.feature`

- [ ] **Step 1: Add a generated illustrated-EPUB scenario**

Add this scenario to `tests/acceptance/reading.feature`. The `@mobile` marker makes the same workflow run in both the normal acceptance suite and iPhone SE emulation:

```gherkin
    @mobile
    Scenario: Newly imported illustrated EPUB is responsive and interactive
        Given an illustrated Spanish EPUB named "Illustrated EPUB"
        Then EPUB illustrations are responsive and ordered
        And clicking the first EPUB illustration opens the validated resource

        When I click "Before" and press hotkey "1"
        Then three EPUB figures remain visible after refresh

        When I change the current text content to:
            Rewritten.
        Then the reading pane shows:
            Rewritten/.
        And EPUB figures follow the edited paragraph
```

Run:

```bash
inv accept --kflag=illustrated_epub
```

Expected: FAIL with an undefined-step error for `an illustrated Spanish EPUB named "Illustrated EPUB"`.

- [ ] **Step 2: Generate the acceptance EPUB instead of committing a binary fixture**

Add `OrderedDict` and `expect` imports plus these steps to `tests/acceptance/conftest.py`:

```python
from collections import OrderedDict

from playwright.sync_api import expect, sync_playwright
from tests.epub_utils import image_bytes, write_epub


@given(parsers.parse('an illustrated Spanish EPUB named "{title}"'))
def given_illustrated_epub(luteclient, title):
    chapters = OrderedDict(
        [
            (
                "chapter.xhtml",
                """
                <p>Before.</p>
                <img src="images/large.png" alt="Large illustration">
                <p>Between.</p>
                <img src="images/small.png" alt="Small illustration">
                <figure>
                  <img src="images/unsupported.svg" alt="Vector illustration">
                  <figcaption>Unsupported vector caption</figcaption>
                </figure>
                <p>After.</p>
                """,
            )
        ]
    )
    resources = {
        "images/large.png": image_bytes("PNG", (1600, 1200), "red"),
        "images/small.png": image_bytes("PNG", (12, 8), "blue"),
        "images/unsupported.svg": b"<svg xmlns='http://www.w3.org/2000/svg'/>",
    }
    with tempfile.TemporaryDirectory() as directory:
        path = write_epub(
            os.path.join(directory, "illustrated.epub"), chapters, resources
        )
        luteclient.make_book_from_file(title, str(path), "Spanish")
```

- [ ] **Step 3: Add browser assertions for order, overflow, natural size, placeholder, and refresh**

Add these step definitions to `tests/acceptance/conftest.py`:

```python
@then("EPUB illustrations are responsive and ordered")
def then_epub_images_are_responsive(luteclient):
    page = luteclient.page
    figures = page.locator("#thetext > figure.epub-image")
    expect(figures).to_have_count(3)
    tags = page.locator("#thetext > p, #thetext > figure").evaluate_all(
        "nodes => nodes.map(node => node.tagName)"
    )
    assert tags == ["P", "FIGURE", "P", "FIGURE", "FIGURE", "P"]

    images = figures.locator("img")
    expect(images).to_have_count(2)
    expect(images.nth(0)).to_have_attribute("alt", "Large illustration")
    expect(images.nth(1)).to_have_attribute("alt", "Small illustration")

    pane = page.locator("#thetext")
    pane_box = pane.bounding_box()
    large_box = images.nth(0).bounding_box()
    viewport = page.viewport_size
    assert large_box["width"] <= pane_box["width"] + 1
    assert large_box["height"] <= viewport["height"] * 0.8 + 1
    assert pane.evaluate("node => node.scrollWidth <= node.clientWidth + 1")

    small = images.nth(1).evaluate(
        "node => ({rendered: node.getBoundingClientRect().width, natural: node.naturalWidth})"
    )
    assert small["rendered"] <= small["natural"] + 1

    unavailable = figures.nth(2)
    expect(unavailable.locator(".epub-image-unavailable-label")).to_have_text(
        "Image unavailable"
    )
    expect(unavailable.locator(".epub-image-alt-text")).to_have_text(
        "Vector illustration"
    )
    expect(unavailable.locator("figcaption")).to_have_text(
        "Unsupported vector caption"
    )
    expect(unavailable.locator("a")).to_have_count(0)


@then("clicking the first EPUB illustration opens the validated resource")
def then_epub_image_opens_resource(luteclient):
    page = luteclient.page
    with page.expect_popup() as popup_info:
        page.locator("#thetext > figure.epub-image a").first.click()
    popup = popup_info.value
    popup.wait_for_load_state()
    assert re.search(r"/bookimages/\d+/[0-9a-f]+\.png$", popup.url)
    natural_size = popup.locator("img").evaluate(
        "node => [node.naturalWidth, node.naturalHeight]"
    )
    assert natural_size == [1600, 1200]
    popup.close()


@then("three EPUB figures remain visible after refresh")
def then_epub_figures_survive_refresh(luteclient):
    expect(luteclient.page.locator("#thetext > figure.epub-image")).to_have_count(3)


@then("EPUB figures follow the edited paragraph")
def then_epub_figures_follow_edited_paragraph(luteclient):
    tags = luteclient.page.locator("#thetext > p, #thetext > figure").evaluate_all(
        "nodes => nodes.map(node => node.tagName)"
    )
    assert tags == ["P", "FIGURE", "FIGURE", "FIGURE"]
```

- [ ] **Step 4: Run the focused desktop and mobile scenarios**

Run:

```bash
inv accept --kflag=illustrated_epub
inv acceptmobile --kflag=illustrated_epub
```

Expected: the scenario passes once at the 1920x1080 desktop viewport and once with iPhone SE emulation.

- [ ] **Step 5: Format and run the complete regression suite**

Run in this order:

```bash
python -m black .
inv test
inv accept
inv acceptmobile
inv playwright
inv lint
git diff --check
```

Expected: Black completes without errors; all unit, integration, desktop acceptance, mobile acceptance, existing Playwright, and pylint checks pass; `git diff --check` prints no output.

- [ ] **Step 6: Commit browser acceptance coverage**

```bash
git add tests/acceptance/conftest.py tests/acceptance/reading.feature
git commit -m "test: verify EPUB images in desktop and mobile readers"
```

- [ ] **Step 7: Verify the final branch state**

Run:

```bash
git status --short
git log --oneline -8
```

Expected: `git status --short` prints no output, and the eight task commits appear in order with no unrelated files included.
