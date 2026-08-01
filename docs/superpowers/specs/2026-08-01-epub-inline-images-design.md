# EPUB Inline Images Design

Date: 2026-08-01

Status: Approved in discussion

## 1. Objective

When a user imports a new EPUB, Lute will preserve supported images from the EPUB and display them in reading order near their original paragraphs. The surrounding text will retain all existing Lute behavior, including token highlighting, term interaction, dictionary lookup, page completion, and reading statistics.

This feature applies only to newly imported EPUB files. EPUB books imported before this feature are not migrated because Lute did not retain their source files or image resources.

## 2. Scope

### Included

- Import images referenced by spine XHTML documents.
- Preserve content-order placement at paragraph-boundary granularity.
- Display JPEG, PNG, GIF, and WebP images responsively in the reading pane.
- Preserve image alternative text and figure captions.
- Show an in-place placeholder for missing, invalid, external, or unsupported images.
- Keep normal text page editing available without providing image editing controls.
- Include imported images in deletion and backup workflows.

### Excluded

- Recovering images for previously imported EPUB books.
- Reproducing publisher CSS, floats, background images, or fixed-layout page geometry.
- Downloading remote images or decoding `data:` URLs.
- Moving, replacing, uploading, or deleting individual EPUB images from the page editor.
- Direct SVG rendering in the first version.
- Keeping the original EPUB after a successful import.

EPUB 3.3 defines GIF, JPEG, PNG, SVG, and WebP as core image media types. It also notes that SVG content documents are typically used for special cases such as cover art, manga, and comics. The first version therefore targets the raster formats used by most ordinary reflowable EPUB illustrations and represents SVG occurrences with a visible placeholder. See [EPUB 3.3 Core Media Types](https://www.w3.org/TR/epub-33/#sec-core-media-types) and [EPUB 3.3 SVG Content Documents](https://www.w3.org/TR/epub-33/#sec-svg).

## 3. Current Behavior

`lute.book.service.FileTextExtraction._get_epub_content` calls `openepub.Epub.get_text()`. That API walks spine XHTML documents and returns only collected text. Image elements and their archive resources are discarded before the `Book` business object is built.

`lute.book.model.Repository._split_pages` then tokenizes the single text string and creates `Text` records. The reading service converts each `Text` into paragraphs of `TextItem` objects, and `read/page_content.html` renders only those paragraphs.

The change therefore belongs primarily in EPUB extraction, media-aware pagination, image persistence, and the final page template. The term parser and `TextItem` calculation must continue to receive pure text.

## 4. Architecture

The implementation will introduce four focused components:

1. `EpubDocumentExtractor` reads the EPUB package, spine documents, and referenced image resources and returns an ordered import-only document model.
2. `EpubPaginator` converts that ordered model into Lute pages containing pure text plus image anchor descriptions.
3. `BookImageStorage` stages, validates, installs, serves, backs up, and removes image files without exposing archive paths.
4. `TextImage` persists the relationship between a final Lute page, an image resource, and a paragraph boundary.

Non-EPUB imports continue through the existing string extraction and page splitting path.

## 5. Import Document Model

The extractor returns an ordered list whose entries are one of:

- `TextBlock(text, block_kind)`, where `block_kind` identifies a heading, paragraph, or list item.
- `ImageBlock(source_path, media_type, alt_text, caption, availability)`.

This model exists only during import and is never stored in `Text._text`.

The extractor processes package spine entries in their declared reading order. Within each XHTML body, it walks visible content in document order without emitting duplicate text from nested block elements.

Placement normalization follows these rules:

- An image between block elements remains between those blocks.
- An image inside a paragraph is placed after that containing paragraph.
- Multiple images at the same boundary retain their source order.
- A `figcaption` associated with an image becomes that image's caption and is not emitted again as a normal paragraph.
- An image before all text is anchored before the first paragraph of the next generated page.
- An image after all text is anchored after the last paragraph of the final generated page.
- An image-only spine section between text sections is attached after the preceding text page. If it appears before all text, it is attached before the first text page.
- An EPUB with no usable text remains invalid under Lute's existing empty-book rule.

Only relative resources inside the EPUB container are eligible. Remote URLs, absolute paths, `file:` URLs, and `data:` URLs produce unavailable `ImageBlock` entries and one summarized import warning; they are never fetched.

## 6. Pagination

`EpubPaginator` respects the user's existing `split_by` and `threshold_page_tokens` settings.

- Text blocks use the configured language parser and count toward the page threshold.
- Image blocks are atomic and have a word count of zero.
- Paragraph splitting retains paragraph boundaries in the resulting `Text.text` value.
- Sentence splitting may divide a long source paragraph across pages. An image normalized after that source paragraph is attached after the page fragment containing the paragraph's final sentence.
- Each output page contains a pure text string and zero or more pending image anchors.
- After database `Text` objects have been created, pending anchors are assigned their final `text_id` and paragraph-boundary index.

A paragraph-boundary index is the number of completed paragraphs before the image. Index `0` means before the first paragraph; index `2` means after the second paragraph. A separate sequence value orders multiple images at one boundary.

## 7. Persistence

Add a `TextImage` SQLAlchemy model and schema migration with these fields:

- `id`: primary key.
- `text_id`: required foreign key to `texts`, deleted with the owning `Text`.
- `filename`: nullable random storage filename. It is null for unavailable placeholders.
- `media_type`: declared or detected media type.
- `paragraph_index`: non-negative paragraph-boundary index.
- `sequence`: non-negative order at that boundary.
- `alt_text`: optional plain text.
- `caption`: optional plain text.
- `unavailable_reason`: optional stable reason code such as `unsupported`, `missing`, `external`, or `invalid`.

`Text` gains an ordered `images` relationship. A separate book ID column is unnecessary because the owning book is available through `Text.book`.

Validated files are stored under:

```text
data/bookimages/<book-id>/<random-name>.<detected-extension>
```

Archive names are never used as output names. Repeated references to the same archive entry reuse one stored file but create separate `TextImage` rows. Unreferenced shared files are retained until the whole book is deleted.

`AppConfig` gains a `bookimagespath` property, and application startup creates that directory using the same pattern as `userimages` and `useraudio`.

## 8. Transaction and File Installation

Image extraction first writes to a unique directory under Lute's configured temporary data path. No file is installed directly from the archive into its final directory.

The import sequence is:

1. Extract and validate the EPUB into the import-only document model and staging directory.
2. Build the `Book`, `Text`, and pending `TextImage` objects.
3. Flush the database session to obtain book and text IDs without committing.
4. Move the staged files into `bookimages/<book-id>` and assign random filenames to the image records.
5. Commit the database transaction.
6. Remove any remaining staging directory.

If any step fails, the session is rolled back and both the staging directory and the newly created final book image directory are removed. A process crash may still leave an unreferenced book image directory. Automatic detection or deletion of crash-orphaned directories is outside the first-version scope.

## 9. Image Validation and Archive Safety

The importer must not trust filenames, OPF media types, XHTML attributes, or compressed sizes.

- Normalize archive paths as POSIX paths and reject absolute paths or any normalized path escaping the archive root.
- Parse package XML with an external-entity-safe XML parser.
- Allow only JPEG, PNG, GIF, and WebP after Pillow successfully identifies and verifies the file.
- Derive the stored extension and response MIME from detected content, not the source filename.
- Reject images that trigger Pillow's decompression-bomb protection.
- Reject an individual uncompressed image larger than 32 MiB.
- Stop image extraction after 512 MiB of total uncompressed image data or 5,000 image resources.
- Reject a referenced entry with a compression ratio greater than 200:1.
- Treat malformed, encrypted, missing, external, and unsupported resources as unavailable placeholders rather than serving their bytes.
- Summarize skipped resources in one post-import notice so a partially illustrated but readable book can still be imported.

SVG resources are parsed only far enough to identify them as unsupported in the first version. Their original bytes are not installed or served.

## 10. Reading Service and Template

The reading service continues to build the current nested paragraph/sentence/`TextItem` structure. It additionally loads the page's ordered `TextImage` rows and groups them by paragraph boundary.

The page content template renders:

1. Images at boundary `0`.
2. Each existing tokenized paragraph.
3. Images anchored after that paragraph.

If page editing reduces the paragraph count below an image's saved boundary, rendering clamps the boundary to the current paragraph count and displays the image at the end of the page. Adding paragraphs does not attempt to infer a new semantic position; the saved numeric boundary remains unchanged.

Available images use semantic markup:

```html
<figure class="epub-image">
  <a target="_blank" rel="noopener" href="...">
    <img loading="lazy" decoding="async" alt="...">
  </a>
  <figcaption>...</figcaption>
</figure>
```

Unavailable occurrences render a non-interactive figure containing the sanitized alternative text, caption, and a short localized unavailability label. Alternative text and captions are escaped as plain text. Captions and images do not enter Lute tokenization, word counts, sentence storage, or reading statistics.

CSS behavior is:

- Figures participate in normal document flow and do not float.
- Images use `width: auto`, `height: auto`, `max-width: 100%`, and a viewport-relative maximum height.
- Images use `object-fit: contain` and are centered without enlarging small source images.
- Captions wrap normally and remain within the reading column on desktop and mobile.

Refreshing terms, changing a word status, or reloading page content must preserve the image figures because the refreshed endpoint loads both paragraphs and anchors.

## 11. Image Route

Add a route shaped as:

```text
/bookimages/<book-id>/<filename>
```

Before serving a file, the route verifies that:

- the book exists;
- at least one `TextImage` belonging to that book references the exact random filename;
- the filename contains no path separators;
- the file exists under that book's image directory.

The response uses the stored, validated MIME type and includes `X-Content-Type-Options: nosniff` and `Cache-Control: private, max-age=86400`. A missing or unauthorized resource returns HTTP 404. The route never accepts an arbitrary path segment.

Clicking a displayed raster image opens this same validated resource in a new tab at its natural dimensions.

## 12. Editing, Deletion, and Backup

- Existing page text editing remains available.
- The page editor does not expose, move, replace, or delete image anchors.
- Deleting a page cascades its `TextImage` rows. Shared files remain until book deletion.
- Deleting a book commits the database deletion and then removes `bookimages/<book-id>`. A filesystem failure is logged and shown as a non-fatal warning; the deleted database records are not recreated.
- The backup service mirrors `bookimages` into `bookimages_backup` alongside the existing database backup and `userimages_backup`.
- Restore documentation must state that `bookimages_backup` must be restored with the database to recover EPUB illustrations.

## 13. Error Handling

Fatal errors reject the complete import and clean up all staged data. Fatal cases include an invalid EPUB container, malformed package/spine data, DRM-protected content, an empty text result, unsafe archive structure, and extraction-limit violations.

Per-image errors are non-fatal and create placeholders. These include unsupported formats, missing references, invalid image bytes, blocked external references, and individual oversized images.

The importer emits at most one user-facing summary notice with counts grouped by reason. Detailed source paths and exception information go to application logs without exposing raw archive markup in rendered HTML.

## 14. Test Strategy

### Unit Tests

- Extract text and images in spine order from a purpose-built illustrated EPUB fixture.
- Cover images before, between, inside, and after paragraphs.
- Preserve repeated references, captions, alternative text, and multi-image ordering.
- Resolve valid relative paths and reject traversal, absolute, remote, file, and data URLs.
- Validate JPEG, PNG, GIF, and WebP content independently of extensions and declared MIME types.
- Produce placeholders and summarized warnings for SVG, missing, invalid, and oversized resources.
- Enforce entry count, per-image size, aggregate size, compression ratio, and decompression-bomb limits.
- Paginate with both paragraph and sentence modes, including an image-only spine section.
- Map pending anchors to final text IDs and paragraph boundaries.
- Clamp anchors after text edits reduce the paragraph count.
- Cascade page image records and retain shared files until book deletion.

### Integration Tests

- Upload an illustrated EPUB through the existing book form and verify database rows and installed files.
- Verify rendered HTML order around tokenized paragraphs.
- Verify image route ownership checks, MIME types, security headers, caching, and 404 behavior.
- Verify term refresh endpoints preserve figures.
- Verify a failed import leaves no book, image rows, staging files, or final image directory.
- Verify book deletion removes the final directory and backup creation copies it.
- Re-run existing TXT, PDF, subtitle, URL, and plain EPUB import tests unchanged.

### Browser Tests

- Confirm images appear in the correct reading order on desktop and mobile viewports.
- Confirm large images fit the reading column and viewport without horizontal overflow.
- Confirm small images are not enlarged.
- Confirm captions wrap and no text or controls overlap images.
- Confirm clicking an image opens the validated full-size resource.
- Confirm unavailable placeholders are legible and non-interactive.

## 15. Acceptance Criteria

The feature is complete when all of the following are true:

1. A new EPUB containing valid JPEG, PNG, GIF, or WebP references imports successfully and displays every referenced image near its original paragraph in spine order.
2. Surrounding text retains existing Lute token, dictionary, status, page completion, and statistics behavior.
3. Editing page text does not remove images; invalidated paragraph boundaries render at the page end.
4. Unsafe or unsupported resources are never served and produce visible placeholders plus one summarized warning.
5. Import failure leaves no partial database or filesystem state.
6. Page deletion, book deletion, backup, and refresh workflows handle image records and files as specified.
7. Existing non-EPUB behavior and text-only EPUB imports do not regress.
8. Desktop and mobile browser tests show responsive images without overflow or overlapping content.
