import type {
  Box, CodeCalloutBlock, CodeNoiseSkip, CodeSpotlight, CodeUnitEvidence, Explainer, Graph, IoBox, IoRow, Selection, UnitStep,
} from "./types";

const KIND_ORDER: Record<string, number> = { blueprint: 0, decision: 1, drilldown: 2 };

export function sortedExplainers(cards: Explainer[] | undefined): Explainer[] {
  if (!cards?.length) return [];
  return [...cards].sort((a, b) => (KIND_ORDER[a.kind ?? ""] ?? 3) - (KIND_ORDER[b.kind ?? ""] ?? 3) || a.id.localeCompare(b.id));
}

/**
 * Cards that explain the selected node. A file also gets the cards on its symbols; a symbol gets the cards on itself,
 * on its members and on the class or function that encloses it.
 */
export function explainersFor(graph: Pick<Graph, "regions" | "files" | "explainers">, sel: Selection): Explainer[] {
  const cards = graph.explainers ?? [];
  if (!sel || !cards.length) return [];
  let match: (anchor: string) => boolean;
  if (sel.type === "region") {
    const id = graph.regions[sel.index].id;
    match = (a) => a === id;
  } else if (sel.type === "file") {
    const id = graph.files[sel.index].id;
    match = (a) => a === id || a.startsWith(id + "#");
  } else {
    match = (a) => a === sel.id || a.startsWith(sel.id + ".") || sel.id.startsWith(a + ".");
  }
  return cards.filter((c) => c.anchors.some(match) || (c.step_targets ?? []).some(match));
}

/** The selection for an anchor or an `atlas://` target: `region:<id>`, a file path or a symbol id `path#Qual.name`. */
export function selectionForId(graph: Pick<Graph, "regions" | "files">, id: string): Selection {
  if (id.startsWith("region:")) {
    const index = graph.regions.findIndex((r) => r.id === id);
    return index < 0 ? null : { type: "region", index };
  }
  const path = id.split("#")[0];
  const file = graph.files.findIndex((f) => f.id === path);
  if (file < 0) return null;
  return id.includes("#") ? { type: "symbol", id, file } : { type: "file", index: file };
}

export interface SpinePin {
  card: Explainer;
  order: number;
  badge: string;
  box: Box;
  pos: [number, number];
  file: number | null;
  region: number | null;
}

export interface SpineOverlay {
  hasSpine: boolean;
  files: Set<number>;
  regions: Set<number>;
  pins: SpinePin[];
}

function shortPinTitle(title: string, order: number, kind?: string): string {
  const cleaned = title
    .replace(/^(?:★\s*)?\d+\s*[.、:：｜|-]\s*/, "")
    .replace(/^(?:亮点\s*\d+\s*[:：｜|-]\s*|全景(?:主骨架)?\s*[:：｜|-]\s*)/, "")
    .trim();
  const clip = cleaned.length > 12 ? cleaned.slice(0, 11) + "…" : cleaned;
  if (kind === "blueprint" || order === 0) return `0 · ${clip || "主骨架"}`;
  return `★ ${order} · ${clip}`;
}

/** Compute core spine files, regions, and on-map episode pins from explainers and architecture tours. */
export function buildSpineOverlay(graph: Pick<Graph, "regions" | "files" | "tours" | "explainers">): SpineOverlay {
  const files = new Set<number>();
  const regions = new Set<number>();
  const fIdx = new Map(graph.files.map((f, i) => [f.id, i]));
  const rIdx = new Map(graph.regions.map((r, i) => [r.id, i]));

  const markRegionAncestors = (ri: number | undefined) => {
    let cur = ri;
    while (cur !== undefined && cur !== null && cur >= 0 && !regions.has(cur)) {
      regions.add(cur);
      const p = graph.regions[cur]?.parent;
      cur = p === null ? undefined : p;
    }
  };

  const addRef = (raw: string) => {
    if (!raw) return;
    if (raw.startsWith("region:")) {
      const ri = rIdx.get(raw);
      if (ri !== undefined) markRegionAncestors(ri);
      return;
    }
    const fi = fIdx.get(raw.split("#")[0]);
    if (fi !== undefined) {
      files.add(fi);
      markRegionAncestors(graph.files[fi].region);
    }
  };

  const cards = sortedExplainers(graph.explainers);
  for (const c of cards) {
    for (const a of c.anchors) addRef(a);
    for (const t of c.step_targets ?? []) addRef(t);
  }
  for (const tr of graph.tours ?? []) {
    if (tr.mode === "architecture" || !cards.length) {
      for (const st of tr.steps) addRef(st.at);
    }
  }

  const slotUsed = new Map<string, number>();
  const pins: SpinePin[] = [];
  let decIdx = 0;
  for (const c of cards) {
    const order = c.kind === "blueprint" ? 0 : ++decIdx;
    const allRefs = [...(c.step_targets ?? []), ...c.anchors];
    let targetFile: number | null = null;
    let targetRegion: number | null = null;
    for (const ref of allRefs) {
      if (!ref.startsWith("region:")) {
        const fi = fIdx.get(ref.split("#")[0]);
        if (fi !== undefined) { targetFile = fi; break; }
      }
    }
    if (targetFile === null) {
      for (const ref of c.anchors) {
        if (ref.startsWith("region:")) {
          const ri = rIdx.get(ref);
          if (ri !== undefined) { targetRegion = ri; break; }
        }
      }
    }
    const box = targetFile !== null ? graph.files[targetFile].box
      : targetRegion !== null ? graph.regions[targetRegion].box : null;
    if (!box) continue;
    const key = targetFile !== null ? `f:${targetFile}` : `r:${targetRegion}`;
    const stack = slotUsed.get(key) ?? 0;
    slotUsed.set(key, stack + 1);
    const pos: [number, number] = [
      box[0] + box[2] * 0.5,
      box[1] + Math.min(box[3] * 0.25, 18) + stack * 16,
    ];
    pins.push({
      card: c,
      order,
      badge: shortPinTitle(c.title, order, c.kind),
      box,
      pos,
      file: targetFile,
      region: targetRegion ?? (targetFile !== null ? graph.files[targetFile].region : null),
    });
  }

  return { hasSpine: files.size > 0 || pins.length > 0, files, regions, pins };
}

function parseCodeSpotlight(raw: unknown): CodeSpotlight | null {
  if (!raw || typeof raw !== "object") return null;
  const r = raw as Record<string, unknown>;
  if (typeof r.target !== "string" || !r.target.trim() || r.target.length > 400) return null;
  const out: CodeSpotlight = { target: r.target.trim() };
  if (Array.isArray(r.ranges)) {
    const valid: [number, number][] = [];
    for (const pair of r.ranges) {
      if (Array.isArray(pair) && pair.length === 2 && typeof pair[0] === "number" && typeof pair[1] === "number"
          && Number.isFinite(pair[0]) && Number.isFinite(pair[1]) && pair[0] >= 1 && pair[1] >= pair[0]) {
        valid.push([Math.round(pair[0]), Math.round(pair[1])]);
      }
    }
    if (valid.length) out.ranges = valid.slice(0, 8);
  }
  if (Array.isArray(r.blocks)) {
    const blocks: CodeCalloutBlock[] = [];
    for (const b of r.blocks) {
      if (!b || typeof b !== "object") continue;
      const bo = b as Record<string, unknown>;
      if (typeof bo.line === "number" && typeof bo.end === "number" && typeof bo.body === "string"
          && Number.isFinite(bo.line) && Number.isFinite(bo.end) && bo.line >= 1 && bo.end >= bo.line && bo.body.trim()) {
        const entry: CodeCalloutBlock = {
          line: Math.round(bo.line),
          end: Math.round(bo.end),
          body: bo.body.trim().slice(0, 360),
        };
        if (typeof bo.label === "string" && bo.label.trim()) entry.label = bo.label.trim().slice(0, 120);
        blocks.push(entry);
      }
    }
    if (blocks.length) out.blocks = blocks.slice(0, 6);
  }
  if (Array.isArray(r.skips)) {
    const skips: CodeNoiseSkip[] = [];
    for (const sk of r.skips) {
      if (!sk || typeof sk !== "object") continue;
      const so = sk as Record<string, unknown>;
      if (typeof so.from === "number" && typeof so.to === "number" && typeof so.reason === "string"
          && Number.isFinite(so.from) && Number.isFinite(so.to) && so.from >= 1 && so.to >= so.from && so.reason.trim()) {
        skips.push({ from: Math.round(so.from), to: Math.round(so.to), reason: so.reason.trim().slice(0, 160) });
      }
    }
    if (skips.length) out.skips = skips.slice(0, 10);
  }
  if (Array.isArray(r.units)) {
    const units: CodeUnitEvidence[] = [];
    for (const u of r.units) {
      if (!u || typeof u !== "object") continue;
      const uo = u as Record<string, unknown>;
      if (typeof uo.target !== "string" || !uo.target.trim() || uo.target.length > 300) continue;
      const entry: CodeUnitEvidence = { target: uo.target.trim() };
      if (typeof uo.role === "string" && uo.role.trim()) entry.role = uo.role.trim().slice(0, 140);
      for (const key of ["call", "gist"] as const) {
        const v = uo[key];
        if (typeof v === "string" && v.trim()) entry[key] = v.trim().slice(0, key === "call" ? 180 : 140);
      }
      for (const key of ["in", "out"] as const) {
        const v = uo[key];
        if (typeof v === "string" && v.trim()) entry[key] = v.trim().slice(0, 320);
        else if (Array.isArray(v)) {
          const boxes = parseIoBoxes(v);
          if (boxes.length) entry[key] = boxes;
        }
      }
      if (Array.isArray(uo.steps)) {
        const steps = parseUnitSteps(uo.steps);
        if (steps.length) entry.steps = steps;
      }
      if (Array.isArray(uo.focus_line) && uo.focus_line.length === 2
          && typeof uo.focus_line[0] === "number" && typeof uo.focus_line[1] === "number"
          && Number.isFinite(uo.focus_line[0]) && Number.isFinite(uo.focus_line[1])
          && uo.focus_line[0] >= 1 && uo.focus_line[1] >= uo.focus_line[0]) {
        entry.focus_line = [Math.round(uo.focus_line[0]), Math.round(uo.focus_line[1])];
      }
      units.push(entry);
    }
    if (units.length) out.units = units.slice(0, 4);
  }
  if (typeof r.note === "string" && r.note.trim()) out.note = r.note.trim().slice(0, 300);
  return out;
}

const str = (v: unknown, limit: number): string => (typeof v === "string" ? v.trim().slice(0, limit) : "");
const lineRange = (v: unknown): [number, number] | undefined =>
  Array.isArray(v) && v.length === 2 && v.every((x) => typeof x === "number" && Number.isFinite(x)) && v[0] >= 1 && v[1] >= v[0]
    ? [Math.round(v[0]), Math.round(v[1])] : undefined;

function parseIoRows(raw: unknown, maxRows: number): IoRow[] {
  const rows: IoRow[] = [];
  for (const r of Array.isArray(raw) ? raw.slice(0, maxRows) : []) {
    if (!r || typeof r !== "object") continue;
    const ro = r as Record<string, unknown>;
    const k = str(ro.k, 40);
    if (!k) continue;
    const row: IoRow = { k, v: str(ro.v, 180) };
    const sub = Array.isArray(ro.sub)
      ? ro.sub.filter((x): x is [string, string] => Array.isArray(x) && x.length === 2 && typeof x[0] === "string" && typeof x[1] === "string")
        .slice(0, 12).map(([a, b]) => [a.slice(0, 40), b.slice(0, 180)] as [string, string])
      : [];
    if (sub.length) row.sub = sub;
    if (typeof ro.n === "number" && Number.isFinite(ro.n)) row.n = Math.round(ro.n);
    if (ro.mark === true) row.mark = true;
    if (ro.schema === true) row.schema = true;
    rows.push(row);
  }
  return rows;
}

function parseIoBoxes(raw: unknown[]): IoBox[] {
  const boxes: IoBox[] = [];
  for (const b of raw.slice(0, 3)) {
    if (!b || typeof b !== "object") continue;
    const bo = b as Record<string, unknown>;
    const v = str(bo.var, 60);
    if (!v) continue;
    const box: IoBox = { var: v, rows: parseIoRows(bo.rows, 8) };
    const type = str(bo.type, 60);
    if (type) box.type = type;
    const typeTarget = str(bo.type_target, 300);
    if (typeTarget) box.type_target = typeTarget;
    const more = parseIoRows(bo.more, 24);
    if (more.length) box.more = more;
    boxes.push(box);
  }
  return boxes;
}

function parseUnitSteps(raw: unknown[]): UnitStep[] {
  const steps: UnitStep[] = [];
  for (const s of raw.slice(0, 4)) {
    if (!s || typeof s !== "object") continue;
    const so = s as Record<string, unknown>;
    const text = str(so.text, 60);
    if (!text) continue;
    const step: UnitStep = { text };
    const target = str(so.target, 300);
    if (target) step.target = target;
    const lines = lineRange(so.lines);
    if (lines) step.lines = lines;
    for (const key of ["reads", "writes"] as const) {
      const names = Array.isArray(so[key]) ? (so[key] as unknown[]).map((n) => str(n, 40)).filter(Boolean).slice(0, 8) : [];
      if (names.length) step[key] = names;
    }
    steps.push(step);
  }
  return steps;
}

/** Messages a card may send; anything else is ignored. */
export type CardMessage =
  | { type: "atlas:ready"; kit: number }
  | { type: "atlas:height"; height: number }
  | { type: "atlas:open"; target: string }
  | { type: "atlas:cinema"; action: "enter" | "exit" }
  | { type: "atlas:nav-card"; id: string }
  | { type: "atlas:playback"; available: boolean; frames: number }
  | { type: "atlas:step"; step: number; total: number; title: string; code: CodeSpotlight | null };

export function parseCardMessage(data: unknown): CardMessage | null {
  if (!data || typeof data !== "object") return null;
  const d = data as Record<string, unknown>;
  if (d.type === "atlas:ready" && typeof d.kit === "number") return { type: d.type, kit: d.kit };
  if (d.type === "atlas:height" && typeof d.height === "number" && Number.isFinite(d.height))
    return { type: d.type, height: Math.max(0, Math.min(20000, Math.round(d.height))) };
  if (d.type === "atlas:open" && typeof d.target === "string" && d.target.length < 400) return { type: d.type, target: d.target };
  if (d.type === "atlas:cinema" && (d.action === "enter" || d.action === "exit")) return { type: d.type, action: d.action };
  if (d.type === "atlas:nav-card" && typeof d.id === "string" && d.id.trim() && d.id.length < 120)
    return { type: d.type, id: d.id.trim() };
  if (d.type === "atlas:playback" && typeof d.available === "boolean" && typeof d.frames === "number")
    return { type: d.type, available: d.available, frames: Math.max(0, Math.round(d.frames)) };
  if (d.type === "atlas:step" && typeof d.step === "number" && typeof d.total === "number"
      && Number.isFinite(d.step) && Number.isFinite(d.total)) {
    return {
      type: "atlas:step",
      step: Math.max(0, Math.round(d.step)),
      total: Math.max(1, Math.round(d.total)),
      title: typeof d.title === "string" ? d.title.slice(0, 200) : "",
      code: parseCodeSpotlight(d.code),
    };
  }
  return null;
}
