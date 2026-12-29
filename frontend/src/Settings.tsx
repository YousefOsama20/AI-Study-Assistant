import { useState } from "react"
import { invoke } from "@tauri-apps/api/core"
import { Button } from "./components/ui/button"
import { study, type Startup } from "./api"

const providers = ["OPENAI", "COHERE", "GEMINI", "OPENROUTER"]
const names: Record<string, string> = { OPENAI: "OpenAI", OPENROUTER: "OpenRouter", GEMINI: "Gemini", COHERE: "Cohere" }
const defaults: Record<string, [string, string, number]> = {
  OPENAI: ["gpt-4o-mini", "text-embedding-3-small", 1536],
  COHERE: ["command-a-03-2025", "embed-multilingual-light-v3.0", 384],
  GEMINI: ["gemini-2.5-flash", "gemini-embedding-001", 3072],
  OPENROUTER: ["openai/gpt-4o-mini", "openai/text-embedding-3-small", 1536],
}

export function Settings({ session, theme, changeTheme, apply, tell, busy, jobs }: {
  session: Startup; theme: string; changeTheme: (value: string) => void
  apply: (args: Record<string, unknown>) => void; tell: (text: string) => void; busy: boolean; jobs: boolean
}) {
  const [form, setForm] = useState(session.settings.preferences)
  const [keys, setKeys] = useState<Record<string, string>>({})
  const [remove, setRemove] = useState<Record<string, boolean>>({})
  const [testing, setTesting] = useState(false)
  const [testingLabel, setTestingLabel] = useState("")
  async function test(embedding: boolean) {
    setTestingLabel(embedding ? "embedding" : "chat")
    setTesting(true)
    try {
      const dimensions = await invoke<number>("test_router", {
        embedding, model: embedding ? form.embedModel : form.model, key: keys.OPENROUTER ?? "",
      })
      if (embedding) setForm(f => ({ ...f, dimensions }))
      tell(embedding ? "Embedding test passed · " + dimensions + " dimensions" : "Chat test passed")
    } catch (error) { tell(String(error)) }
    finally { setTesting(false) }
  }
  function choose(provider: string, embedding: boolean) {
    const [model, embedModel, dimensions] = defaults[provider]
    const saved = session.settings.preferences
    if (embedding) {
      setForm({ ...form, embedding: provider, embedModel: provider === saved.embedding ? saved.embedModel : embedModel,
        dimensions: provider === saved.embedding ? saved.dimensions : dimensions })
    } else setForm({ ...form, chat: provider, model: provider === saved.chat ? saved.model : model })
  }
  return <section className="flex-1 overflow-auto p-6">
    <form className="max-w-3xl mx-auto grid gap-5" onSubmit={e => {
      e.preventDefault()
      if (busy || testing) return
      const edits = providers.map(provider => ({
        provider, value: keys[provider]?.trim() ?? "", remove: !!remove[provider],
      })).filter(edit => edit.value || edit.remove)
      apply({ preferences: form, edits })
    }}>
      <div className="panel p-6 grid gap-3">
        <div className="flex items-center justify-between"><h2>OCR & Language Recognition</h2><small className="text-primary">Offline</small></div>
        <small>{session.ready.ocr ? "Tesseract ready" : "OCR unavailable"} · Installed packs {session.ready.ocr_languages.join(", ")}</small>
        <div className="grid grid-cols-2 gap-4">
          <label>OCR language<select value={form.language} onChange={e => setForm({ ...form, language: e.target.value })}>
            <option value="en+ar">English + Arabic</option><option value="en">English</option><option value="ar">Arabic</option>
          </select></label>
          <label>Appearance<select value={theme} onChange={e => changeTheme(e.target.value)}>
            {["System", "Light", "Dark"].map(t => <option key={t}>{t}</option>)}
          </select></label>
        </div>
        <small>Reprocess existing documents to apply a new OCR language.</small>
      </div>
      <div className="panel p-6 grid gap-4">
        <div className="flex items-center justify-between"><h2>AI Providers & Privacy</h2><small className="bg-[#c45c26] text-white px-2 rounded-full">DPAPI protected</small></div>
        <p className="bg-surface p-3 rounded-md text-sm">Local OCR and keyword search work offline. Embedding sends document text to the configured provider. Chat sends questions and matching excerpts. Provider fees may apply.</p>
        <small>Windows protects saved keys for this account. Leave a key blank to keep it.</small>
        <fieldset disabled={testing} className="grid gap-3">
          {[false, true].map(embedding => <div key={String(embedding)} className="flex gap-3 items-end">
            <label className="w-36">{embedding ? "Embedding" : "Chat"} provider
              <select value={embedding ? form.embedding : form.chat} onChange={e => choose(e.target.value, embedding)}>
                {providers.map(p => <option key={p} value={p}>{names[p]}</option>)}
              </select>
            </label>
            <label className="flex-1">Model ID<input required maxLength={250} pattern=".*\S.*" value={embedding ? form.embedModel : form.model}
              onChange={e => setForm({ ...form, [embedding ? "embedModel" : "model"]: e.target.value })}/></label>
            {embedding && <label className="w-24">Dimensions<input type="number" min="1" required value={form.dimensions}
              onChange={e => setForm({ ...form, dimensions: +e.target.value })}/></label>}
            {(embedding ? form.embedding : form.chat) === "OPENROUTER" && <Button type="button" onClick={() => test(embedding)}>Test {embedding ? "embedding" : "chat"}</Button>}
          </div>)}
          <div className="grid grid-cols-2 gap-4">
            {providers.map(p => <div key={p}>
              <label>{names[p]} API key
                <input type="password" autoComplete="off" maxLength={4096} value={keys[p] ?? ""} disabled={remove[p]}
                  placeholder={session.settings.saved.includes(p) ? "Key saved" : "No key saved"}
                  onChange={e => setKeys({ ...keys, [p]: e.target.value })}/>
              </label>
              {session.settings.saved.includes(p) && <label className="flex items-center mt-2 text-xs">
                <input type="checkbox" checked={!!remove[p]} disabled={!!keys[p]?.trim()}
                  onChange={e => setRemove({ ...remove, [p]: e.target.checked })}/>
                {keys[p]?.trim() ? "Replace saved key on save" : "Remove saved key"}
              </label>}
            </div>)}
          </div>
        </fieldset>
      </div>
      <div className="panel p-6 grid gap-3">
        <h2>Storage & Local Backend</h2>
        <p className="mono wrap-anywhere">{session.settings.location}</p>
        <small>PDF and UTF-8 TXT · {session.ready.file_limit_mb} MB per file</small>
        <div className="flex gap-2">
          <Button type="button" onClick={() => invoke("open_library").catch(e => tell(String(e)))}>Open folder</Button>
          <Button type="button" onClick={() => study("cleanup", {}).then(() => tell("Cleanup complete")).catch(e => tell(String(e)))}>Retry cleanup</Button>
          <Button type="button" onClick={() => tell("Miftah 0.1.0 · English and Arabic OCR")}>About Miftah</Button>
        </div>
      </div>
      <div className="flex flex-wrap items-center justify-end gap-2">
        <small role="status" className="mr-auto max-w-80">
          {testing ? "Testing OpenRouter " + testingLabel + ". Save will be available when the test finishes."
            : busy ? "Waiting for the current request to finish."
            : jobs ? "The backend will restart and resume unfinished imports." : ""}
        </small>
        <Button type="button" onClick={() => { setKeys({}); setRemove({}); setForm(session.settings.preferences) }}>Discard changes</Button>
        <Button variant="default" disabled={busy || testing}>Save & restart backend</Button>
      </div>
    </form>
  </section>
}
