# Miftah — UI/UX and API guide

A student can drop a lecture PDF into a project, search for a term printed inside a screenshot and open the exact page to verify it. The same workflow works offline for typed notes, scanned pages and mixed PDFs. With AI configured, the student can also ask a question and follow a citation back to the source.

**Design goal** — Keep the original document, the extracted text and the evidence for an answer within easy reach. A student should be able to study a document even when an AI provider is unavailable.

[Current library](screenshots/tauri-library.png) · [Current PDF reader](screenshots/tauri-reader.png) · [Desktop setup](../desktop/README.md) · [Endpoint reference](#endpoint-reference) · [Design checks](#design-checks)

## How the project works

The Windows client uses C#, WPF and XAML on .NET Framework 4.8. It starts a local Python FastAPI process. SQLite stores the desktop library and its full-text search index. PyMuPDF reads PDF pages and renders previews. Tesseract recognizes English and Arabic text. Qdrant stores vectors for semantic search. The default AI providers are Cohere for embeddings and OpenAI for answers.

```mermaid
flowchart TD
    A[Choose a project and import PDF or TXT] --> B[Save original and queue import]
    B --> C[Read page text and locate images]
    C --> D[Save images and run OCR where needed]
    D --> E[Merge text and retain source locations]
    E --> F[Local reader and keyword search]
    E --> G[Optional embeddings and semantic search]
    G --> H[AI answer with citations]
    H --> I[Open the cited page or image]
    F --> I
```

Each PDF page is checked for pictures even when it already contains selectable text. The parser keeps native text, saves visible images and runs OCR on image regions or pages that need recognition. It merges the results while avoiding duplicate text. An image reused across pages can share one stored file while each occurrence keeps its own coordinates and OCR evidence. A UTF-8 TXT file becomes one readable page.

## Screen design

The React and Tauri workspace follows the Ember & Teal design from the Stitch export. The toolbar switches between Light and Dark immediately. Select System under Appearance to follow Windows. [Ask and citations](screenshots/tauri-chat.png) · [Settings](screenshots/tauri-settings.png)

| Surface | Information and controls | Important states |
| --- | --- | --- |
| Project navigation | Project names, document counts, create, rename and switch. Keep the selected project visible. | Empty library, empty project, loading, unavailable backend. |
| Library | Drop area, file picker, title filter, document type, size, pages, images, progress and actions. | Uploading, queued, reading, indexing, ready, review, local only, failed and cancelled. |
| Reader | Page strip, zoom, page controls, original preview, selectable text, native-only toggle, OCR highlights and image inspector. | Loading, text-only, mixed page, scan, blank page, missing preview and low confidence. |
| Search | Project-wide keyword field, result count, title, page, excerpt and more results. | Empty query, searching, no matches, results and request failure. |
| AI chat | Question, answer, numbered sources, excerpts and links into the reader. | Provider setup, indexing required, waiting, answer, no answer and provider error. |
| Settings | OCR language, installed packs, provider keys, storage location and restart status. | Missing language pack, missing keys, saving, restarting and ready. |

### Desktop layout

Projects stay on the left. Search opens a project-wide results list. In the reader, Ask replaces the inspector with the conversation. Select Ask again to inspect Text, Images or Sources. At narrower widths the thumbnail strip collapses and the page controls stay available.

```text
Projects             Physics / Lab manual.pdf              Search   Ask   Settings
                     Page 4 of 12    Previous   Next      Zoom −  100%  +
+ New project        ┌─────────┬─────────────────────┬─────────────────────────┐
  Physics       3    │ Pages   │ Original PDF page   │ Text   Images   Sources │
  Chemistry     2    │ 3       │                     │ Image 2                 │
                     │ 4       │ Highlighted words   │ Room 482                │
  Add files          │ 5       │ in the selected     │ Review OCR              │
                     │         │ screenshot          │ Show native text only   │
                     └─────────┴─────────────────────┴─────────────────────────┘
                     Back to results
```

Use visible focus, keyboard navigation and text labels for every status. Keep Arabic and English passages readable in their own direction. Preserve the PDF's original geometry when displaying right-to-left text. Provide a selectable text view alongside the page image so students can copy passages and use assistive technology.

## User journeys

### 1. Open the app and import a file

1. Check readiness, then load projects and the selected project's documents. If the library is empty, offer **Create project** and **Add files**. The current WPF app creates **My studies** on the first drop.
2. Accept PDF and UTF-8 TXT. Show the limit from `file_limit_mb` (default 10 MB). For a multi-file drop, send a separate upload for each file and report failures by filename.
3. Use `auto_process=true`. Distinguish the upload from processing. HTTP 202 means the file was saved and queued. Refresh the document list to get the title, IDs and current job.
4. Poll while work is active. The WPF app refreshes documents about every 900 ms. Show an indeterminate indicator until `total_pages` is positive. During indexing, display `embedded_chunks` separately from page progress.
5. On restart, reload the library and current jobs. The worker resumes interrupted imports. Keep the previous published revision available during reprocessing. Open a document when `processed` is true and `page_count` is positive.

### 2. Read and inspect a page

Fetch page JSON and, for PDFs, a PNG preview. Load nearby thumbnails on demand. Render TXT directly from `text`. If the preview fails, keep the text and navigation available. Use `text_blocks` for native text and `ocr_blocks` for recognized words. Selecting a picture opens its preview, `raw_text`, confidence and review flag.

Use the following fields to position overlays.

| Field | Meaning |
| --- | --- |
| `page_number` / `page` | One-based reader page / zero-based PDF metadata. Use `page_number` in URLs. |
| `text` | Merged page text used by local search. |
| `text_blocks[]` | Original text, bounds and optional font details. |
| `ocr_blocks[]` | Text, confidence, polygon, bounding box and associated placement IDs. |
| `images[]` | Image and placement IDs, order, source, bounds, raw OCR text, confidence and review flag. |
| `needs_ocr_review` | Show a review action on the affected page or picture. Confidence is a fraction from 0 to 1. |
| `source_width`, `source_height`, `rotation` | Unrotated PDF dimensions and page rotation. |
| `width`, `height` | Displayed page dimensions after rotation. |

PDF boxes use `[left, top, right, bottom]` in unrotated PDF points. For a box at `(x,y)` with size `w × h`, let `W` and `H` be the source dimensions. Rotate before scaling to the displayed page.

| Rotation | Display rectangle (left, top, width, height) |
| --- | --- |
| 0° | `x, y, w, h` |
| 90° | `H − y − h, x, h, w` |
| 180° | `W − x − w, H − y − h, w, h` |
| 270° | `y, W − x − w, h, w` |

Scale by the displayed page width divided by `width`. Place the overlay at the page's origin inside the viewport. Recalculate after zoom or resize. The current WPF implementation is in [ViewModels.cs](../desktop/App/ViewModels.cs) and [Reader.cs](../desktop/App/Reader.cs).

### 3. Search or ask a question

- **Keyword search** works offline. All entered words must occur on the same page. Show the title, page and excerpt. Open the result by `asset_id` and `page_number`. Match the query against the page's OCR blocks and text locally to highlight words.
- **Semantic search** ranks passages by meaning and requires embeddings. A passage can carry image and placement IDs. Let students open the source even when the excerpt contains no exact query words.
- **AI chat** requires embeddings, generation and indexed documents. Each question is independent. The current UI keeps the transcript in memory for the selected project. Show `citations` when present. Otherwise label `sources` as retrieved passages. Keep internal prompts and provider history out of the conversation view.
- **Source navigation** opens the page first. Match `placement_ids` to the page's pictures, then try `image_ids`. If neither matches, keep the page open. A repeated image may have several placements, so prefer the exact placement. Preserve the query and scroll position when returning.

### 4. Configure providers and privacy

The desktop host saves OCR language (`en`, `ar` or `en+ar`) and protects provider keys with Windows DPAPI for the current user. Saving restarts the backend. Recheck readiness and reload the library. Offer **Index** on documents waiting for embeddings and **Reprocess** to apply changed OCR settings to an existing file.

Explain data use before enabling AI. Local reading, OCR and keyword search use the student's PC. With remote embeddings configured, automatic indexing sends extracted chunks to the provider. Asking a question sends the query and retrieved passages to the AI services. Settings, chat history and the file picker are client responsibilities.

## Endpoint reference

The tables cover the application operations. Paths include the full `/api/v1` prefix. The WPF HTTP client already includes that prefix in its base address. Send JSON bodies with `Content-Type: application/json` except for multipart uploads. Success is HTTP 200 unless marked otherwise. **Desktop only** means the route requires the SQLite desktop profile. The remaining routes work in both profiles.

| Runtime | Connection |
| --- | --- |
| Windows desktop | The host launches the backend on `127.0.0.1` with a dynamic port. Read the private stdout handshake `{"port":…,"token":"…"}`. Send `Authorization: Bearer <token>` on every request. Keep the token in memory and refresh it after restart. |
| PostgreSQL development server | Default address `http://127.0.0.1:5000`. Use the [interactive API](http://127.0.0.1:5000/docs) when running locally. |

FastAPI also provides `/openapi.json`, `/docs`, `/docs/oauth2-redirect` and `/redoc` via GET and HEAD for development. See [server setup](../README.md#postgresql-development-server).

### Identifiers

| ID | Use |
| --- | --- |
| `project_id` | Integer identifying the workspace. Use the selected project's ID throughout a flow. |
| `asset_id` | Integer identifying a document. Use it for reader, original and delete routes. |
| `file_id` | Generated stored filename. URL-encode it as a single path segment. Use it for jobs, processing and images. Display `title` to the student. |
| `job_id` | UUID of the current import. A fresh reprocess can replace it. |
| `image_id` | Stored image identifier within the document. |
| `placement_id` | One occurrence on a page, such as `p4-i2`. Use it for selection and overlays. |

### Startup and projects

| Method | Path | Request and response |
| --- | --- | --- |
| GET | `/api/v1/` | Returns `message` and `version` for the About view. |
| GET | `/api/v1/ready` | Returns `ready`, `profile`, `ocr`, `language`, `ocr_languages`, `file_limit_mb`, `keyword_search`, `embeddings` and `generation`. Use the capability flags to enable controls. |
| GET | `/api/v1/projects` | Returns `projects[]` with `project_id`, `name` and `document_count`, newest ID first. |
| POST | `/api/v1/projects` | Send `{"name":"Physics"}`. HTTP 201 returns `project_id` and `name`. |
| PATCH | `/api/v1/projects/{project_id}` | Send `{"name":"Physics II"}`. Returns the updated ID and name. |
| GET | `/api/v1/projects/{project_id}/documents` | Returns `documents[]` with `asset_id`, `file_id`, `title`, `size` in bytes, `job`, `page_count`, `image_count`, `processed` and `indexed`. |

Names are trimmed and must contain 1–160 characters. Counts, `job` and `indexed` can be null. Use the document's `indexed` flag to decide whether it is available for AI. The library title filter runs in the client. The API supports renaming projects and deleting individual documents.

### Upload, processing and jobs

| Method | Path | Request and response |
| --- | --- | --- |
| POST | `/api/v1/data/upload/{project_id}` | Multipart field `file` with `application/pdf` or `text/plain`. Query `auto_process=true` returns HTTP 202 with `signal`, `file_id`, `asset_id` and top-level job fields. Default `false` returns the IDs and signal only. |
| POST | `/api/v1/data/jobs/{project_id}` | Send `{"file_id":"aB3dE5fG_notes.txt"}` using the stored ID. HTTP 202 returns the current job, creating a fresh one if none is active. |
| GET | `/api/v1/data/jobs/{project_id}` | Returns `jobs[]` with the current job for each document that has one. |
| GET | `/api/v1/data/jobs/{project_id}/{job_id}` | Returns one job with progress, result and error. |
| POST | `/api/v1/data/jobs/{project_id}/{job_id}/cancel` | No body. Returns the job. Active jobs become `cancelled`. Wait for the current operation to stop before deleting. |
| POST | `/api/v1/data/jobs/{project_id}/{job_id}/retry` | No body. Returns the job. Requeues `failed`, `cancelled` or `awaiting_index` with the same ID. |
| POST | `/api/v1/data/process/{project_id}` | Synchronous processing. Send `{"file_id":"aB3dE5fG_notes.txt"}` for one file or `{}` for all. Returns `signal` and processing totals. Use background jobs for interactive imports. |

Both processing requests accept `chunk_size` (default 100 characters) and `overlap_size` (default 20, at least zero and smaller than the chunk). Only synchronous whole-project processing supports `do_reset: true`. Confirm a project-wide reset before sending it.

Job responses include `asset_id`, `file_id`, `job_id`, `status`, `attempts`, `completed_pages`, `total_pages`, `saved_images`, `embedded_chunks`, chunk settings, nullable `error` and nullable `result`. The nested `job` in a document uses the parent document's IDs. Processing totals are `processed_files`, `inserted_chunks`, `image_count`, `unique_images`, `ocr_pages` and `review_pages`.

| Status | Suggested label and action |
| --- | --- |
| `queued` | Queued · Cancel |
| `processing` | Reading · Show completed pages and saved images · Cancel |
| `indexing` | Indexing · Show embedded chunks · Cancel |
| `indexed` | Ready for AI · Read or ask |
| `review_needed` | Review OCR · Open flagged pages. Check `indexed` separately. |
| `completed` | Ready · No indexable text. Offer the original and page preview. |
| `awaiting_index` | Local only · Read and search the published version. Offer Settings for missing keys or Index for a retry. |
| `failed` | Import failed · Show a readable reason and Retry. |
| `cancelled` | Cancelled · Retry or remove once the worker stops. |

Retry can reuse PDF checkpoints when the file and OCR settings match. Reprocessing with a fresh job starts over. A first import can publish local text even if embeddings fail. A replacement can keep the earlier indexed revision while waiting. Use the published document flags alongside the job status.

### Reader, images and document removal

| Method | Path | Request and response |
| --- | --- | --- |
| GET | `/api/v1/projects/{project_id}/documents/{asset_id}/original` | Original file bytes with the original filename. |
| GET | `/api/v1/projects/{project_id}/documents/{asset_id}/pages/{page_number}` | **Desktop only.** Returns the published page JSON, merged text and placements. |
| GET | `/api/v1/projects/{project_id}/documents/{asset_id}/pages/{page_number}/preview` | PDF page as PNG. Add `?thumbnail=true` for a smaller image. |
| GET | `/api/v1/data/images/{project_id}/{file_id}` | Full manifest with `pages[]`, including text, image placements and OCR evidence. Use for a document-wide image gallery or review queue. |
| GET | `/api/v1/data/images/{project_id}/{file_id}/{image_id}` | Image preview bytes by default. Add `?preview=false` for the stored source. A `crop` source is a rendered fallback. |
| DELETE | `/api/v1/projects/{project_id}/documents/{asset_id}` | **Desktop only.** HTTP 204, empty body. Removes the document, chunks, associated vectors and files. Confirm with the title first. HTTP 409 means processing is still active. |

Fetch binary content with the same authentication as JSON. Use the image endpoint for bytes instead of treating the manifest's `file` or `preview` fields as URLs. Image sources are `embedded`, `inline` or `crop`.

### Miftah desktop operations

| Method | Path | Behavior |
| --- | --- | --- |
| POST | `/api/v1/projects/{project_id}/documents/{asset_id}/pages/{page_number}/equation` | Send a corrected string in `corrected` and an optional `placement_id`. An empty string clears the saved correction. Search reflects the edit immediately. |
| DELETE | `/api/v1/projects/{project_id}` | Confirm project name and file count. Active imports return 409. Both deletion endpoints return 202 for pending cleanup and 204 for completed cleanup. |
| POST | `/api/v1/projects/cleanup/retry` | Retry pending file and vector cleanup. A 409 indicates that cleanup still needs attention. |

Choose Light, Dark or System in Settings. OpenRouter uses a separate encrypted key and an editable chat model ID. Changing the chat selection leaves embedding settings independent. The embedding selector also supports OpenRouter. Test embedding sends a sample string and displays the vector dimension. A project with incompatible vectors returns `requires_rebuild: true` in its document list. Rebuild with `do_reset: 1` after confirming the provider and model. Semantic search and answers return 409 until the rebuild succeeds.

### Search, indexing and AI

| Method | Path | Request and response |
| --- | --- | --- |
| POST | `/api/v1/projects/{project_id}/search` | **Desktop only.** Send `{"text":"solar lab","limit":25,"offset":0}`. Returns `results[]` with `asset_id`, `file_id`, `title`, `page_number` and `excerpt`. |
| POST | `/api/v1/nlp/index/push/{project_id}` | Send `{}` to index project chunks or `{"do_reset":1}` to rebuild. Returns `signal` and `inserted_items_count`. Requires embeddings. |
| GET | `/api/v1/nlp/index/info/{project_id}` | Returns `signal` and `collection_info`. HTTP 404 if the collection is unavailable. |
| POST | `/api/v1/nlp/index/search/{project_id}` | Send `{"text":"Where is the lab?","limit":5}`. Returns `signal` and semantic `results[]` with passage text, score and source fields. Requires embeddings. |
| POST | `/api/v1/nlp/index/answer/{project_id}` | Same request as semantic search. Returns `signal`, `answer`, `sources`, `citations`, `full_prompt` and `chat_history`. Requires embeddings and generation. |

Keyword search accepts 1–512 characters, a limit of 1–100 and a nonnegative offset. Advance the offset by the number of results already displayed. Semantic search and questions default to five passages. Semantic sources can have missing IDs for older imports. Handle these gracefully and offer reprocessing to restore precise links.

### Example of a citation opening an image

The following is an illustrative subset of an answer response.

```json
{
  "answer": "The lab is in room 482 [1].",
  "citations": [{
    "number": 1,
    "title": "Lab manual.pdf",
    "asset_id": 17,
    "file_id": "aB3dE5fG_Labmanual.pdf",
    "page_number": 4,
    "excerpt": "Lab location: room 482",
    "image_ids": ["example-image-id"],
    "placement_ids": ["p4-i2"]
  }]
}
```

For project 3, open `GET /api/v1/projects/3/documents/17/pages/4` and its `/preview`. Select `p4-i2` in the returned `images` and highlight its OCR words. Use the actual `image_id` from that placement to request the image preview. A keyword hit uses the same page route, with local text matching for the highlight.

## Handling errors

API errors can contain a string `detail`, a validation list in `detail` or a machine-readable `signal`. Background failures appear in `job.error` even when the status request succeeds. Keep the student's input and offer a concrete recovery action.

| Condition | UI response |
| --- | --- |
| 400 upload error | Identify the file and explain the size limit, unsupported type, password protection, empty file or corruption. |
| 400 semantic search or answer | Explain that no result or answer was available. Offer keyword search and check indexing. |
| 401 | Reconnect through the desktop host and obtain a new launch token. |
| 404 | Refresh stale document or job IDs. For missing previews, keep the available text visible. |
| 409 | Explain the active import or required desktop profile. Wait for cancellation to finish before retrying deletion. |
| 422 | Highlight invalid fields. For punctuation-only searches, ask for a word. |
| 503 | Identify the unavailable OCR or AI provider. Link to Settings and keep local reading available. |
| Timeout or connection failure | Preserve the query. Refresh documents before repeating an upload to avoid duplicate files. |

## Design checks

1. Drop a mixed PDF into an empty library without keys. Search for a word found only in a screenshot and open its page.
2. Open a repeated image on two pages. Each result should select the correct occurrence. Check highlights at different zoom levels and on rotated pages.
3. Import Arabic notes and an English PDF together. Check reading direction, keyboard access and per-file errors.
4. Close the app mid-import and reopen it. Confirm progress resumes. Cancel a job and verify Retry and Delete behavior.
5. Configure providers, index a local document and ask about a screenshot. Open a citation and return to the question. Test missing citations and unavailable providers.
6. Switch projects during a slow search. Discard late results from the previous project. Keep document titles, counts and sources scoped to the active project.

The API contracts come from [main.py](../src/main.py), [library.py](../src/routes/library.py), [data.py](../src/routes/data.py), [nlp.py](../src/routes/nlp.py) and [ProcessingJob.py](../src/models/schemas/ProcessingJob.py). The current client uses [StudyApi.cs](../desktop/App/StudyApi.cs) and [Questions.cs](../desktop/App/Questions.cs).
