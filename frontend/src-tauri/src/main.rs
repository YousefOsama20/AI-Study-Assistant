#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod backend;
mod settings;

use backend::Host;
use std::{os::windows::process::CommandExt, path::PathBuf, sync::atomic::{AtomicBool, Ordering}};
use tauri::{menu::{MenuBuilder, SubmenuBuilder}, AppHandle, Emitter, Manager, State, WindowEvent};
use tauri_plugin_notification::NotificationExt;
use zeroize::Zeroizing;

#[derive(Default)]
struct Dropped(std::sync::Mutex<Vec<PathBuf>>);

#[tauri::command]
async fn import_files(app: AppHandle, host: State<'_, Host>, project: u32, dropped: bool) -> Result<serde_json::Value, String> {
    let paths = if dropped {
        std::mem::take(&mut *app.state::<Dropped>().0.lock().map_err(|_| "Drop unavailable")?)
    } else {
        rfd::AsyncFileDialog::new().add_filter("Study documents", &["pdf", "txt"]).pick_files().await
            .unwrap_or_default().into_iter().map(|file| file.path().to_owned()).collect()
    };
    if paths.is_empty() { return Ok(serde_json::json!({"project":null,"errors":[]})); }
    backend::upload(&host, project, paths).await
}

#[tauri::command]
fn open_library() -> Result<(), String> {
    std::process::Command::new("explorer.exe").arg(settings::root()?).creation_flags(0x08000000)
        .spawn().map_err(|_| "Cannot open library folder")?;
    Ok(())
}

#[tauri::command]
fn notify_import(app: AppHandle) {
    let _ = app.notification().builder().title("Miftah").body("Document processing finished.").show();
}

#[tauri::command]
async fn test_router(model: String, embedding: bool, key: String) -> Result<usize, String> {
    let key = if key.trim().is_empty() { settings::key("OPENROUTER")? } else { Zeroizing::new(key) };
    if key.is_empty() || model.trim().is_empty() { return Err("Enter an OpenRouter key and model".into()); }
    let mut body = if embedding {
        serde_json::json!({"model":model,"input":"Miftah connection test","encoding_format":"float"})
    } else {
        serde_json::json!({"model":model,"messages":[{"role":"user","content":"Reply OK"}],"max_tokens":8})
    };
    if embedding && model.starts_with("perplexity/") { body["input_type"] = "query".into(); }
    let endpoint = if embedding { "embeddings" } else { "chat/completions" };
    let result = reqwest::Client::builder().timeout(std::time::Duration::from_secs(25))
        .redirect(reqwest::redirect::Policy::none()).build().map_err(|_| "Connection unavailable")?
        .post(format!("https://openrouter.ai/api/v1/{endpoint}")).bearer_auth(key.trim()).json(&body)
        .send().await.map_err(|_| "Check the network connection")?;
    match result.status().as_u16() {
        200 => (),
        401 | 403 => return Err("Invalid key or access denied".into()),
        402 => return Err("Insufficient credits".into()),
        429 => return Err("Rate limit reached".into()),
        400 | 404 | 503 => return Err("Check the model ID and availability".into()),
        _ => return Err("OpenRouter request failed".into()),
    }
    let data = result.json::<serde_json::Value>().await.map_err(|_| "Invalid response")?;
    if embedding {
        return data["data"][0]["embedding"].as_array().filter(|v| !v.is_empty() && v.iter().all(|n| n.is_number()))
            .map(Vec::len).ok_or_else(|| "No embedding returned".into());
    }
    if data["choices"][0]["message"]["content"].is_string() { Ok(0) } else { Err("No chat response".into()) }
}

fn main() {
    let closing = AtomicBool::new(false);
    tauri::Builder::default()
        .plugin(tauri_plugin_notification::init())
        .manage(Host::default()).manage(Dropped::default())
        .setup(|app| {
            let files = SubmenuBuilder::new(app, "File").text("new", "New project").text("import", "Add files")
                .separator().text("settings", "Settings").build()?;
            let study = SubmenuBuilder::new(app, "Study").text("library", "Library").text("search", "Search")
                .text("ask", "Ask").text("about", "About Miftah").build()?;
            app.set_menu(MenuBuilder::new(app).items(&[&files, &study]).build()?)?;
            Ok(())
        })
        .on_menu_event(|app, event| { let _ = app.emit("menu", event.id().as_ref()); })
        .on_window_event(move |window, event| match event {
            WindowEvent::DragDrop(tauri::DragDropEvent::Drop { paths, .. }) => {
                if let Ok(mut files) = window.state::<Dropped>().0.lock() {
                    *files = paths.clone();
                    let _ = window.emit("dropped", ());
                }
            }
            WindowEvent::CloseRequested { api, .. } => {
                api.prevent_close();
                if closing.swap(true, Ordering::SeqCst) { return; }
                let app = window.app_handle().clone();
                tauri::async_runtime::spawn(async move {
                    backend::shutdown(&app.state::<Host>()).await;
                    app.exit(0);
                });
            }
            _ => ()
        })
        .invoke_handler(tauri::generate_handler![backend::start, backend::save_settings, backend::study,
            backend::preview, settings::theme, import_files, open_library, notify_import, test_router])
        .run(tauri::generate_context!())
        .expect("Miftah could not start");
}
