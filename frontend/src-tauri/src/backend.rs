use crate::settings;
use reqwest::{Client, Method, RequestBuilder};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::{path::PathBuf, process::{Command, Stdio}, os::windows::process::CommandExt, time::Duration};
use tauri::{AppHandle, Manager, State};
use tokio::{io::{AsyncBufReadExt, AsyncReadExt, BufReader}, process::Child, sync::RwLock, time::timeout};
use zeroize::Zeroizing;

#[derive(Default)]
pub struct Host(pub RwLock<Option<Backend>>);

pub struct Backend {
    child: Child,
    client: Client,
    address: String,
    token: Zeroizing<String>,
}

#[derive(Deserialize)]
struct Handshake { port: u16, token: String }

#[derive(Serialize)]
pub struct Startup { ready: Value, settings: settings::Settings }

impl Backend {
    async fn start(app: &AppHandle) -> Result<Self, String> {
        let binary = app.path().resource_dir().map_err(|_| "Resource directory unavailable")?
            .join("backend/AIStudyBackend.exe");
        let mut command = if cfg!(debug_assertions) && !binary.exists() {
            let python = std::env::var_os("AISTUDY_PYTHON").map(PathBuf::from)
                .unwrap_or_else(|| std::env::var_os("USERPROFILE").map(PathBuf::from).unwrap_or_default()
                    .join("miniconda3/envs/Agent/python.exe"));
            let mut command = Command::new(python);
            command.arg(PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../src/desktop.py"));
            command
        } else { Command::new(binary) };
        settings::configure(&mut command)?;
        command.creation_flags(0x08000000).stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::null());
        let mut command = tokio::process::Command::from(command);
        let mut child = command.kill_on_drop(true).spawn().map_err(|_| "Could not launch the local backend")?;
        let mut reader = BufReader::new(child.stdout.take().unwrap());
        let mut line = Zeroizing::new(String::new());
        timeout(Duration::from_secs(90), reader.read_line(&mut line)).await
            .map_err(|_| "Backend startup timed out")?.map_err(|_| "Backend startup failed")?;
        let handshake: Handshake = serde_json::from_str(&line)
            .map_err(|_| "Could not open the library. Close other instances and check logs/backend.log")?;
        let client = Client::builder().no_proxy().redirect(reqwest::redirect::Policy::none())
            .connect_timeout(Duration::from_secs(5)).timeout(Duration::from_secs(180))
            .build().map_err(|_| "Cannot initialize local connection")?;
        Ok(Self { child, client, address: format!("http://127.0.0.1:{}/api/v1/", handshake.port),
            token: Zeroizing::new(handshake.token) })
    }

    fn request(&self, method: Method, path: &str) -> RequestBuilder {
        self.client.request(method, format!("{}{path}", self.address)).bearer_auth(self.token.as_str())
    }

    async fn stop(mut self) {
        self.child.stdin.take();
        if timeout(Duration::from_secs(75), self.child.wait()).await.is_err() {
            let _ = self.child.kill().await;
        }
    }
}

pub async fn shutdown(host: &Host) {
    if let Some(backend) = host.0.write().await.take() { backend.stop().await; }
}

async fn connect(app: &AppHandle, host: &Host) -> Result<Startup, String> {
    let mut guard = host.0.write().await;
    if let Some(old) = guard.take() { old.stop().await; }
    let backend = Backend::start(app).await?;
    let ready = json_response(backend.request(Method::GET, "ready")).await?;
    let settings = settings::load()?;
    *guard = Some(backend);
    Ok(Startup { ready, settings })
}

#[tauri::command]
pub async fn start(app: AppHandle, host: State<'_, Host>) -> Result<Startup, String> {
    connect(&app, &host).await
}

#[tauri::command]
pub async fn save_settings(app: AppHandle, host: State<'_, Host>, preferences: settings::Preferences,
    edits: Vec<settings::KeyChange>) -> Result<Startup, String> {
    settings::save(preferences, edits)?;
    connect(&app, &host).await.map_err(|error| format!("Settings saved but restart failed. {error}"))
}

async fn response(request: RequestBuilder) -> Result<reqwest::Response, String> {
    let reply = request.send().await.map_err(|_| "Local backend unavailable. Retry the connection.")?;
    if reply.status().is_success() { return Ok(reply); }
    let data = reply.json::<Value>().await.unwrap_or_default();
    Err(data["detail"].as_str().or_else(|| data["signal"].as_str()).unwrap_or("Request failed").replace('_', " "))
}

async fn json_response(request: RequestBuilder) -> Result<Value, String> {
    let reply = response(request).await?;
    if reply.status().as_u16() == 204 { return Ok(Value::Null); }
    if reply.status().as_u16() == 202 && reply.content_length() == Some(0) { return Ok(json!({"pending": true})); }
    reply.json().await.map_err(|_| "Invalid backend response".into())
}

#[derive(Deserialize)]
#[serde(tag = "action", rename_all = "camelCase")]
pub enum Operation {
    Ready, Projects, Create { name: String }, Rename { project: u32, name: String },
    Documents { project: u32 }, DeleteProject { project: u32 }, DeleteFile { project: u32, asset: u32 },
    Cleanup, Search { project: u32, text: String, offset: u32 }, Ask { project: u32, text: String },
    Rebuild { project: u32 }, Process { project: u32, file: String },
    Job { project: u32, id: String, cancel: bool },
    Page { project: u32, asset: u32, page: u32 },
    Equation { project: u32, asset: u32, page: u32, placement: String, corrected: String },
}

#[tauri::command]
pub async fn study(host: State<'_, Host>, operation: Operation) -> Result<Value, String> {
    use Operation::*;
    let guard = host.0.read().await;
    let backend = guard.as_ref().ok_or("Open the library first")?;
    let get = |path: &str| backend.request(Method::GET, path);
    let post = |path: &str| backend.request(Method::POST, path);
    let delete = |path: &str| backend.request(Method::DELETE, path);
    let request = match operation {
        Ready => get("ready"),
        Projects => get("projects"),
        Create { name } => post("projects").json(&json!({"name":name})),
        Rename { project, name } => backend.request(Method::PATCH, &format!("projects/{project}")).json(&json!({"name":name})),
        Documents { project } => get(&format!("projects/{project}/documents")),
        DeleteProject { project } => delete(&format!("projects/{project}")),
        DeleteFile { project, asset } => delete(&format!("projects/{project}/documents/{asset}")),
        Cleanup => post("projects/cleanup/retry"),
        Search { project, text, offset } => post(&format!("projects/{project}/search")).json(&json!({"text":text,"limit":25,"offset":offset})),
        Ask { project, text } => post(&format!("nlp/index/answer/{project}")).json(&json!({"text":text,"limit":5})),
        Rebuild { project } => post(&format!("nlp/index/push/{project}")).json(&json!({"do_reset":1})),
        Process { project, file } => post(&format!("data/jobs/{project}")).json(&json!({"file_id":file})),
        Job { project, id, cancel } => {
            if id.len() != 36 || !id.bytes().all(|c| c.is_ascii_hexdigit() || c == b'-') { return Err("Invalid job".into()); }
            let action = if cancel { "cancel" } else { "retry" };
            post(&format!("data/jobs/{project}/{id}/{action}"))
        }
        Page { project, asset, page } => get(&format!("projects/{project}/documents/{asset}/pages/{page}")),
        Equation { project, asset, page, placement, corrected } => post(&format!("projects/{project}/documents/{asset}/pages/{page}/equation"))
            .json(&json!({"placement_id":placement,"corrected":corrected})),
    };
    let mut data = json_response(request).await?;
    if let Some(object) = data.as_object_mut() {
        object.remove("full_prompt");
        object.remove("chat_history");
    }
    Ok(data)
}

#[tauri::command]
pub async fn preview(host: State<'_, Host>, project: u32, asset: u32, page: u32, thumbnail: bool,
    image: Option<String>) -> Result<tauri::ipc::Response, String> {
    let guard = host.0.read().await;
    let backend = guard.as_ref().ok_or("Library unavailable")?;
    let base = format!("projects/{project}/documents/{asset}/pages/{page}");
    let path = if let Some(id) = image {
        let info = json_response(backend.request(Method::GET, &base)).await?;
        if !info["images"].as_array().is_some_and(|items| items.iter().any(|item| item["image_id"] == id)) {
            return Err("Image unavailable".into());
        }
        let docs = json_response(backend.request(Method::GET, &format!("projects/{project}/documents"))).await?;
        let file = docs["documents"].as_array().and_then(|items| items.iter().find(|item| item["asset_id"] == asset))
            .and_then(|item| item["file_id"].as_str()).ok_or("File unavailable")?;
        format!("data/images/{project}/{}/{}", urlencoding::encode(file), urlencoding::encode(&id))
    } else { format!("{base}/preview?thumbnail={thumbnail}") };
    let reply = response(backend.request(Method::GET, &path)).await?;
    let bytes = reply.bytes().await.map_err(|_| "Cannot load preview")?;
    Ok(tauri::ipc::Response::new(bytes.to_vec()))
}

pub async fn upload(host: &Host, project: u32, paths: Vec<PathBuf>) -> Result<Value, String> {
    let guard = host.0.read().await;
    let backend = guard.as_ref().ok_or("Library unavailable")?;
    let mut errors = Vec::new();
    let created = if project == 0 {
        json_response(backend.request(Method::POST, "projects").json(&json!({"name":"My studies"}))).await?
    } else { Value::Null };
    let project = created["project_id"].as_u64().unwrap_or(project as u64);
    let limit = json_response(backend.request(Method::GET, "ready")).await?["file_limit_mb"].as_u64().unwrap_or(10);
    for path in paths {
        let name = path.file_name().unwrap_or_default().to_string_lossy().into_owned();
        let result = async {
            let mime = match path.extension().and_then(|s| s.to_str()).map(str::to_ascii_lowercase).as_deref() {
                Some("pdf") => "application/pdf", Some("txt") => "text/plain", _ => return Err("Choose PDF or TXT".into())
            };
            let file = tokio::fs::File::open(&path).await.map_err(|_| "Cannot open file")?;
            if file.metadata().await.map_err(|_| "Cannot read file size")?.len() > limit * 1024 * 1024 {
                return Err(format!("Maximum size is {limit} MB"));
            }
            let mut data = Vec::new();
            tokio::io::AsyncReadExt::take(file, limit * 1024 * 1024 + 1).read_to_end(&mut data).await.map_err(|_| "Cannot read file")?;
            let part = reqwest::multipart::Part::bytes(data).file_name(name.clone()).mime_str(mime).map_err(|_| "Invalid type")?;
            let form = reqwest::multipart::Form::new().part("file", part);
            json_response(backend.request(Method::POST, &format!("data/upload/{project}?auto_process=true")).multipart(form)).await
        }.await;
        if let Err(error) = result { errors.push(format!("{name} — {error}")); }
    }
    Ok(json!({"project":created,"errors":errors}))
}
