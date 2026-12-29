import { invoke } from "@tauri-apps/api/core"

export type Project = { project_id: number; name: string; document_count: number }
export type Job = {
  job_id: string; status: string; error?: string; completed_pages: number; total_pages: number
  saved_images: number; embedded_chunks: number; result?: { review_pages: number }
}
export type Document = {
  asset_id: number; file_id: string; title: string; size: number; page_count: number
  image_count: number; processed: boolean; indexed: boolean; job?: Job
}
export type Hit = {
  title: string; excerpt: string; asset_id: number; page_number: number; number?: number
  placement_ids?: string[]; image_ids?: string[]
}
export type Answer = { answer: string; citations: Hit[]; sources: Hit[] }
export type Box = [number, number, number, number]
export type Picture = {
  image_id: string; placement_id: string; bounding_box: Box; raw_text: string
  ocr_confidence: number | null; needs_ocr_review: boolean; order: number
}
export type Page = {
  text: string; width: number; height: number; source_width: number; source_height: number; rotation: number
  images: Picture[]; needs_ocr_review: boolean; corrections: Record<string, string>
  text_blocks?: { text: string }[]; ocr_blocks?: { bounding_box: Box; text: string; placement_ids: string[] }[]
}
export type Preferences = {
  chat: string; model: string; embedding: string; embedModel: string; dimensions: number; language: string
}
export type Startup = {
  ready: { ocr: boolean; ocr_languages: string[]; file_limit_mb: number; embeddings: boolean; generation: boolean }
  settings: { preferences: Preferences; saved: string[]; location: string; theme: string }
}
type Scope = { project: number }
type Source = Scope & { asset: number; page: number }
type Actions = {
  ready: [object, Startup["ready"]]; projects: [object, { projects: Project[] }]
  create: [{ name: string }, Project]; rename: [Scope & { name: string }, Project]
  documents: [Scope, { documents: Document[]; requires_rebuild: boolean }]
  deleteProject: [Scope, { pending: boolean } | null]; deleteFile: [Scope & { asset: number }, { pending: boolean } | null]
  cleanup: [object, unknown]; search: [Scope & { text: string; offset: number }, { results: Hit[] }]
  ask: [Scope & { text: string }, Answer]; rebuild: [Scope, unknown]
  process: [Scope & { file: string }, Job]; job: [Scope & { id: string; cancel: boolean }, Job]
  page: [Source, Page]; equation: [Source & { placement: string; corrected: string }, { text: string }]
}
export function study<K extends keyof Actions>(action: K, args: Actions[K][0]) {
  return invoke<Actions[K][1]>("study", { operation: { action, ...args } })
}
export const active = (doc: Document) => ["queued", "processing", "indexing"].includes(doc.job?.status ?? "")
export const readable = (doc: Document) => doc.processed && doc.page_count > 0
