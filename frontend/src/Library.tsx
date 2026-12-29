import { useState } from "react"
import { ContextMenu } from "radix-ui"
import { FileText, FolderOpen, UploadCloud } from "lucide-react"
import { Button } from "./components/ui/button"
import { active, readable, type Document, type Project, type Startup } from "./api"

const states: Record<string, string> = {
  queued: "Queued", processing: "Reading", indexing: "Indexing", indexed: "Indexed", review_needed: "Review OCR",
  completed: "Ready", awaiting_index: "Local only", failed: "Import failed", cancelled: "Cancelled",
}

export function Library({ project, docs, ready, rebuild, open, action, remove, rename, index, choose, busy }: {
  project?: Project; docs: Document[]; ready: Startup["ready"]; rebuild: boolean
  open: (doc: Document) => void; action: (doc: Document) => void; remove: (doc: Document) => void
  rename: () => void; index: () => void; choose: () => void; busy: boolean
}) {
  const [filter, setFilter] = useState("")
  const matches = docs.filter(d => d.title.toLowerCase().includes(filter.trim().toLowerCase()))
  const jobs = docs.filter(active).length
  return <section className="flex-1 overflow-auto p-6">
    <div className="flex justify-between items-center gap-3">
      <div className="min-w-0"><h1 dir="auto" className="truncate">{project ? project.name + " Library" : "Document Library"}</h1>
        <p className="text-muted mt-1">Drop lecture PDFs or UTF-8 notes to extract text, index screenshots, and search offline.</p></div>
      {project && <div className="flex shrink-0 gap-2">
        <Button onClick={rename}>Rename project</Button>
        <Button variant="default" disabled={busy || (!rebuild && !docs.some(d => d.job?.status === "awaiting_index"))} onClick={index}>
          {rebuild ? "Rebuild index" : "Index pending"}
        </Button>
      </div>}
    </div>
    <div className="mt-4 mb-6 min-h-[100px] flex items-center gap-3 bg-surface border-2 border-dashed border-border rounded-lg px-6 py-4">
      <span className="rounded-lg bg-canvas p-3"><UploadCloud className="text-primary size-6"/></span>
      <div className="flex-1"><strong className="text-[15px]">Drop PDF or TXT files here to import</strong>
        <p className="muted">Up to {ready.file_limit_mb} MB per file · {ready.ocr_languages.includes("eng") && ready.ocr_languages.includes("ara") ? "English & Arabic OCR" : "Local OCR"} · Automatic processing</p></div>
      <Button onClick={choose} disabled={busy}><FolderOpen/>Choose files</Button>
    </div>
    {docs.length > 0 && <>
      <div className="flex items-center justify-between mb-3">
        <input className="max-w-80" value={filter} onChange={e => setFilter(e.target.value)} dir="auto" placeholder="Filter by title…"/>
        <small className="mono">{matches.length} documents{jobs > 0 && " · " + jobs + " active"}</small>
      </div>
      <div className="panel overflow-auto">
        <table className="w-full text-left text-[13px]">
          <thead className="bg-surface text-muted text-xs"><tr>{["Document", "Type & size", "Pages & images", "Status", "Actions"].map(title =>
            <th key={title} className="px-3 py-2 uppercase last:text-right">{title}</th>)}</tr></thead>
          <tbody>{matches.map(doc => {
            const job = doc.job, status = job?.status ?? ""
            const label = active(doc) ? "Cancel" : ["failed", "cancelled"].includes(status) ? "Retry" :
              status === "awaiting_index" && ready.embeddings ? "Index" : job ? "Reprocess" : "Process"
            const state = rebuild && doc.indexed ? "Rebuild index" : job?.result?.review_pages ? "Review OCR" : states[status] ?? "Available"
            return <ContextMenu.Root key={doc.asset_id}>
              <ContextMenu.Trigger asChild>
                <tr className="border-t border-border">
              <td className="p-3 max-w-56"><button disabled={!readable(doc)} className="flex gap-2 items-center max-w-full font-semibold" onClick={() => open(doc)}>
                <FileText className="text-primary"/><span className="truncate" title={doc.title}>{doc.title}</span></button>
                <small className="block wrap-anywhere">{job?.error && job.error !== "embedding_provider_missing" ? job.error.replaceAll("_", " ") : "asset_" + doc.asset_id}</small>
              </td>
              <td className="mono px-3">{doc.file_id.split(".").pop()?.toUpperCase()} · {doc.size < 1048576 ? Math.ceil(doc.size / 1024) + " KB" : (doc.size / 1048576).toFixed(1) + " MB"}</td>
              <td className="mono px-3">{active(doc) && job?.total_pages ? job.completed_pages + "/" + job.total_pages : doc.page_count ?? "—"} {doc.page_count === 1 ? "page" : "pages"} · {job?.saved_images || doc.image_count || 0} {doc.image_count === 1 ? "image" : "images"}</td>
              <td className="px-3"><span className={"rounded-full px-2 py-1 text-xs font-bold " + (state === "Review OCR" ? "bg-[#c45c26] text-white" : status === "failed" ? "bg-[#93000a] text-white" : "bg-surface text-primary")}>{state}</span>
                {active(doc) && <progress className="block w-24 mt-2" max={job?.total_pages || 1} value={status === "processing" && job?.total_pages ? job.completed_pages : undefined}/>}</td>
              <td className="p-3"><div className="flex justify-end gap-1">
                {readable(doc) && <Button size="sm" onClick={() => open(doc)}>Open reader</Button>}
                <Button size="sm" disabled={busy || (rebuild && label === "Index")} onClick={() => action(doc)}>{label}</Button>
                <Button size="sm" disabled={busy} onClick={() => remove(doc)}>Delete file</Button>
              </div></td>
                </tr>
              </ContextMenu.Trigger>
              <ContextMenu.Portal>
                <ContextMenu.Content className="panel p-1 min-w-40">
                  {readable(doc) && <ContextMenu.Item onSelect={() => open(doc)}>Open reader</ContextMenu.Item>}
                  <ContextMenu.Item disabled={busy || (rebuild && label === "Index")} onSelect={() => action(doc)}>{label}</ContextMenu.Item>
                  <ContextMenu.Item disabled={busy} onSelect={() => remove(doc)} className="text-destructive">Delete file</ContextMenu.Item>
                </ContextMenu.Content>
              </ContextMenu.Portal>
            </ContextMenu.Root>
          })}</tbody>
        </table>
        {!matches.length && <p className="p-4">No matching titles</p>}
      </div>
    </>}
  </section>
}
