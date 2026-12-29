import { useEffect, useRef, useState } from "react"
import { createRoot } from "react-dom/client"
import { invoke } from "@tauri-apps/api/core"
import { ContextMenu } from "radix-ui"
import { listen } from "@tauri-apps/api/event"
import { Folder, Moon, Plus, Search, Settings2, Sun, MessageSquare, X } from "lucide-react"
import { Button } from "./components/ui/button"
import { Library } from "./Library"
import { Reader, SourceList, type Selection } from "./Reader"
import { Settings } from "./Settings"
import { active, readable, study, type Answer, type Document, type Hit, type Project, type Startup } from "./api"
import "./styles.css"

type Section = "library" | "search" | "ask" | "settings"
type Message = Answer & { question: string }
type Dialog = { title: string; detail?: string; name?: string; submit: (name: string) => Promise<void> }

function Confirmation({ dialog, close, run }: { dialog: Dialog; close: () => void; run: (action: () => Promise<void>) => void }) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => { ref.current?.showModal() }, [])
  return <dialog ref={ref} className="panel p-6" onCancel={close}>
    <form className="grid gap-4" onSubmit={e => {
      e.preventDefault()
      const value = String(new FormData(e.currentTarget).get("name") ?? "").trim()
      if (dialog.name !== undefined && !value) return
      close()
      run(() => dialog.submit(value))
    }}>
      <h2>{dialog.title}</h2>
      {dialog.detail && <p dir="auto">{dialog.detail}</p>}
      {dialog.name !== undefined && <input name="name" aria-label="Project name" dir="auto" required defaultValue={dialog.name} maxLength={160} autoFocus/>}
      <div className="flex justify-end gap-2">
        <Button type="button" onClick={close} autoFocus={dialog.name === undefined}>Cancel</Button>
        <Button variant={dialog.title.startsWith("Delete") ? "danger" : "default"}>{dialog.title}</Button>
      </div>
    </form>
  </dialog>
}

function App() {
  const [session, setSession] = useState<Startup>()
  const [startup, setStartup] = useState("Opening your library…")
  const [theme, setTheme] = useState("System")
  const [dark, setDark] = useState(false)
  const [projects, setProjects] = useState<Project[]>([])
  const [id, setId] = useState(0)
  const [docs, setDocs] = useState<Document[]>([])
  const [rebuild, setRebuild] = useState(false)
  const [section, setSection] = useState<Section>("library")
  const [selection, setSelection] = useState<Selection>()
  const [showRail, setShowRail] = useState(true)
  const [query, setQuery] = useState("")
  const [hits, setHits] = useState<Hit[]>([])
  const [more, setMore] = useState(false)
  const [question, setQuestion] = useState("")
  const [messages, setMessages] = useState<Message[]>([])
  const [busy, setBusy] = useState(false)
  const [asking, setAsking] = useState(false)
  const [notice, tell] = useState("")
  const [dialog, setDialog] = useState<Dialog>()
  const [online, setOnline] = useState(true)
  const version = useRef(0), searchVersion = useRef(0), refreshVersion = useRef(0)
  const project = projects.find(p => p.project_id === id)
  const chat = section === "ask"
  const jobs = docs.some(active)
  const ai = session?.ready.generation && session.ready.embeddings
  const sources = messages.flatMap(m => m.citations.length ? m.citations : m.sources)
  const transcript = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const media = matchMedia("(prefers-color-scheme: dark)")
    const apply = () => {
      const enabled = theme === "Dark" || theme === "System" && media.matches
      document.documentElement.classList.toggle("dark", enabled)
      setDark(enabled)
    }
    apply()
    media.addEventListener("change", apply)
    return () => media.removeEventListener("change", apply)
  }, [theme])
  useEffect(() => {
    if (!notice) return
    const timer = setTimeout(() => tell(""), 10000)
    return () => clearTimeout(timer)
  }, [notice])
  useEffect(() => { transcript.current?.scrollTo(0, transcript.current.scrollHeight) }, [messages])

  function switchProject(next: number) {
    version.current++
    searchVersion.current++
    setId(next)
    setDocs([])
    setSelection(undefined)
    setSection("library")
    setMessages([])
    setHits([])
    setQuery("")
    setQuestion("")
    setRebuild(false)
    setMore(false)
    setAsking(false)
  }
  async function refresh(projectId: number, ticket: number) {
    if (!projectId) return
    const sequence = ++refreshVersion.current
    const result = await study("documents", { project: projectId })
    if (ticket !== version.current || sequence !== refreshVersion.current) return
    setDocs(result.documents)
    setRebuild(result.requires_rebuild)
    setProjects(old => old.map(p => p.project_id === projectId ? { ...p, document_count: result.documents.length } : p))
  }
  async function connect(args?: Record<string, unknown>) {
    setSession(undefined)
    setStartup(args ? "Saving settings and restarting the backend…" : "Opening your library…")
    try {
      const boot = await invoke<Startup>(args ? "save_settings" : "start", args)
      const list = await study("projects", {})
      setSession(boot)
      setOnline(true)
      setTheme(boot.settings.theme)
      setProjects(list.projects)
      const next = list.projects.find(p => p.project_id === id)?.project_id ?? list.projects[0]?.project_id ?? 0
      switchProject(next)
      if (args) {
        setSection("settings")
        tell("Settings saved. The backend is ready.")
      }
    } catch (error) {
      setStartup(String(error))
      if (args) {
        setSession(session)
        setOnline(false)
        tell(String(error))
      }
    }
  }
  useEffect(() => { void connect() }, [])
  useEffect(() => {
    if (!id || !session) return
    const ticket = version.current
    let stopped = false
    const update = async () => {
      try { await refresh(id, ticket) } catch (e) { if (!stopped) tell(String(e)) }
    }
    void update()
    const timer = jobs ? setInterval(update, 950) : undefined
    return () => { stopped = true; clearInterval(timer) }
  }, [id, session, jobs])
  useEffect(() => {
    if (!session) return
    const timer = setInterval(() => study("ready", {}).then(() => setOnline(true)).catch(() => setOnline(false)), 12000)
    return () => clearInterval(timer)
  }, [session])
  const wasActive = useRef(false)
  useEffect(() => {
    if (wasActive.current && !jobs && docs.length && document.hidden) void invoke("notify_import")
    wasActive.current = jobs
  }, [jobs, docs.length])

  async function run(action: () => Promise<void>) {
    if (busy) return
    setBusy(true)
    try { await action() } catch (error) { tell(String(error)) }
    finally { setBusy(false) }
  }
  function navigate(target: Section) {
    if (!id && (target === "ask" || target === "search")) { tell("Create a project or import a document first."); return }
    tell("")
    if (target === "ask") {
      if (chat) { setSection("library"); return }
      const doc = docs.find(readable)
      if (!selection && doc) setSelection({ doc, page: 1 })
    } else setSelection(undefined)
    setSection(target)
  }
  function open(doc: Document) {
    if (!chat) setSection("library")
    setSelection({ doc, page: 1 })
  }
  function follow(hit: Hit) {
    const doc = docs.find(d => d.asset_id === hit.asset_id)
    if (!doc) { tell("This document is no longer available."); return }
    setSelection({ doc, page: Math.max(1, hit.page_number), hit, query: chat ? undefined : query })
  }
  async function create(name: string) {
    const result = await study("create", { name })
    setProjects(old => [{ ...result, document_count: 0 }, ...old])
    switchProject(result.project_id)
    return result.project_id
  }
  function nameProject(rename = false) {
    setDialog({ title: rename ? "Rename project" : "New project", name: rename ? project?.name : "",
      submit: async name => {
        if (rename) {
          await study("rename", { project: id, name })
          setProjects(old => old.map(p => p.project_id === id ? { ...p, name } : p))
        } else await create(name)
      } })
  }
  function importFiles(dropped = false) {
    void run(async () => {
      const result = await invoke<{ project: Project | null; errors: string[] }>("import_files", { project: id, dropped })
      if (result.project) {
        const created = result.project
        setProjects(old => [{ ...created, document_count: 0 }, ...old])
        switchProject(created.project_id)
      } else if (id) await refresh(id, version.current)
      else return
      navigate("library")
      if (result.errors.length) tell(result.errors.join("\n"))
    })
  }
  function remove(doc?: Document, target = project) {
    if (!target) return
    if (doc ? active(doc) : target.project_id === id && jobs) { tell("Cancel active jobs and wait for them to stop first."); return }
    setDialog({ title: doc ? "Delete file" : "Delete project",
      detail: (doc ? doc.title : target.name + " (" + target.document_count + " files)") +
        " · Remove imported copies, OCR, corrections, images and index entries. Original files are kept.",
      submit: async () => {
        const result = doc ? await study("deleteFile", { project: id, asset: doc.asset_id }) : await study("deleteProject", { project: target.project_id })
        if (doc) {
          switchProject(id)
          await refresh(id, version.current)
        } else {
          const remaining = projects.filter(p => p.project_id !== target.project_id)
          setProjects(remaining)
          if (target.project_id === id) switchProject(remaining[0]?.project_id ?? 0)
        }
        if (result?.pending) tell("Cleanup pending. Close open files and select Retry cleanup in Settings.")
      } })
  }
  async function job(doc: Document) {
    const state = doc.job
    if (state && (active(doc) || ["cancelled", "failed"].includes(state.status) ||
      state.status === "awaiting_index" && session?.ready.embeddings)) {
      await study("job", { project: id, id: state.job_id, cancel: active(doc) })
    } else await study("process", { project: id, file: doc.file_id })
    await refresh(id, version.current)
  }
  function index() {
    if (!session?.ready.embeddings) { navigate("settings"); tell("Configure an embedding provider first."); return }
    if (rebuild) {
      if (jobs) { tell("Wait for imports to finish first."); return }
      setDialog({ title: "Rebuild index", detail: "Send stored text to " + session.settings.preferences.embedModel + " to rebuild this project. Fees may apply.",
        submit: async () => { await study("rebuild", { project: id }); await refresh(id, version.current) } })
    } else void run(async () => {
      for (const doc of docs.filter(d => d.job?.status === "awaiting_index")) await job(doc)
    })
  }
  async function search(append = false) {
    const ticket = ++searchVersion.current
    if (!query.trim()) return
    try {
      const result = await study("search", { project: id, text: query.trim(), offset: append ? hits.length : 0 })
      if (ticket !== searchVersion.current) return
      setHits(append ? [...hits, ...result.results] : result.results)
      setMore(result.results.length === 25)
      if (!result.results.length) tell("No matching pages")
    } catch (e) { tell(String(e)) }
  }
  async function ask() {
    if (asking || !question.trim()) return
    if (rebuild || !docs.some(d => d.indexed)) { tell("Index the project in Library first."); return }
    const ticket = version.current
    setAsking(true)
    try {
      const result = await study("ask", { project: id, text: question.trim() })
      if (ticket !== version.current) return
      setMessages(old => [...old, { ...result, question }])
      setQuestion("")
    } catch (e) { tell(String(e)) }
    finally { if (ticket === version.current) setAsking(false) }
  }

  function command(action: string) {
    if (!session || dialog || busy) return
    if (action === "new") nameProject()
    else if (action === "import") importFiles()
    else if (action === "about") tell("Miftah 0.1.0 · Local study library")
    else if (["library", "search", "settings", "ask"].includes(action)) navigate(action as Section)
  }
  useEffect(() => {
    const key = (event: KeyboardEvent) => {
      if (dialog) return
      if (event.key === "Escape") { setSelection(undefined); if (chat) setSection("library"); return }
      const shortcut = ({ n: "new", o: "import", k: "search" } as Record<string, string>)[event.key.toLowerCase()]
      if (event.ctrlKey && shortcut) { event.preventDefault(); command(shortcut) }
    }
    window.addEventListener("keydown", key)
    const menu = listen<string>("menu", event => command(event.payload))
    const drop = listen("dropped", () => { if (session && !busy && !dialog) importFiles(true) })
    return () => { window.removeEventListener("keydown", key); void menu.then(fn => fn()); void drop.then(fn => fn()) }
  })
  if (!session) return <main className="h-screen grid place-content-center gap-4 text-center">
    <img className="size-16 mx-auto" src="/logo.png" alt="Miftah"/><h2>{startup}</h2>
    {!startup.endsWith("…") && <Button onClick={() => connect()}>Try again</Button>}
  </main>
  const appearance = (value: string) => {
    setTheme(value)
    void invoke("theme", { value }).catch(error => tell(String(error)))
  }
  return <main className="h-screen flex flex-col">
    <header className="toolbar flex h-14 shrink-0 items-center gap-3 bg-surface border-b border-border px-4">
      <button className="flex items-center gap-2 font-semibold text-base" onClick={() => navigate("library")}><img className="size-9" src="/logo.png" alt=""/>Miftah</button>
      <Button aria-label="Toggle projects" size="icon" className="min-[1150px]:hidden" onClick={() => setShowRail(!showRail)}><Folder/></Button>
      <span className="text-primary">/</span>
      {project && section !== "settings" && <><span className="text-primary truncate max-w-36" dir="auto">{project.name}</span><span className="text-primary">/</span></>}
      <span className="truncate font-semibold text-[15px]" dir="auto">{selection?.doc.title ?? ({ library: "Document Library", search: "Search", settings: "Settings", ask: "Ask" })[section]}</span>
      <span className="bg-primary text-primary-foreground text-xs px-2 rounded-full whitespace-nowrap">{online ? chat && ai ? "AI ready" : "Local ready" : "Disconnected"}</span>
      <div className="ml-auto flex gap-2 shrink-0">
        {!online && <Button onClick={() => connect()}>Reconnect</Button>}
        <div className="theme-toggle flex bg-background p-0.5 rounded-md border border-border">
          <Button size="sm" aria-pressed={!dark} onClick={() => appearance("Light")}><Sun/>Light</Button>
          <Button size="sm" aria-pressed={dark} onClick={() => appearance("Dark")}><Moon/>Dark</Button>
        </div>
        <Button aria-pressed={section === "search"} onClick={() => navigate("search")}><Search className="text-primary"/>Search</Button>
        <Button aria-pressed={chat} onClick={() => navigate("ask")}><MessageSquare className="text-[#f28c28]"/>Ask</Button>
        <Button aria-pressed={section === "settings"} onClick={() => navigate("settings")}><Settings2/>Settings</Button>
      </div>
    </header>
    <div className="flex flex-1 min-h-0">
      <aside className={"w-44 min-[1150px]:w-[232px] flex-col bg-surface p-3 border-r border-border gap-3 " +
        (showRail ? "flex" : "hidden min-[1150px]:flex")}>
        <small className="font-bold tracking-wide">PROJECTS</small><Button onClick={() => nameProject()} disabled={busy}><Plus/>New project</Button>
        <div className="overflow-auto max-h-[40%]">{projects.map(p => <ContextMenu.Root key={p.project_id}>
          <ContextMenu.Trigger asChild><button disabled={busy}
          onClick={() => switchProject(p.project_id)} className={"w-full flex gap-2 rounded-md items-center p-2 " + (p.project_id === id ? "selected" : "")}>
          <Folder/><span className="truncate" dir="auto">{p.name}</span><small className="ml-auto bg-canvas rounded-full px-2">{p.document_count}</small>
          </button></ContextMenu.Trigger>
          <ContextMenu.Portal>
            <ContextMenu.Content className="panel p-1 min-w-40">
              <ContextMenu.Item disabled={busy} onSelect={() => remove(undefined, p)} className="text-destructive">Delete project</ContextMenu.Item>
            </ContextMenu.Content>
          </ContextMenu.Portal>
        </ContextMenu.Root>)}</div>
        {(selection || chat) && <div className="overflow-auto border-t border-border pt-3">
          <small>IN {project?.name}</small>
          {docs.filter(readable).map(doc => <button key={doc.asset_id} onClick={() => open(doc)}
            className={"flex p-2 text-xs gap-1 w-full " + (doc.asset_id === selection?.doc.asset_id ? "selected" : "")}>
            <span className="truncate">{doc.title}</span><span className="ml-auto">{doc.page_count}p</span>
          </button>)}
        </div>}
        <div className="mt-auto grid gap-2 border-t border-border pt-3">
          {project && <Button variant="ghost" className="text-destructive" disabled={busy} onClick={() => remove()}>Delete project</Button>}
          <Button variant="default" disabled={busy} onClick={() => importFiles()}><Plus/>Add files</Button>
          <small className="text-center">PDF or UTF-8 TXT · {session.ready.file_limit_mb} MB</small>
        </div>
      </aside>
      {section === "settings" && <Settings session={session} theme={theme} changeTheme={appearance} tell={tell}
        busy={busy || asking} jobs={jobs} apply={args => run(() => connect(args))}/>}
      {section === "library" && !selection && <Library key={id} project={project} docs={docs} ready={session.ready} rebuild={rebuild}
        open={open} action={doc => run(() => job(doc))} remove={remove} rename={() => nameProject(true)} index={index} choose={() => importFiles()} busy={busy}/>}
      {section === "search" && <section className={"flex-1 overflow-auto p-6 " + (selection ? "hidden" : "")}>
        <form className="flex gap-3 mb-4" onSubmit={e => { e.preventDefault(); void search() }}>
          <input autoFocus dir="auto" required maxLength={512} placeholder="Search this project, including text in images…" value={query}
            onChange={e => { searchVersion.current++; setQuery(e.target.value); setHits([]); setMore(false) }}/>
          <Button variant="default">Search</Button>
        </form>
        <SourceList hits={hits} open={follow}/>{more && <Button onClick={() => search(true)}>More results</Button>}
      </section>}
      {selection && <Reader key={selection.doc.asset_id} project={id} selection={selection} chat={chat} tell={tell}
        navigate={page => setSelection({ doc: selection.doc, page })} close={() => { setSelection(undefined); if (chat) setSection("library") }}
        sources={sources} follow={follow}/>}
      {chat && <section className={"flex flex-col bg-surface border-l border-border p-3 " + (selection ? "w-[310px] min-[1150px]:w-[392px]" : "flex-1")}>
        <div className="flex items-center justify-between gap-2">
          <div className="min-w-0"><h2 className="truncate">Ask {project?.name}</h2>
            <small className="mono">{rebuild ? "Rebuild index in Library" : docs.filter(d => d.indexed).length + " indexed · " + docs.filter(d => readable(d) && !d.indexed).length + " local only"}</small>
          </div><Button disabled={asking} onClick={() => setMessages([])}>Clear chat</Button>
        </div>
        <div ref={transcript} className="flex-1 overflow-auto py-4 space-y-4">
          {messages.map((m, i) => <div key={i}>
            <p dir="auto" className="bg-primary text-primary-foreground rounded-lg p-3 ml-8">{m.question}</p>
            <div className="panel p-3 mt-3">
              <div className="flex justify-between mb-2"><small className="font-bold text-primary">{m.citations.length ? "ANSWER WITH CITATIONS" : "ANSWER"}</small>
                <small className="mono">{(m.citations.length || m.sources.length)} sources</small></div>
              <p dir="auto" className="whitespace-pre-wrap wrap-anywhere">{m.answer}</p>
              <p className="muted my-3 border-t border-border pt-2">{m.citations.length ? "CITATIONS" : "RETRIEVED PASSAGES"}</p>
              <SourceList hits={m.citations.length ? m.citations : m.sources} open={follow} current={selection?.hit}/>
            </div>
          </div>)}
        </div>
        <form className="flex gap-2" onSubmit={e => { e.preventDefault(); void ask() }}>
          <input dir="auto" placeholder="Ask a question…" value={question} disabled={asking} onChange={e => setQuestion(e.target.value)}/>
          <Button variant="default" disabled={!ai || asking}>Ask</Button>
        </form>
        <small className="mt-2">{asking ? "Searching indexed documents…" : ai ? "Questions and matching excerpts go to your providers." : "Configure chat and embeddings in Settings."}</small>
      </section>}
    </div>
    {dialog && <Confirmation dialog={dialog} close={() => setDialog(undefined)} run={run}/>}
    {notice && <div role="status" className="fixed bottom-6 left-1/2 -translate-x-1/2 panel shadow-lg p-3 flex items-center gap-3 whitespace-pre-wrap">
      {notice}<button aria-label="Dismiss" onClick={() => tell("")}><X/></button></div>}
  </main>
}

createRoot(document.getElementById("root")!).render(<App/>)
