import type { Box, Graph, Level, LevelLock, NodeRef, Relation, Selection } from "./types";

export const FILE_BOX_PX = 70;
export const DOT_REGION_PX = 180;

export function intersects(a: Box, b: Box): boolean {
  return a[0] < b[0] + b[2] && a[0] + a[2] > b[0] && a[1] < b[1] + b[3] && a[1] + a[3] > b[1];
}

export function visibleFiles(graph: Graph, view: Box, scale: number, lock: LevelLock | null) {
  const dotFiles: number[] = [], boxFiles: number[] = [];
  graph.files.forEach((f, i) => {
    if (!intersects(f.box, view)) return;
    if (lock) {
      if (lock.level === 1) dotFiles.push(i);
      else if (lock.level === 2) boxFiles.push(i);
      return;
    }
    const r = graph.regions[f.region];
    const leafWidth = r.parent === null ? f.box[2] * 2.5 : r.box[2];
    if (f.box[2] * scale >= FILE_BOX_PX) boxFiles.push(i);
    else if (leafWidth * scale >= DOT_REGION_PX) dotFiles.push(i);
  });
  const level: Level = lock?.level ?? (boxFiles.length ? 2 : dotFiles.length ? 1 : 0);
  return { dotFiles, boxFiles, level };
}

export function refAtLevel(ref: NodeRef, level: Level): boolean {
  return ref.t === (["region", "file", "symbol"] as const)[level];
}

export function regionAtPoint(graph: Graph, point: number[]): number | null {
  let hit: number | null = null;
  graph.regions.forEach((r, i) => {
    const [x, y, w, h] = r.box;
    if (r.depth > 0 && point[0] >= x && point[0] <= x + w && point[1] >= y && point[1] <= y + h
        && (hit === null || r.depth > graph.regions[hit].depth)) hit = i;
  });
  return hit;
}

export interface PlacedFileLabel {
  i: number;
  box: boolean;
  inside: boolean;
  text: string;
  size: number;
  pos: [number, number];
  offset: [number, number];
  rect: [number, number, number, number];
}

export function textWidthApprox(s: string, size: number): number {
  let w = 0;
  for (const ch of s) w += ch.charCodeAt(0) > 255 ? size : size * 0.6;
  return w;
}

/**
 * Greedy screen-space placement for file labels at L1 and L2 (including L2 level-lock zoom-out).
 * Always checks the true rendered pixel width (never `boxWidth - 10`, which goes negative when zoomed out and
 * previously disabled collision filtering so hundreds of filenames piled into a solid white sheet).
 */
export function placeFileLabels(
  graph: Graph,
  view: Box,
  scale: number,
  labelScale: number,
  boxFiles: number[],
  dotFiles: number[],
  leafPx: number[],
  levelLock: LevelLock | null,
  activeFile: number | null,
  fits: (r: [number, number, number, number]) => boolean,
): PlacedFileLabel[] {
  const toScreen = (x: number, y: number): [number, number] => [(x - view[0]) * scale, (y - view[1]) * scale];
  const baseName = (p: string) => p.slice(p.lastIndexOf("/") + 1);
  const byImportance = (a: number, b: number) =>
    (a === activeFile ? -1 : b === activeFile ? 1 : 0)
    || Number(!!graph.files[b].entry) - Number(!!graph.files[a].entry)
    || (graph.files[b].rank ?? 0) - (graph.files[a].rank ?? 0);

  const candidates = [
    ...boxFiles.slice().sort(byImportance).map((i) => ({ i, box: true })),
    ...dotFiles.filter((i) => levelLock || leafPx[i] * scale >= 260).sort(byImportance).map((i) => ({ i, box: false })),
  ];

  const out: PlacedFileLabel[] = [];
  for (const d of candidates) {
    const b = graph.files[d.i].box;
    const name = baseName(graph.files[d.i].id);
    if (!name) continue;
    if (d.box) {
      const bw = b[2] * scale, bh = b[3] * scale;
      if (bw >= 44 * labelScale && bh >= 16 * labelScale) {
        const fsize = 12 * labelScale;
        const room = bw - 12 * labelScale;
        let text = name;
        while (text.length > 3 && textWidthApprox(text, fsize) > room) text = text.slice(0, -2) + "…";
        const tw = textWidthApprox(text, fsize);
        if (tw > room) continue;
        const [sx, sy] = toScreen(b[0], b[1]);
        const rect: [number, number, number, number] = [sx + 4 * labelScale, sy + 2 * labelScale, tw + 8 * labelScale, fsize + 6 * labelScale];
        if (fits(rect)) out.push({ i: d.i, box: true, inside: true, text, size: fsize, pos: [b[0], b[1]], offset: [6 * labelScale, 4 * labelScale], rect });
      } else if (d.i === activeFile || bw >= 4) {
        // Zoomed-out L2 lock: file box is too small to hold an interior header, so place only non-overlapping landmarks.
        const fsize = 11 * labelScale;
        const tw = textWidthApprox(name, fsize);
        const cx = b[0] + b[2] / 2, cy = b[1] + b[3] / 2;
        const [sx, sy] = toScreen(cx, cy);
        const padX = 8 * labelScale, padY = 4 * labelScale;
        const rect: [number, number, number, number] = [sx - tw / 2 - padX, sy - fsize / 2 - padY, tw + 2 * padX, fsize + 2 * padY];
        if (fits(rect)) out.push({ i: d.i, box: true, inside: false, text: name, size: fsize, pos: [cx, cy], offset: [0, 0], rect });
      }
      continue;
    }
    const fsize = 11 * labelScale;
    const tw = textWidthApprox(name, fsize);
    const cx = b[0] + b[2] / 2, cy = b[1] + b[3] / 2;
    const [sx, sy] = toScreen(cx, cy);
    const rect: [number, number, number, number] = [sx - tw / 2 - 4 * labelScale, sy + 6 * labelScale, tw + 8 * labelScale, 14 * labelScale];
    if (fits(rect)) out.push({ i: d.i, box: false, inside: false, text: name, size: fsize, pos: [cx, cy], offset: [0, 8 * labelScale], rect });
  }
  return out;
}

export function focusedRegionEdges(graph: Graph, visible: Set<number>, active: number | null) {
  const edges = graph.region_edges.filter(([a, b]) => graph.regions[a].parent === graph.regions[b].parent
    && (active === null ? visible.has(a) && visible.has(b) : a === active || b === active))
    .sort((a, b) => b[2] - a[2]);
  return active === null ? edges.slice(0, 40) : edges;
}

export function relationTouchesNode(rel: Relation, active: Selection): boolean {
  if (!active) return true;
  const hit = (r: NodeRef): boolean =>
    active.type === "region" ? r.t === "region" && r.i === active.index
    : active.type === "file" ? (r.t === "file" && r.i === active.index) || (r.t === "symbol" && r.file === active.index)
    : r.t === "symbol" && (r.id === active.id || r.id.startsWith(active.id + "."));
  return hit(rel.src) || hit(rel.dst);
}
