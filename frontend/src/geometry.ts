import type { Box, Page } from "./api"

export function position(page: Pick<Page, "source_width" | "source_height" | "width" | "height" | "rotation">, box: Box) {
  const [x, y, right, bottom] = box
  const w = right - x, h = bottom - y
  const bounds = ({
    90: [page.source_height - bottom, x, h, w],
    180: [page.source_width - right, page.source_height - bottom, w, h],
    270: [y, page.source_width - right, h, w],
  } as Record<number, number[]>)[page.rotation] ?? [x, y, w, h]
  const [left, top, width, height] = bounds
  return { left: left / page.width * 100 + "%", top: top / page.height * 100 + "%",
    width: width / page.width * 100 + "%", height: height / page.height * 100 + "%" }
}
