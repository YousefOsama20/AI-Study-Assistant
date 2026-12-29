import test from "node:test"
import assert from "node:assert/strict"
import { position } from "../src/geometry.ts"

test("word boxes stay aligned when the page rotates", () => {
  const source = { source_width: 300, source_height: 600 }
  const box = [10, 20, 40, 60]
  for (const [rotation, x, y, w, h] of [[0,10,20,30,40], [90,540,10,40,30], [180,260,540,30,40], [270,20,260,40,30]]) {
    const width = rotation % 180 ? 600 : 300
    const height = 900 - width
    const bounds = position({ ...source, width, height, rotation }, box)
    assert.deepEqual(Object.values(bounds).map((value, i) => Math.round(parseFloat(value) * (i % 2 ? height : width) / 100)), [x,y,w,h])
  }
})
