# AI Study Assistant

The FastAPI backend extracts selectable PDF text and runs Tesseract on scans and pages with images. It also accepts UTF-8 text files. PostgreSQL stores project assets and chunks. Qdrant provides local vector search.

## Windows development setup

Start PowerShell in the repository root. The backend was tested in the `Agent` Conda environment with Python 3.10.22 x64.

```powershell
conda activate Agent
python -m pip install -r src/requirements-dev.txt
```

For a new checkout, copy `src/.env.example` to `src/.env` and `docker/.env.example` to `docker/.env`. Set the same PostgreSQL password in both. Use `VECTOR_DB_BACKEND=QDRANT`. The embedding and generation providers require their respective keys. PDF processing runs locally.

Place Tesseract and its Windows DLLs in `src/runtime/tesseract/` with `eng.traineddata`, `ara.traineddata` and `osd.traineddata` in its `tessdata/` subfolder. The local runtime is excluded from Git. An installed copy also works via `TESSERACT_CMD` or the system path. OCR defaults to `en+ar`.

## Run the backend

```powershell
docker compose -f docker/docker-compose.yml up -d pgvector
```

For a fresh PostgreSQL volume, wait until the server is ready and create the database once.

```powershell
docker exec pgvector createdb -U postgres ai_study_assistant
```

Run migrations, tests and the server from `src`.

```powershell
Set-Location src
python -m alembic -c models/db_schemes/minirag/alembic.ini.example upgrade head
python -m pytest -q tests
python main.py
```

## Import a document in the background

Open [the interactive API](http://127.0.0.1:5000/docs) and use the same project ID for each request.

1. Send a PDF or TXT as the multipart field `file` to `POST /api/v1/data/upload/{project_id}?auto_process=true`. HTTP 202 returns the saved `file_id`, `asset_id` and `job_id`. One local worker processes the pages, extracts images, runs OCR and indexes the chunks.
2. Poll `GET /api/v1/data/jobs/{project_id}/{job_id}` for `status`, `completed_pages`, `total_pages`, `embedded_chunks`, `result` and `error`. Use `GET /api/v1/data/jobs/{project_id}` to recover the current job IDs after reopening the app.
3. Once indexed, send `{"text":"Which room is the lab in?"}` to `POST /api/v1/nlp/index/answer/{project_id}`. The response includes numbered `sources` and the subset referenced by valid citation numbers in `citations`. Each includes the document title, page, excerpt and any matching image references.

| Job status | Meaning |
| --- | --- |
| `queued`, `processing`, `indexing` | Waiting, parsing pages or generating embeddings. Interrupted jobs resume on startup. |
| `indexed` | Ready for semantic search. |
| `review_needed` | Check the flagged pages. Available text has been indexed. |
| `completed` | Processing finished without indexable text. |
| `awaiting_index` | The embedding provider is missing or failed. A first import remains readable locally. A replacement keeps the previous revision available. Retry after fixing the provider. |
| `failed`, `cancelled` | Inspect the error or retry the job. |

Use `POST /api/v1/data/jobs/{project_id}/{job_id}/cancel` or `POST /api/v1/data/jobs/{project_id}/{job_id}/retry`. Cancellation prevents publication and lets the current page or provider call finish. Retries reuse completed PDF pages when the input and OCR settings still match. Embedding starts over. Each file has one current job. To reprocess a file from scratch, send `{"file_id":"<file_id>"}` to `POST /api/v1/data/jobs/{project_id}` after the job finishes.

Run one backend process per library. PostgreSQL holds job state on the asset. SQLite page checkpoints and image files stay in the project directory. Local OCR uses no API key. When a remote embedding provider is configured, automatic indexing sends extracted text to that provider.

## Manual processing

1. Upload a PDF or TXT through `POST /api/v1/data/upload/{project_id}`. Save the returned `file_id` and `asset_id`.
2. Send `{"file_id":"<returned file_id>"}` to `POST /api/v1/data/process/{project_id}`. An empty object processes all files in the project. The response includes chunk, OCR page and review counts.
3. Index with `POST /api/v1/nlp/index/push/{project_id}`, then use `POST /api/v1/nlp/index/answer/{project_id}` with a body such as `{"text":"Which room is the lab in?"}`.

Reprocessing replaces chunks for each selected file. A project-wide reset requires `do_reset: true` with no `file_id`. Manual processing returns HTTP 409 if a selected file has an active background job.

## Inspect PDF images

Processing saves embedded and inline images under the project's `images/` directory. The response reports `image_count` for all visible placements and `unique_images` for distinct images per document. A repeated image shares one stored file. Each placement has its own page, coordinates and OCR result.

- `GET /api/v1/data/images/{project_id}/{file_id}` returns a page list with placements, raw OCR text, confidence, review flags and word polygons in unrotated PDF points. The `source` field identifies embedded images, inline images and rendered fallback crops.
- `GET /api/v1/data/images/{project_id}/{file_id}/{image_id}` opens the preview. Add `?preview=false` to retrieve the stored source file.
- `POST /api/v1/nlp/index/search/{project_id}` returns `file_id`, `page_number`, `image_ids` and `placement_ids` for newly processed and indexed chunks. Use the placement IDs to locate matching words on the page.

Earlier PDFs gain image references when processed and indexed again.

## Test background imports

From `src` in the Agent environment, use a local PostgreSQL account with database creation privileges. The opt-in tests create and drop isolated test databases and use temporary Qdrant storage. They use deterministic OCR and model responses. The PDF tests also exercise real Tesseract when installed.

```powershell
$env:RUN_IMPORT_DB_TESTS = "1"
python -m pytest -q tests
Remove-Item Env:RUN_IMPORT_DB_TESTS
```

Optional dependencies are in `src/requirements-paddle.txt` and `src/requirements-formats.txt`. See the [implementation plan](docs/PDF-OCR-Windows-Plan.md) for image storage and desktop work.
