# AI Study Assistant | PDF OCR and Windows desktop plan

## Target experience

Open the Windows app, select a project and drag in a PDF. One import saves the original, reads the text on every page, saves each displayed image and runs OCR on it. The document viewer shows the page, images and recognized text. A question about text inside an image can return an answer linked to that page.

**First release target** — Windows 10 and 11 x64, one user per PC, English and Arabic OCR, a portable download and an installer. The desktop interface uses C#, .NET Framework 4.8, WPF and XAML. The Python backend owns document processing, storage and AI calls. A root-level PowerShell build script compiles, tests and packages the app.

**Image storage decision** — Keep every displayed raster image, including logos, diagrams and repeated placements. Store one copy of identical image data per document and a separate record for every placement. A diagram with no readable words still appears in the viewer. OCR recognizes text in a diagram. Interpreting its visual meaning would require a separate feature.

**Offline behavior** — Import, OCR, viewing and text search work locally. Semantic search and answers use the configured embedding and generation providers. When a remote provider is selected, it receives the relevant text. A missing key or network outage leaves the document readable and eligible for indexing later.

## How the pieces fit together

```mermaid
flowchart TD
    W[WPF desktop app] --> A[Local FastAPI backend]
    A --> J[Save original and queue import]
    J --> P[Read every PDF page]
    P --> N[Extract native text]
    P --> I[Save displayed images and placements]
    I --> O[OCR each image or scanned page]
    N --> M[Merge text and remove duplicates]
    O --> M
    M --> D[Save pages and searchable chunks]
    D --> S[Local text search and page viewer]
    D --> Q[Embed and index in Qdrant]
    Q --> R[Answer with page and image references]
    S --> W
    R --> W
```

## Phase 0 — Establish a working baseline (complete)

**Verified in the Agent Conda environment** — Python 3.10.22 x64, PostgreSQL on port 5400 and local Qdrant. The asset backup contains 36 PDFs and 360 PNGs across five project folders, plus two repository files. The Docker engine had no existing project database or volume. The initial backup restored successfully into a disposable database. The new Alembic revision handles fresh databases and preserved an existing test project. Synthetic TXT and PDF imports returned two chunks, and the configured Cohere provider answered a question using the correct chunk.

1. The old `frontend/` was removed from the project before implementation. Its archive is in the sibling folder `AI-Study-Assistant-frontend-archive`. Keep the logo and API route list available for Phase 5. Inventory the current project files, PostgreSQL records and local Qdrant collections. Back up the database and `src/assets/` before migration.
2. Activate the existing `Agent` Conda environment and install the pinned dependencies. This PC has the .NET Framework runtime and Framework MSBuild. The .NET Framework 4.8 reference assemblies were absent from the standard Developer Pack path. Verify or install the targeting pack in Phase 5. [Microsoft developer packs](https://learn.microsoft.com/en-us/dotnet/framework/install/guide-for-developers)
3. Verify the NLP controller types, response signals and asset IDs in batch processing. Check provider imports and the Cohere chat and embedding calls.
4. Apply the schema baseline with Alembic. The first revision is empty. Revision `7d4f92ce160b` creates missing tables and checks existing columns before adopting tables.
5. Capture a baseline using one text PDF and one TXT file. Record the upload ID, page text, chunk count, search result and answer. Use a deterministic test provider for repeatable tests and one configured provider for an end-to-end check.

**Exit check** — The backend starts in a clean environment, the current text flow works and a backup can be restored. Keep the OCR work in a separate change so any regression can be traced.

## Phase 1 — Connect the services to the existing process route (complete)

**Verified through the API** — Upload returns file and asset IDs. Processing reads native text and runs page-level Tesseract OCR on scans and mixed pages. English and Arabic test images both produced the expected text. A query about a fact found only in an image returned the correct answer. Missing Tesseract produces HTTP 503 on an OCR request and preserves previously stored chunks. Separate image files and per-image recognition begin in Phase 2.

| File | Verified behavior |
| --- | --- |
| `src/controllers/ProcessController.py` | Calls the PDF and TXT parsers through the existing `FileParser` adapter. |
| `src/services/document_processing/ParserFactory.py` | Handles uppercase extensions and imports optional formats only when requested. |
| `src/models/schemas/` | Provides OCR blocks, results, preprocessed images, geometry and table models. Tests cover coordinates and JSON serialization. |
| `src/helpers/config.py` and `src/.env.example` | Define OCR, PDF and image preprocessing settings with defaults. |
| `src/requirements.txt` | Pins the backend dependencies. Separate requirements files cover development, optional formats and PaddleOCR. |
| `src/routes/data.py` | Validates files before creating assets. Rejects empty, corrupt and password-protected PDFs. Reports OCR and review page counts. |

Use **Tesseract first**. The existing adapter maps `en` and `ar` to `eng` and `ara`, and accepts `en+ar`. Bundle the executable, DLLs and `eng`, `ara` and `osd` language files. Resolve them from the application directory and run a startup check. The supplied PaddleOCR adapter accepts a single language and may fetch model weights on first use. Evaluate it as an optional second provider after testing the first release. [Tesseract language data](https://github.com/tesseract-ocr/tessdata)

The current defaults are 300 DPI, a 16-million-pixel budget, a 60-second OCR timeout and a 0.70 review threshold. The PDF loop visits all pages. The frame limit still applies to standalone multipage image files.

**Exit check** — Calling the existing process API for a text PDF, scan and mixed PDF reaches the new parser. The text PDF preserves its selectable text and the scan produces recognized text. The API reports a missing OCR engine clearly.

## Phase 2 — Save images and recognize their text (complete)

**Verified in the Agent environment** — The parser saves image files and a per-document JSON manifest. PostgreSQL publishes its reference alongside the chunks. The images API returns page placements, raw OCR, word coordinates and previews. Search results include the file, page, image and placement IDs. A PostgreSQL and Qdrant integration check verified the links after processing a repeated screenshot twice. Tests cover inline images, transparency, rotation, tiled scans, duplicate text layers, blank pages and crop fallback.

1. **Read each page once.** Preserve native text, blocks, tables, page number, rotation and dimensions. Enumerate displayed images with `page.get_image_info(xrefs=True)`. Record the page, placement order, bounding box and transform for each occurrence. [PyMuPDF page methods](https://pymupdf.readthedocs.io/en/latest/page.html)
2. **Save actual image data.** Use `document.extract_image(xref)` for referenced images. Preserve the original format where possible and reconstruct transparency for previews. For inline images, match image blocks from the page dictionary. If extraction fails, save a rendered crop and label it as a crop. Keep the original PDF for verification. [PyMuPDF image extraction](https://pymupdf.readthedocs.io/en/latest/recipes-images.html)
3. **Run OCR by page type.** Use the rules below. Reuse `OCRService.process_image()` and the existing preprocessing and coordinate mapping. For a repeated image, reuse recognition when the visible content and settings match. Map the result separately to each placement.
4. **Merge once.** Keep the native text and insert unique OCR lines in reading order. Extend the existing overlap check to handle word-level Tesseract output, punctuation and Arabic normalization. Use both geometry and text so identical labels at different positions survive. Store raw OCR separately for inspection.
5. **Keep evidence.** Store word boxes in unrotated PDF points and apply the page rotation only for display. Include a source ID, provider, language, confidence and recognition status. Mark uncertain text for review. Keep empty images available without creating empty chunks.

| PDF page | Processing rule |
| --- | --- |
| Selectable text only | Extract normally. Skip OCR. |
| Text plus a screenshot, chart or photo | Save each image and OCR its visible region. Keep native text and add unique image text. |
| Full-page scan | Save the scan and run one recognition pass. Use the existing full-page renderer for tiled or distorted scans and link results to the relevant placements. |
| Scan with an existing text layer | Save the scan, run OCR and suppress overlapping duplicate text in the searchable version. |
| No selectable text or raster image | Render once to catch outlined text. Keep a true blank page in the page list without adding a chunk. |

**Exit check** — A PDF with a typed paragraph and a screenshot containing a unique phrase returns both in search. Opening the screenshot shows its OCR result. A repeated logo has one stored image and the correct page links. A rotated scan displays highlights in the right positions.

## Phase 3 — Make import automatic, recoverable and searchable (complete)

**Implemented** — Upload with `?auto_process=true` to queue an import. One local worker resumes unfinished jobs on startup. PostgreSQL stores the current job on each asset. Project-local SQLite checkpoints hold parsed PDF pages until publication. Retry reuses completed pages when the document and OCR settings match, then regenerates the embeddings. The page splitter preserves image and placement references. Optional NLP normalization remains deferred until it can preserve those references. See the [API and test instructions](../README.md#import-a-document-in-the-background).

**Verified in the Agent environment** — The integration tests used disposable PostgreSQL databases, disk-backed Qdrant and deterministic OCR and model responses. A 52-page PDF returned first- and last-page search hits. A second import resumed after worker shutdown without parsing completed pages again. Reprocessing it twice left exactly one vector per committed chunk and preserved the first document. Tests also cover cancellation, retry, unavailable embeddings, OCR review, overlapping uploads and citation numbers. A separate automatic import used real Tesseract to retrieve an image-only phrase from a mixed PDF with a repeated screenshot.

1. Add an opt-in automatic processing flag to the existing upload endpoint. WPF sets it on every import. Return the asset and job IDs immediately after saving the original. Keep the manual process endpoint for existing callers and reprocessing.
2. Use one local background worker for PDF and OCR on the desktop. Reuse the checkpoint and locking logic in `services/document_processing/Jobs.py`. Supply the missing job schemas and reconcile `app_setting` versus `app_settings`, the missing `preprocessed` argument and the missing NLP settings. Use the existing page splitter first. Integrate the optional normalization pipeline after its evidence mapping passes tests.
3. Persist progress per page. Record queued, processing, review needed, indexed, failed and cancelled states. Allow retry from the last completed page. Keep the previous successful document available during a retry. Publish new files and records as a version and clean up abandoned temporary files on restart.
4. Store the original, extracted images and previews under the document's project directory. Save page text, image placements and OCR results once. Store only compact references in chunk metadata. Use one-based page numbers and retain support for existing chunks with older page metadata.
5. Replace chunks for the affected asset in a transaction. Reserve full-project reset for an explicit project rebuild. Keep stable point IDs based on chunk UUIDs and remove stale vectors for that asset. Phase 0 verified a single reset and stable ordering across a 72-chunk rebuild.
6. Add document titles to the source references from Phase 2. Carry them into answers with page numbers, excerpts and image references. Validate answer citations against the retrieved results.

**Exit check** — Import a document with more than 50 chunks and more OCR pages than the old limit. Search the first and last pages. Restart halfway through a second import, resume it and reprocess a single file. Both documents remain searchable without duplicate chunks or stale results.

## Phase 4 — Prepare the backend for a single PC (complete)

**Implemented** — The [desktop launcher and integration guide](../desktop/README.md) cover the Windows host, SQLite library, local API and read-only PostgreSQL import. The desktop profile creates its schema at startup and uses SQLite FTS5 for keyword search. PostgreSQL remains the server profile. Both profiles use [Qdrant local mode](https://github.com/qdrant/qdrant-client#local-mode) when semantic search is configured.

**Verified on the development PC** — The Agent test suite exercised SQLite and disposable PostgreSQL databases, sample library migration, Arabic and English search, page previews, document deletion, restart recovery and a compiled C# host with per-launch authentication and protected keys. A separate test used real Tesseract to find an image-only phrase without an AI key or reachable PostgreSQL host. Clean-machine installation and redistribution checks remain in Phase 6.

- Replace PostgreSQL-specific UUID and JSONB declarations with portable SQLAlchemy types and PostgreSQL variants. Add the SQLite driver and migrations for projects, documents, pages, images and placements. Enable foreign keys and use SQLite full-text search for offline keyword queries.
- Put writable files under `%LOCALAPPDATA%\AIStudyAssistant\` with separate folders for documents, indexes, settings and logs. Use relative asset paths. Keep a single owner of the local Qdrant directory.
- Provide an import tool for current PostgreSQL projects and `src/assets/files/`. Preserve IDs and original filenames where available. Verify file counts and sample text before switching. Rebuild the vector index from stored chunks when required.
- Add project creation, naming and listing, document listing, page and image retrieval, job progress, retry, cancellation and deletion. Check project ownership for each asset. Deleting a document should remove its images, chunks and vectors without affecting other documents.
- Start FastAPI on a loopback-only port with a per-launch token. WPF waits for readiness, monitors the child process and shuts it down cleanly. Disable development reload in the packaged build. Store provider keys using Windows per-user protection and pass them to the backend at runtime. [Windows data protection](https://learn.microsoft.com/en-us/dotnet/standard/security/how-to-use-data-protection)

**Exit check** — A new Windows user can open a local library and import a PDF without Docker or a database server. A migrated library opens and existing documents are readable. Offline keyword search works with the network disconnected.

## Phase 5 — Build the new WPF frontend (complete)

The [desktop solution](../desktop/AIStudyAssistant.sln) contains the .NET Framework 4.8 x64 WPF application and an integration test project. XAML views and view models use an asynchronous HTTP client. The app launches the Python backend and owns its lifetime. See [build and test instructions](../desktop/README.md).

| Screen | Main actions |
| --- | --- |
| Library | Create and rename projects, drag in PDFs, see page and image counts, retry or cancel imports. |
| Document viewer | Navigate page thumbnails, zoom, select an image, see native and OCR text, highlight its source and review uncertain results. |
| Search and questions | Search text locally, ask the configured AI provider a question, open the exact page or image from a result. |
| Settings | Choose English, Arabic or both, check OCR languages, configure AI keys and see storage location. |

Use the backend's rendered page previews in WPF. Load pages on demand and cache only nearby previews. Show progress such as “Page 18 of 75 · 6 images saved” while keeping navigation responsive. Support Arabic right-to-left text, keyboard navigation and Windows display scaling.

**Frontend cutover** — Restored the archived logo, checked the previous API route list against FastAPI and implemented the current endpoints. The WPF integration test verifies a mixed PDF, an Arabic TXT filename, real OCR highlights, native text, citation navigation, settings restart and offline Arabic search. It uses deterministic model responses. [Library](screenshots/library.png) and [reader](screenshots/pdf-reader.png) screenshots come from the test window.

**Exit check** — A user can complete the entire workflow from the Windows app without a browser, terminal or manual API calls.

## Phase 6 — Build and package (local tests passed, second PC pending)

Run [build.ps1](../build.ps1) from the repository root in the Agent Conda environment. The script replaces the files in `dist` only after both packages pass their local tests. See the [Windows release guide](Windows-release.md) for prerequisites, test coverage and remaining checks.

1. Verify the x64 toolchain, restore pinned Python and NuGet dependencies and run backend tests.
2. Compile the WPF solution with MSBuild so XAML and resources are included. Run desktop tests for import, progress, cancellation and source navigation. [WPF build process](https://learn.microsoft.com/en-us/dotnet/desktop/wpf/app-development/building-a-wpf-application-wpf)
3. Bundle Python and the backend as a PyInstaller folder. Include model templates, language profiles, database migrations, native libraries, Tesseract and language data. Test the packaged paths with spaces and Arabic characters. [PyInstaller packaging](https://www.pyinstaller.org/en/stable/operating-mode.html)
4. Produce `dist/AIStudyAssistant-Portable.zip` with a launchable `AIStudyAssistant.exe` and its runtime folder, plus `dist/AIStudyAssistant-Setup.exe` for a per-user install. Both packages use the same backend. Exclude development credentials, personal PDFs, databases and logs.
5. Verify redistribution terms for bundled dependencies before publishing, including the PyMuPDF licensing choice. [PyMuPDF licensing](https://pymupdf.readthedocs.io/en/latest/about.html)
6. Install and run both builds on clean Windows 10 and 11 x64 test machines. Test an upgrade with existing data, a restart during OCR, missing provider credentials and an offline first launch.

**Exit check** — Both downloads open on a second PC with the required .NET Framework runtime. Import and local search work without a separate Python, Tesseract or database installation. With a configured provider, a question about a screenshot opens the correct source page.

## Release tests

| Fixture | Expected result |
| --- | --- |
| Text-only PDF and TXT | Existing text remains searchable. No unnecessary OCR calls. |
| Mixed PDF with an inline image, a transparent logo and a repeated screenshot | Every placement is recorded. The screenshot's unique text is searchable and opens the correct image. |
| English, Arabic and bilingual scans | Text is readable in the correct direction. Compare character and word errors against verified samples using `services/ocr/evaluate.py`. |
| Rotated, cropped and tiled scans | Correct reading order and page highlights. The same text is indexed once per occurrence. |
| Searchable scan with a hidden text layer | Native and OCR duplicates produce one searchable passage. |
| Blank page, photo without text, corrupt PDF and password-protected PDF | Blank pages remain visible, photos are saved, and invalid inputs produce a clear error. |
| Large PDF, interrupted job and repeated import | All pages are accounted for. Resume and retry preserve existing results and avoid duplicate records. |
| Two projects containing similarly named files | Results, previews and deletion stay within the selected project. |

**Next milestone** — Run [Verify-Windows.ps1](../packaging/Verify-Windows.ps1) against both packages on a clean second PC, then check Start menu launch, upgrades and uninstall using the [Windows checklist](Windows-release.md#verify-a-clean-machine).
