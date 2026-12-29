# Miftah for Windows

Open [AIStudyAssistant.sln](AIStudyAssistant.sln) or run `.\desktop\build.ps1 -Run` from the repository root with the Agent Conda environment active. Run `.\desktop\build.ps1 -Test` to exercise the real WPF window with synthetic documents. The development app locates Python through `AISTUDY_PYTHON` or the default Miniconda Agent installation. The build script sets this variable to the current Python interpreter if unset.

## Use the application

- **Library** creates, renames and switches projects. Import PDF or TXT files by dropping them onto the window or choosing them from disk. Select **Open reader** or a document title to read it. Use **Index pending** to queue all documents waiting for embeddings. Right-click a row for **Reprocess**. Select the Miftah logo to return to the library. You can cancel active imports, retry failed jobs or delete a document after it stops.
- **Reader** shows nearby page thumbnails, a zoomable page preview and a text inspector. Select a picture on the page or in the image picker to inspect its OCR text and confidence. Use **Show native text only** to compare the original text layer with the merged page.
- **Search** matches all entered words on the same page. Open a result to see the matching page. **Ask** opens beside the document and sends each question independently. Select a citation to open its page, then select **Ask** again to return to the **Text**, **Images** and **Sources** tabs. Messages are kept in memory for the selected project.
- **Settings** saves English, Arabic or bilingual OCR and Windows-protected provider keys. Saving restarts the local child process. Select **Index** on local documents after configuring embeddings. Remote AI features can incur provider charges.

| Shortcut | Action |
| --- | --- |
| Ctrl+N / Ctrl+O | Create a project / choose files |
| Ctrl+K | Search the current project |
| Page Up / Page Down | Previous / next page |
| Ctrl++ / Ctrl+− | Zoom in / out |
| Esc | Leave the reader or dismiss the project dialog |

Settings offers OpenAI, OpenRouter, Cohere and Gemini for answers. Enter the model ID for your selected provider. **Test chat** sends a short test prompt to the selected OpenRouter chat model. Changing the chat model preserves document indexes. If you change the embedding model, use its matching dimension and rebuild the affected indexes. Windows protects provider keys for the signed-in account.

To use OpenRouter for embeddings, choose **OpenRouter** under Embedding provider and enter its API key. The default is `openai/text-embedding-3-small` with 1536 dimensions. **Test embedding** sends a short sample and fills in the returned dimension count. Save and restart. If the library shows **Rebuild index**, confirm the rebuild for that project to send its stored text to the configured provider. Offline search remains available during a model change.

**Appearance** follows Windows by default. Light and Dark take effect immediately. The PDF and its embedded images retain their original colors.

## Start from .NET Framework 4.8

[BackendClient.cs](BackendClient.cs) owns the child process. The WPF host supplies the Agent Python interpreter and [src/desktop.py](../src/desktop.py) during development. It disposes the client on a background thread during shutdown so a pending OCR page can finish.

```csharp
var backend = await BackendClient.StartAsync(pythonPath, desktopScriptPath);
string projects = await backend.Http.GetStringAsync("projects");
```

The child opens an available port on `127.0.0.1`. It writes one JSON line containing `port` and a per-launch `token` to the private stdout pipe. Treat the line as a credential and keep it out of logs. The client sends the token as a Bearer header, bypasses proxies and checks `GET /api/v1/ready` before returning. Closing the parent pipe requests shutdown. Each library allows one backend process.

Use `BackendClient.SaveKey("COHERE_API_KEY", value)` for embeddings or `OPENAI_API_KEY` for the default generation provider. Pass an empty string to remove a key. The host encrypts each saved key with Windows DPAPI for the current user and supplies it to the child process at the next start. Gemini is supported through `GEMINI_API_KEY` and matching provider and model settings. The desktop child reads settings from the process environment and ignores the server's `.env`. Selecting a remote provider sends the relevant text to that provider.

## Library API

The client's base address already includes `/api/v1/`. Supply relative paths without a leading slash. Keep the project ID, numeric asset ID and stored file ID separate.

| Method and path | Purpose |
| --- | --- |
| `GET ready` | Check OCR, language, offline search and provider availability. |
| `POST projects` or `PATCH projects/{project_id}` | Create or rename with `{"name":"Physics"}`. |
| `GET projects` | List projects and document counts. |
| `GET projects/{project_id}/documents` | Get IDs, original titles, page and image counts and current jobs. |
| `POST data/upload/{project_id}?auto_process=true` | Upload a multipart `file` and start background processing. |
| `GET data/jobs/{project_id}/{job_id}` | Read progress. Append `/cancel` or `/retry` and use POST for those actions. |
| `GET projects/{project_id}/documents/{asset_id}/original` | Download the original PDF or text file. |
| `GET projects/{project_id}/documents/{asset_id}/pages/{page_number}` | Read a one-based page with text, image placements and OCR evidence. Append `/preview` for a PNG of a PDF page. |
| `GET data/images/{project_id}/{file_id}/{image_id}` | Load the image preview. Add `?preview=false` for original bytes. |
| `POST projects/{project_id}/search` | Search local SQLite FTS5 with `{"text":"solar lab","limit":25,"offset":0}`. Each result includes the page number, title and excerpt. All words must occur on that page. |
| `DELETE projects/{project_id}/documents/{asset_id}` | Delete one document, its chunks, vectors and files. HTTP 409 means processing must finish or stop first. Windows file locks can postpone file cleanup until restart. |

The default folder is `%LOCALAPPDATA%\AIStudyAssistant`. It contains `library.sqlite3`, `documents`, `indexes`, `settings` and `logs`. Stop the backend before copying a library. Copy the entire folder so relative document and image links stay intact. DPAPI keys are user-specific.

## Import a PostgreSQL library

Stop the source API after its jobs have finished or been cancelled. Leave PostgreSQL running and configure the source connection in `src/.env`. From the repository root with the Agent environment active, choose a new destination folder.

```powershell
Set-Location src
$destination = Join-Path $env:LOCALAPPDATA "AIStudyAssistant-Imported"
python migrate_library.py --source-files ".\assets\files" --destination $destination
```

The importer reads PostgreSQL in a read-only transaction. It copies the originals and referenced images, preserves IDs and names, verifies hashes, row counts, sample page text, foreign keys and the search index, then renames the staged library into place. It refuses an existing destination. Missing or inconsistent source files stop the transfer. For older imports without a manifest it reconstructs text from the saved chunks. Reprocess those original PDFs to regenerate precise page layouts and image evidence.

After checking the reported counts, set `$env:AISTUDY_DATA_DIR = $destination` in the shell used to launch the client. Verify sample documents there before switching permanently. The original library remains available.

The default migration builds offline keyword search. To also regenerate semantic vectors from stored chunks, append `--rebuild-index` during migration with the source embedding provider configured. Alternatively, configure the desktop provider later and send `POST nlp/index/push/{project_id}` with `{}`. A remote embedding provider receives the chunk text and may charge for usage.
