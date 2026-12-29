import { useEffect, useState } from "react"
import { invoke } from "@tauri-apps/api/core"
import { ArrowLeft, Minus, Plus } from "lucide-react"
import { Button } from "./components/ui/button"
import { study, type Document, type Hit, type Page } from "./api"
import { position } from "./geometry"

export type Selection = { doc: Document; page: number; hit?: Hit; query?: string }

function Preview({ project, asset, page, image, thumbnail, onError }: {
  project: number; asset: number; page: number; image?: string; thumbnail?: boolean; onError: (message: string) => void
}) {
  const [url, setUrl] = useState("")
  useEffect(() => {
    let alive = true, objectUrl = ""
    setUrl("")
    invoke<ArrayBuffer>("preview", { project, asset, page, image, thumbnail: !!thumbnail }).then(bytes => {
      if (!alive) return
      objectUrl = URL.createObjectURL(new Blob([bytes]))
      setUrl(objectUrl)
    }).catch(error => { if (alive && !thumbnail) onError(String(error)) })
    return () => { alive = false; URL.revokeObjectURL(objectUrl) }
  }, [project, asset, page, image, thumbnail])
  return url ? <img alt={image ? "Extracted image" : "Page " + page} src={url} className="w-full object-contain" /> : null
}

export function SourceList({ hits, open, current }: { hits: Hit[]; open: (hit: Hit) => void; current?: Hit }) {
  return <div className="grid gap-2">{hits.map((hit, i) =>
    <Button key={i} onClick={() => open(hit)} className={"block text-left p-3 whitespace-normal " + (hit === current ? "border-[#c45c26] bg-surface" : "")}>
      <span className="text-primary" dir="auto">{hit.number ? "[" + hit.number + "] " : ""}{hit.title} · Page {hit.page_number}</span>
      <p className="mono text-muted">{hit.placement_ids?.join(", ")}</p>
      <p dir="auto" className="mt-1 font-normal wrap-anywhere">{hit.excerpt}</p>
    </Button>)}</div>
}

export function Reader({ project, selection, navigate, close, sources, follow, chat, tell }: {
  project: number; selection: Selection; navigate: (page: number) => void; close: () => void
  sources: Hit[]; follow: (hit: Hit) => void; chat: boolean; tell: (message: string) => void
}) {
  const { doc, page, hit, query } = selection, asset = doc.asset_id
  const [data, setData] = useState<Page>()
  const [zoom, setZoom] = useState(100)
  const [tab, setTab] = useState("Text")
  const [picture, setPicture] = useState(0)
  const [mark, setMark] = useState(true)
  const [showDetails, setShowDetails] = useState(true)
  const [native, setNative] = useState(false)
  const [edit, setEdit] = useState("")
  const [number, setNumber] = useState(String(page))
  const selected = data?.images[picture], placement = selected?.placement_id ?? ""
  useEffect(() => {
    let alive = true
    setData(undefined)
    setNative(false)
    setNumber(String(page))
    study("page", { project, asset, page }).then(result => {
      if (!alive) return
      setData(result)
      const match = result.images.findIndex(image => hit?.placement_ids?.includes(image.placement_id))
      const fallback = result.images.findIndex(image => hit?.image_ids?.includes(image.image_id) ||
        (query && image.raw_text.toLowerCase().includes(query.toLowerCase())))
      setPicture(Math.max(0, match >= 0 ? match : fallback))
      setTab(result.images.length ? "Images" : "Text")
    }).catch(error => { if (alive) tell(String(error)) })
    return () => { alive = false }
  }, [project, asset, page, hit])
  useEffect(() => { setEdit(data?.corrections[placement] ?? "") }, [data, placement])
  useEffect(() => {
    const handle = (event: KeyboardEvent) => {
      if (event.target instanceof HTMLInputElement || event.target instanceof HTMLTextAreaElement ||
        document.querySelector("dialog[open]")) return
      if (event.key === "PageDown" && page < doc.page_count) navigate(page + 1)
      else if (event.key === "PageUp" && page > 1) navigate(page - 1)
      else if (event.ctrlKey && ["+", "="].includes(event.key)) setZoom(z => Math.min(350, z + 25))
      else if (event.ctrlKey && event.key === "-") setZoom(z => Math.max(50, z - 25))
      else return
      event.preventDefault()
    }
    window.addEventListener("keydown", handle)
    return () => window.removeEventListener("keydown", handle)
  }, [page, doc.page_count, navigate])

  async function save() {
    try {
      const result = await study("equation", { project, asset, page, placement, corrected: edit })
      setData(previous => previous && ({ ...previous, text: result.text, corrections: { ...previous.corrections, [placement]: edit } }))
      tell("Correction saved")
    } catch (error) { tell(String(error)) }
  }
  const pdf = doc.file_id.toLowerCase().endsWith(".pdf")
  const first = Math.max(1, Math.min(page - 2, doc.page_count - 4))
  const preview = { project, asset, page, onError: tell }
  return <div className="flex min-w-0 flex-1">
    <div className="flex flex-1 min-w-0 flex-col">
      <div className="flex items-center justify-between gap-1 border-b border-border bg-surface px-3 py-2">
        <Button size="sm" onClick={close}><ArrowLeft/>{query ? "Back to results" : "Back"}</Button>
        <div className="flex items-center gap-1">
          <Button size="sm" disabled={page <= 1} onClick={() => navigate(page - 1)}><span className="hidden min-[1150px]:inline">Previous</span><span className="min-[1150px]:hidden">‹</span></Button>
          <input aria-label="Page number" className="max-w-12 text-center" value={number} onChange={e => setNumber(e.target.value)}
            onKeyDown={e => { if (e.key === "Enter") { const n = Number(number); if (Number.isInteger(n) && n > 0 && n <= doc.page_count) navigate(n); else setNumber(String(page)) } }}/>
          <span className="mono">of {doc.page_count}</span>
          <Button size="sm" disabled={page >= doc.page_count} onClick={() => navigate(page + 1)}><span className="hidden min-[1150px]:inline">Next</span><span className="min-[1150px]:hidden">›</span></Button>
        </div>
        <div className="flex items-center gap-1">
          <small className="hidden min-[1200px]:inline">Zoom</small>
          <Button size="icon" aria-label="Zoom out" onClick={() => setZoom(Math.max(50, zoom - 25))}><Minus/></Button>
          <Button size="sm" onClick={() => setZoom(100)}>{zoom === 100 ? "Fit" : zoom + "%"}</Button>
          <Button size="icon" aria-label="Zoom in" onClick={() => setZoom(Math.min(350, zoom + 25))}><Plus/></Button>
          {!chat && <Button size="sm" className="min-[1150px]:hidden" onClick={() => setShowDetails(!showDetails)}>Details</Button>}
        </div>
      </div>
      <div className="flex min-h-0 flex-1">
        {!chat && <aside className="hidden min-[1150px]:block w-24 bg-surface border-r border-border overflow-auto p-2">
          <small>PAGES</small>
          {Array.from({ length: Math.min(5, doc.page_count) }, (_, i) => first + i).map(n =>
            <Button key={n} className={"my-2 w-full flex-col " + (n === page ? "border-primary" : "")} onClick={() => navigate(n)}>
              {pdf && <Preview {...preview} page={n} thumbnail/>}{n}
            </Button>)}
        </aside>}
        <div key={page + ":" + asset} className="flex-1 overflow-auto bg-canvas p-6">
          {!data ? <p>Opening page…</p> : <div className="relative mx-auto bg-white text-[#20272c] rounded-lg overflow-hidden" style={{ width: zoom + "%" }}>
            {pdf ? <>
              <Preview {...preview}/>
              {mark && data.ocr_blocks?.map((word, i) => (!selected || !word.placement_ids?.length || word.placement_ids.includes(placement)) &&
                <span key={i} className="absolute pointer-events-none bg-[#f8c5535c]" style={position(data, word.bounding_box)}/>)}
              {data.images.map((image, i) => <button key={image.placement_id} aria-label={"Image " + image.order}
                className={"absolute " + (i === picture ? "border-2 border-[#237d80]" : "")} style={position(data, image.bounding_box)}
                onClick={() => { setPicture(i); setTab("Images") }}/>)}
            </> : <article dir="auto" className="reading p-6" style={{ fontSize: 16 * zoom / 100 }}>{data.text}</article>}
          </div>}
        </div>
      </div>
    </div>
    {!chat && <aside className={"w-[270px] min-[1150px]:w-[344px] overflow-y-auto border-l border-border bg-surface p-3 " +
      (showDetails ? "" : "hidden min-[1150px]:block")}>
      <div className="flex border-b border-border mb-4 font-semibold">{["Text", "Images", "Sources"].map(name =>
        <button key={name} className={"px-3 py-2 border-b-2 " + (tab === name ? "text-primary border-primary" : "border-transparent")}
          onClick={() => setTab(name)}>{name}</button>)}</div>
      {tab === "Sources" ? sources.length ? <SourceList hits={sources} open={follow} current={hit}/> : <small>Ask a question to see sources.</small>
      : data && (tab === "Text" ? <>
        {data.text_blocks && <label className="flex items-center mb-3"><input type="checkbox" checked={native} onChange={e => setNative(e.target.checked)}/> Show native text only</label>}
        <article dir="auto" className="reading panel p-3">{native ? data.text_blocks?.map(b => b.text).join("\n") || "No native text" : data.text}</article>
      </> : <div className="space-y-3">
        {selected && <div className="flex items-center justify-between">
          <strong>Image {selected.order} <small className="mono">{selected.placement_id}</small></strong>
          {selected.needs_ocr_review && <span className="rounded-full bg-[#c45c26] text-white text-xs px-2">Review OCR</span>}
        </div>}
        {data.needs_ocr_review && <p className="text-destructive">Review OCR against the original page.</p>}
        <label className="flex items-center"><input type="checkbox" checked={mark} onChange={e => setMark(e.target.checked)}/>Highlight OCR text</label>
        {selected && <>
          <select aria-label="Image" value={picture} onChange={e => setPicture(+e.target.value)}>
            {data.images.map((image, i) => <option key={i} value={i}>Image {image.order} · {image.placement_id}</option>)}
          </select>
          <Preview {...preview} image={selected.image_id}/>
          <div className="panel p-3">
            <small className="font-bold">RECOGNIZED TEXT</small><small className="mono float-right">Confidence {selected.ocr_confidence == null ? "Unavailable" : Math.round(selected.ocr_confidence * 100) + "%"}</small>
            <p dir="auto" className="whitespace-pre-wrap mt-2">{selected.raw_text || "No text detected"}</p>
          </div>
        </>}
        <label>Equation correction<textarea dir="auto" value={edit} maxLength={4096} onChange={e => setEdit(e.target.value)}/></label>
        <Button onClick={save}>Save correction</Button>
        <p className="muted">Clear and save to remove this correction from local search.</p>
      </div>)}
    </aside>}
  </div>
}
