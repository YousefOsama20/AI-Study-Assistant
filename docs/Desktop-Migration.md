# Miftah desktop migration

The original Windows app uses WPF and a C# host. The host starts the Python desktop profile, reads a port and per-launch token from stdout, calls FastAPI on loopback and closes stdin to request shutdown. SQLite stores the library, page text and search index. Qdrant stores embeddings. The Python worker handles PDF rendering, English and Arabic OCR, import checkpoints, image evidence, equation corrections and citations. The PostgreSQL server profile is separate.

## Migration sequence

1. Keep the WPF source and tests available for comparison. Build the React client in `frontend` and the Tauri host in `frontend/src-tauri`.
2. Use a Rust-owned child process and typed Tauri commands for the existing REST operations. The webview gets application data, never the loopback token or stored keys. Keep native pickers and file access in Rust. Use the existing library lock, settings files and Windows DPAPI.
3. Port the library, job polling, project management, reader, search, Ask and Settings. Use the Ember & Teal palette, keyboard shortcuts and bidirectional text. Preserve PDF pixels and transform evidence coordinates with page rotation.
4. Verify with isolated libraries, including a restart with saved settings and a provider switch. Test existing Python and WPF flows and the new frontend. Check for slow requests and stale results after navigation.
5. Bundle the frozen Python runtime, OCR language data and notices with the Windows installer. Check the installed executable against a temporary existing library before changing the release entry point.

## Storage and process ownership

Both clients use `AISTUDY_DATA_DIR` when supplied and otherwise use `%LOCALAPPDATA%\AIStudyAssistant`. The child owns the library lock. Run one client per library. Provider keys stay in `settings/*.dpapi`. The desktop profile ignores the server's .env file. Rebuilding a semantic index uses the existing stored chunks and requires an explicit user action when models change.

## Implementation map

| Location | Responsibility |
| --- | --- |
| \`frontend/src/main.tsx\` | Project selection, navigation, background job polling, offline search, citation chat and confirmation dialogs |
| \`frontend/src/Library.tsx\` | Import area, title filtering, project document table and job controls |
| \`frontend/src/Reader.tsx\` and \`geometry.ts\` | Page navigation, image placement, rotated OCR overlays, text layers and equation corrections |
| \`frontend/src/Settings.tsx\` | Themes, OCR language, independent chat and embedding configuration and OpenRouter tests |
| \`frontend/src-tauri/src/main.rs\` | Native menus, drag-and-drop, file selection, notifications and controlled shutdown |
| \`frontend/src-tauri/src/backend.rs\` | Child startup, authenticated requests, typed operations, binary previews and uploads |
| \`frontend/src-tauri/src/settings.rs\` | Compatible preference paths and Windows DPAPI |
| \`packaging/tauri.py\` | Python runtime staging, Tauri Windows packaging and checksum generation |

The React interface uses the supplied Stitch Ember & Teal design with locally bundled Lato, Newsreader and Source Code Pro fonts. The live UI captures show the [library](screenshots/tauri-library.png), [dark reader](screenshots/tauri-reader.png), [light reader](screenshots/tauri-light.png), [Ask panel](screenshots/tauri-chat.png) and [settings](screenshots/tauri-settings.png). The library, reader, Ask and Settings screens use the same native app window. Narrow layouts can collapse the project rail and reader details. Arabic content uses automatic text direction. Both themes display the original page pixels.

The webview has a restricted capability for receiving native events. Rust owns the file picker, limits uploads to PDF and TXT and handles the private loopback token. The backend processes documents in its existing worker and maintains its own rotating logs. Preview data travels as binary IPC and the reader releases object URLs as pages change.

## Build and verify

Use Windows x64 with WebView2, Node.js 24, Rust with the MSVC target, C++ build tools and the Windows SDK. Activate the Agent Python environment with the repository dependencies and OCR runtime. Set \`AISTUDY_PYTHON\` to the interpreter path if it differs from the default Agent installation.

\`\`\`powershell
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend test
npm.cmd --prefix frontend run build
npm.cmd --prefix frontend run tauri dev
\`\`\`

Use \`python packaging/tauri.py\` to freeze the current backend and build the NSIS installer. For an existing frozen backend, supply \`--frozen\` with the path to its AIStudyBackend directory. The packaging script uses the existing dependency inventory and Tesseract checksum files. The original WPF workflow remains available through \`desktop/build.ps1\`.

The desktop test used a temporary library with a PDF, Arabic TXT and the existing local provider fixture. Offline search opened the image on page 2. The reader displayed the red equation as \`2x+3=17\`, saved an equation correction and followed a citation to the same image. Provider settings survived a restart. The tests used a local provider response for chat and embeddings.

## Release checks

The Windows x64 build produced an unsigned NSIS installer and SHA-256 manifest. The build used the checked-in frontend and Rust lockfiles, the frozen Python backend and the existing Tesseract language packs. The development client and production installer use the same FastAPI routes.

The test machine ran the frontend type check, production build, rotation tests and the Python suite. The Python suite passed 29 cases. Seven optional PostgreSQL cases were skipped because the database server was unavailable. The Windows test used a local provider fixture and a temporary library. The installed app launched with a Windows-only executable search path. The test verified page and citation navigation, settings restart, cancellation, file and project deletion, preservation of imported source files, and library retention after uninstall. The WPF project is retained in `desktop` for comparison.

Live cloud provider requests, native file picker interaction, drag-and-drop, and a second Windows machine still need manual verification.
