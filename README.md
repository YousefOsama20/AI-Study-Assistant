# Miftah

Miftah is a Windows desktop app for studying PDFs and UTF-8 text files. Drop documents into a project, search their text offline and follow results to highlighted words inside images. The React and Tauri desktop client launches a local Python backend with SQLite, Tesseract and Qdrant. AI answers are optional.

![Miftah reader showing recognized words and the original image](docs/screenshots/tauri-light.png)

The [UI/UX and API guide](docs/UI-UX-Guide.md) maps the study workflow, screen states and source navigation to the application endpoints.

## Study tools

Choose Light or Dark in the toolbar, or follow System in [Settings](docs/screenshots/tauri-settings.png). Open [Ask](docs/screenshots/tauri-chat.png) beside a document and select a citation to see its page. Select Ask again to return to the reader tabs. [Dark reader](docs/screenshots/tauri-reader.png) and [light reader](docs/screenshots/tauri-light.png) show the same PDF with its original colors. The reader retries compact red equations with a single-line OCR pass. Use **Equation correction** to add a searchable transcription for the current image or page. Clear and save to remove it. Corrections supplement local keyword search. AI retrieval uses the indexed document text.

Use **Delete file** or **Delete project** on the library screen or in the context menu. Confirm the selection or cancel. Stop active imports before deletion. Miftah removes library copies and associated study data. If cleanup is pending, close the affected files and select **Settings > Retry cleanup**. The next launch also retries pending cleanup.

## Tauri desktop

The [migration guide](docs/Desktop-Migration.md) describes the Rust host, Windows installer and development workflow. The Tauri client uses the existing library and Windows-protected settings. Close the other client before opening the same library.

From the repository root, activate the Agent environment and run the following commands with Node.js, Rust, the Windows SDK and MSVC available.

\`\`\`powershell
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run tauri dev
\`\`\`

For a standalone Windows installer, run \`python packaging/tauri.py\`. The resulting \`dist\Miftah-Tauri-Setup.exe\` includes Python, the backend and the OCR runtime. Windows uses WebView2 to display the interface.

## WPF packages

The release build creates `dist\Miftah-Portable.zip`, `dist\Miftah-Setup.exe` and SHA-256 checksums. Extract the complete ZIP or run the per-user installer. Both include the Python backend, Tesseract and English and Arabic language data. Windows x64 with .NET Framework 4.8 or later is required.

To build and test both packages, activate the Agent environment and run `.\build.ps1` from the repository root. See the [Windows release guide](docs/Windows-release.md) for runtime prerequisites, the second-PC check and the remaining public distribution review.

## Windows development setup

Start PowerShell in the repository root. The backend was tested in the `Agent` Conda environment with Python 3.10.22 x64.

```powershell
conda activate Agent
python -m pip install -r src/requirements-dev.txt
```

Place Tesseract and its Windows DLLs in `src/runtime/tesseract/` with `eng.traineddata`, `ara.traineddata` and `osd.traineddata` in its `tessdata/` subfolder. The local runtime is excluded from Git. An installed copy also works via `TESSERACT_CMD` or the system path. OCR defaults to `en+ar`.

## Run the WPF client

From the repository root in the Agent environment, build and launch the WPF application.

```powershell
.\desktop\build.ps1 -Run
```

The x64 development executable is `desktop\App\bin\Release\Miftah.exe`. Keep it in the checkout with the Python backend. The build uses Windows MSBuild and restores Microsoft's pinned .NET Framework 4.8 reference assemblies from NuGet if the targeting pack is missing. The [desktop guide](desktop/README.md) covers shortcuts, settings and migration.

Create a project or drop files directly into the [library](docs/screenshots/tauri-library.png). The first drop into an empty library creates **My studies**. Import, reading and keyword search work without Docker, PostgreSQL or API keys. The defaults are Cohere for embeddings and OpenAI for answers. In **Settings**, choose OpenRouter as the chat provider, enter a model ID and key, select **Test chat**, then **Save and restart backend**. Switching chat models keeps existing embeddings. For OpenRouter embeddings, choose OpenRouter separately under Embedding provider and select **Test embedding** to verify the model and fill in its dimensions. After saving, use **Rebuild index** in each affected project. After adding keys in Settings, select **Index** on previously imported local documents.

Run the desktop integration tests from the repository root.

```powershell
.\desktop\build.ps1 -Test
Set-Location src
python -m pytest -q tests
```

The WPF test uses a temporary library, real Tesseract and deterministic AI responses. It also restarts the backend with no AI keys and verifies Arabic keyword search. The Python tests cover import recovery and the .NET Framework host.

The desktop launcher creates `%LOCALAPPDATA%\AIStudyAssistant\` on first use. It stores the SQLite library, original files, extracted images, indexes, settings and logs there. Set `AISTUDY_DATA_DIR` to use a different root. The desktop child ignores `src/.env`. Import, OCR, reading pages and keyword search remain available when a job shows `awaiting_index`.

## PostgreSQL development server

For a new server checkout, copy `src/.env.example` to `src/.env` and `docker/.env.example` to `docker/.env`. Set the same PostgreSQL password in both. Use `VECTOR_DB_BACKEND=QDRANT`. Existing server libraries need the Alembic upgrade below for project names.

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

For the development server, open [the interactive API](http://127.0.0.1:5000/docs). Use the same project ID for each request.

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

Run one backend process per library. The library database holds job state on the asset. SQLite page checkpoints and image files stay in the project directory. Local OCR uses no API key. When a remote embedding provider is configured, automatic indexing sends extracted text to that provider.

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
