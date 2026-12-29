use serde::{Deserialize, Serialize};
use std::{fs, path::{Path, PathBuf}, process::Command};
use windows_sys::Win32::{
    Foundation::LocalFree,
    Security::Cryptography::{CryptProtectData, CryptUnprotectData, CRYPT_INTEGER_BLOB, CRYPTPROTECT_UI_FORBIDDEN},
    Storage::FileSystem::{MoveFileExW, MOVEFILE_REPLACE_EXISTING, MOVEFILE_WRITE_THROUGH},
};
use zeroize::Zeroizing;

pub const PROVIDERS: [&str; 4] = ["OPENAI", "COHERE", "GEMINI", "OPENROUTER"];
const SETTINGS: [(&str, &str); 6] = [
    ("GENERATION_BACKEND", "OPENAI"), ("GENERATION_MODEL_ID", "gpt-4o-mini"),
    ("EMBEDDING_BACKEND", "COHERE"), ("EMBEDDING_MODEL_ID", "embed-multilingual-light-v3.0"),
    ("EMBEDDING_MODEL_SIZE", "384"), ("ocr-language", "en+ar"),
];

pub fn root() -> Result<PathBuf, String> {
    if let Some(path) = std::env::var_os("AISTUDY_DATA_DIR").filter(|p| !p.is_empty()) {
        return std::path::absolute(path).map_err(|_| "Invalid library location".into());
    }
    std::env::var_os("LOCALAPPDATA").map(|p| PathBuf::from(p).join("AIStudyAssistant"))
        .ok_or_else(|| "Local application data folder unavailable".into())
}

fn file(name: &str, extension: &str) -> Result<PathBuf, String> {
    Ok(root()?.join("settings").join(format!("{name}.{extension}")))
}

fn read(name: &str, fallback: &str) -> Result<String, String> {
    match fs::read_to_string(file(name, "txt")?) {
        Ok(s) => Ok(s.trim().to_owned()),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(fallback.into()),
        Err(_) => Err("Cannot read preferences".into()),
    }
}

fn write(path: &Path, bytes: &[u8]) -> Result<(), String> {
    use std::os::windows::ffi::OsStrExt;
    let temp = path.with_extension("tmp");
    fs::create_dir_all(path.parent().unwrap()).and_then(|_| fs::write(&temp, bytes))
        .map_err(|_| "Cannot save preferences".to_string())?;
    let wide = |p: &Path| p.as_os_str().encode_wide().chain(std::iter::once(0)).collect::<Vec<_>>();
    let result = unsafe { MoveFileExW(wide(&temp).as_ptr(), wide(path).as_ptr(), MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH) };
    if result == 0 { return Err("Cannot replace preference file".into()); }
    Ok(())
}

fn crypt(bytes: &[u8], protect: bool) -> Result<Zeroizing<Vec<u8>>, String> {
    let input = CRYPT_INTEGER_BLOB { cbData: bytes.len() as u32, pbData: bytes.as_ptr() as *mut u8 };
    let mut output = CRYPT_INTEGER_BLOB::default();
    // DPAPI allocates the result. Copy it before clearing and freeing the Windows buffer.
    unsafe {
        let ok = if protect {
            CryptProtectData(&input, std::ptr::null(), std::ptr::null(), std::ptr::null(), std::ptr::null(), CRYPTPROTECT_UI_FORBIDDEN, &mut output)
        } else {
            CryptUnprotectData(&input, std::ptr::null_mut(), std::ptr::null(), std::ptr::null(), std::ptr::null(), CRYPTPROTECT_UI_FORBIDDEN, &mut output)
        };
        if ok == 0 { return Err("Windows could not access the saved key".into()); }
        let data = std::slice::from_raw_parts_mut(output.pbData, output.cbData as usize);
        let copy = Zeroizing::new(data.to_vec());
        data.fill(0);
        LocalFree(output.pbData.cast());
        Ok(copy)
    }
}

fn key_path(provider: &str) -> Result<PathBuf, String> {
    if !PROVIDERS.contains(&provider) { return Err("Unknown provider".into()); }
    file(&format!("{provider}_API_KEY"), "dpapi")
}

pub fn key(provider: &str) -> Result<Zeroizing<String>, String> {
    let path = key_path(provider)?;
    if !path.exists() { return Ok(Zeroizing::new(String::new())); }
    let bytes = fs::read(path).map_err(|_| "Cannot read saved key")?;
    let decrypted = crypt(&bytes, false)?;
    Ok(Zeroizing::new(std::str::from_utf8(&decrypted).map_err(|_| "Invalid key")?.to_owned()))
}

#[derive(Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Preferences {
    pub chat: String, pub model: String, pub embedding: String, pub embed_model: String,
    pub dimensions: u32, pub language: String,
}

#[derive(Serialize)]
pub struct Settings {
    pub preferences: Preferences, pub theme: String, pub saved: Vec<&'static str>, pub location: PathBuf,
}

pub fn load() -> Result<Settings, String> {
    let mut values = Vec::new();
    for (name, default) in SETTINGS {
        let fallback = std::env::var(name).unwrap_or_else(|_| default.into());
        values.push(read(name, &fallback)?);
    }
    let [chat, model, embedding, embed_model, dimensions, language] = values.try_into().unwrap();
    let mut saved = Vec::new();
    for provider in PROVIDERS {
        if key_path(provider)?.exists() { saved.push(provider); }
    }
    Ok(Settings { preferences: Preferences { chat, model, embedding, embed_model,
        dimensions: dimensions.parse().map_err(|_| "Invalid embedding size")?, language },
        theme: read("Theme", "System")?, saved, location: root()? })
}

pub fn configure(cmd: &mut Command) -> Result<(), String> {
    let p = load()?.preferences;
    cmd.env("AISTUDY_DATA_DIR", root()?).env("AISTUDY_PROFILE", "desktop")
        .env("GENERATION_BACKEND", p.chat).env("GENERATION_MODEL_ID", p.model)
        .env("EMBEDDING_BACKEND", p.embedding).env("EMBEDDING_MODEL_ID", p.embed_model)
        .env("EMBEDDING_MODEL_SIZE", p.dimensions.to_string()).env("OCR_DEFAULT_LANGUAGE", p.language);
    for provider in PROVIDERS {
        let name = format!("{provider}_API_KEY");
        cmd.env_remove(&name);
        let value = key(provider)?;
        if !value.is_empty() { cmd.env(name, value.as_str()); }
    }
    Ok(())
}

#[derive(Deserialize)]
pub struct KeyChange { provider: String, value: String, remove: bool }

pub fn save(p: Preferences, edits: Vec<KeyChange>) -> Result<(), String> {
    if !PROVIDERS.contains(&p.chat.as_str()) || !PROVIDERS.contains(&p.embedding.as_str())
        || !["en", "ar", "en+ar"].contains(&p.language.as_str()) || p.dimensions == 0
        || [&p.model, &p.embed_model].iter().any(|v| v.trim().is_empty() || v.len() > 250 || v.contains(char::is_control)) {
        return Err("Check the provider, model, language and dimensions".into());
    }
    for edit in &edits {
        key_path(&edit.provider)?;
        if edit.value.len() > 4096 { return Err("Invalid key".into()); }
        if edit.remove && !edit.value.trim().is_empty() {
            return Err("Choose either replacing or removing the saved key.".into());
        }
    }
    for edit in edits {
        let path = key_path(&edit.provider)?;
        let value = Zeroizing::new(edit.value);
        if edit.remove && path.exists() {
            fs::remove_file(path).map_err(|_| "Could not remove key")?;
        } else if !edit.remove && !value.trim().is_empty() {
            write(&path, &crypt(value.trim().as_bytes(), true)?)?;
        }
    }
    let values = [p.chat, p.model, p.embedding, p.embed_model, p.dimensions.to_string(), p.language];
    for ((name, _), value) in SETTINGS.into_iter().zip(values) {
        write(&file(name, "txt")?, value.trim().as_bytes())?;
    }
    Ok(())
}

#[tauri::command]
pub fn theme(value: String) -> Result<(), String> {
    if !["Light", "Dark", "System"].contains(&value.as_str()) { return Err("Unknown theme".into()); }
    write(&file("Theme", "txt")?, value.as_bytes())
}
