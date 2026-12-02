import { useEffect, useMemo, useState } from "react";
import DeckGL from "@deck.gl/react";
import { LinearInterpolator, OrthographicView } from "@deck.gl/core";
import { PathLayer, PolygonLayer, ScatterplotLayer, TextLayer } from "@deck.gl/layers";
import type { Box, Chunk, Explainer, Graph, Level, LevelLock, NodeRef, Region, Relation, Selection, SymbolNode, SymEdge, Tour } from "./types";
import { DARK_INK, EDGE_COLOR, INK as LIGHT_INK, ROLE_COLOR, rgba, type RGBA } from "./palette";
import { focusedRegionEdges, intersects, placeFileLabels, refAtLevel, regionAtPoint, relationTouchesNode, textWidthApprox, visibleFiles } from "./visibility";
import { MAP_FONT } from "./mapFont";
import { symbolName } from "./symbolName";
import { bundledFilePath } from "./bundledPath";
import type { SpineOverlay, SpinePin } from "./explainerLinks";

// Semantic zoom thresholds, in screen pixels.
const SYMBOL_PX = 10;
const SYMBOL_LABEL_PX = 84;
const REGION_LABEL_PX = 70;
const FONT = "Inter, 'Segoe UI', 'Noto Sans SC', 'Microsoft YaHei', 'PingFang SC', system-ui, sans-serif";

export interface ViewState {
  target: [number, number, number];
  zoom: number;
  transitionDuration?: number;
  transitionInterpolator?: LinearInterpolator;
}

export interface Insets { top?: number; right?: number; bottom?: number; left?: number }

/** Fit `box` into the part of the screen not covered by overlays (`insets`, in pixels). */
export function fitView(box: Box, size: { w: number; h: number }, fraction = 0.9, insets: Insets = {}): ViewState {
  const { top = 0, right = 0, bottom = 0, left = 0 } = insets;
  const aw = Math.max(120, size.w - left - right), ah = Math.max(120, size.h - top - bottom);
  const scale = Math.min(aw / box[2], ah / box[3]) * fraction;
  const dx = (left + aw / 2 - size.w / 2) / scale, dy = (top + ah / 2 - size.h / 2) / scale;
  return {
    target: [box[0] + box[2] / 2 - dx, box[1] + box[3] / 2 - dy, 0], zoom: Math.log2(scale),
    transitionDuration: 520, transitionInterpolator: new LinearInterpolator(["target", "zoom"]),
  };
}

type Hover =
  | { type: "region"; index: number }
  | { type: "file"; index: number }
  | { type: "symbol"; id: string; file: number }
  | null;

interface Props {
  graph: Graph;
  chunks: Map<number, Chunk>;
  requestChunks: (ids: number[]) => void;
  viewState: ViewState;
  setViewState: (vs: ViewState) => void;
  size: { w: number; h: number };
  selection: Selection;
  select: (s: Selection) => void;
  onLevel: (level: Level) => void;
  levelLock: LevelLock | null;
  tour: { tour: Tour; step: number } | null;
  dark: boolean;
  spine?: SpineOverlay;
  spineOnly?: boolean;
  activeCardId?: string | null;
  openCard?: (card: Explainer) => void;
}

function sameHover(a: Hover, b: Hover): boolean {
  if (a === b) return true;
  if (!a || !b || a.type !== b.type) return false;
  if (a.type === "region" && b.type === "region") return a.index === b.index;
  if (a.type === "file" && b.type === "file") return a.index === b.index;
  if (a.type === "symbol" && b.type === "symbol") return a.id === b.id && a.file === b.file;
  return false;
}

const center = (b: Box): [number, number] => [b[0] + b[2] / 2, b[1] + b[3] / 2];
const rect = (b: Box) => [[b[0], b[1]], [b[0] + b[2], b[1]], [b[0] + b[2], b[1] + b[3]], [b[0], b[1] + b[3]]];
const KIND_MARK: Record<string, string> = { class: "◆ ", interface: "◇ ", function: "ƒ ", method: "ƒ ", type: "τ ",
  enum: "ε ", section: "§ ", table: "▦ ", module_scope: "▷ " };
const SYMBOL_FILL: Record<string, string> = { class: "#f1f0eb", interface: "#f1f0eb", namespace: "#f1f0eb",
  section: "#f6f5f1", function: "#ffffff", method: "#ffffff", module_scope: "#edf3f8" };

function curve(a: [number, number], b: [number, number], bend = 0.18): [number, number][] {
  const mx = (a[0] + b[0]) / 2, my = (a[1] + b[1]) / 2;
  const dx = b[0] - a[0], dy = b[1] - a[1];
  const c: [number, number] = [mx - dy * bend, my + dx * bend];
  const pts: [number, number][] = [];
  for (let i = 0; i <= 14; i++) {
    const t = i / 14, u = 1 - t;
    pts.push([u * u * a[0] + 2 * u * t * c[0] + t * t * b[0], u * u * a[1] + 2 * u * t * c[1] + t * t * b[1]]);
  }
  return pts;
}

export default function MapView(p: Props) {
  const INK = p.dark ? DARK_INK : LIGHT_INK;
  const RELATION_INK = INK.primary;
  const { graph, chunks, viewState: vs, size, selection } = p;
  const [hover, setHover] = useState<Hover>(null);
  const updateHover = (next: Hover) => setHover((prev) => (sameHover(prev, next) ? prev : next));
  const xray = Boolean(p.spineOnly && p.spine?.hasSpine);
  const spineFiles = p.spine?.files;
  const spineRegions = p.spine?.regions;

  const symbolsByFile = useMemo(() => {
    const m = new Map<number, SymbolNode[]>();
    const byId = new Map<string, SymbolNode>();
    for (const c of chunks.values())
      for (const s of c.symbols) {
        if (byId.has(s.id)) continue;
        byId.set(s.id, s);
        (m.get(s.file) ?? m.set(s.file, []).get(s.file)!).push(s);
      }
    return { m, byId };
  }, [chunks]);

  const fileIndex = useMemo(() => new Map(graph.files.map((f, i) => [f.id, i])), [graph]);
  const leafPx = useMemo(() => graph.files.map((f) => {
    const r = graph.regions[f.region];
    return r.parent === null ? f.box[2] * 2.5 : r.box[2];
  }), [graph]);
  const rankedFileEdges = useMemo(() => graph.file_edges.slice().sort((x, y) => y[2] - x[2]), [graph]);
  const fileEdges = useMemo(() => {
    const m = new Map<number, [number, number, number, string[]][]>();
    const at = (i: number) => m.get(i) ?? m.set(i, []).get(i)!;
    for (const e of graph.file_edges) {
      at(e[0]).push(e);
      if (e[1] !== e[0]) at(e[1]).push(e);
    }
    return m;
  }, [graph]);

  const scale = 2 ** vs.zoom;
  const [cx, cy] = vs.target;
  const hw = size.w / 2 / scale, hh = size.h / 2 / scale;
  const view: Box = [cx - hw, cy - hh, 2 * hw, 2 * hh];
  const inView = (b: Box) => intersects(b, view);
  const labelScale = p.levelLock ? Math.max(0.75, Math.min(3, 2 ** ((vs.zoom - p.levelLock.zoom) / 2))) : 1;

  const frame = useMemo(() => visibleFiles(graph, view, scale, p.levelLock), [graph, vs, size, p.levelLock]);

  useEffect(() => { p.onLevel(frame.level); }, [frame.level]);
  useEffect(() => {
    const need = [...new Set(frame.boxFiles.map((i) => graph.files[i].chunk))].filter((c) => !chunks.has(c));
    if (need.length) p.requestChunks(need);
  }, [frame.boxFiles, chunks]);

  const atLevel = (s: Hover | Selection) => s && (frame.level === 0 ? s.type === "region" : s.type === "file" || s.type === "symbol");
  const active = p.levelLock?.level === 0 && selection?.type === "region" ? selection
    : (atLevel(hover) ? hover : null) ?? (atLevel(selection) ? selection : null);
  const activeRegion = frame.level === 0 && active?.type === "region" ? active.index : null;
  const activeFile = active?.type === "file" ? active.index : active?.type === "symbol" ? active.file : null;

  const layers = useMemo(() => {
    const L: any[] = [];
    const { dotFiles, boxFiles, level } = frame;
    const expanded = new Set(boxFiles);
    const pos = (id: string): [number, number] | null => {
      const s = symbolsByFile.byId.get(id);
      return s && expanded.has(s.file) && s.box[2] * scale >= SYMBOL_PX ? center(s.box) : null;
    };

    // --- regions --------------------------------------------------------------------------------
    const regions = graph.regions.map((r, i) => ({ r, i })).filter(({ r }) => r.depth > 0 && inView(r.box) && r.box[2] * scale >= 6);
    const fillAlpha = level === 0 ? 30 : level === 1 ? 18 : 8;
    L.push(new PolygonLayer({
      id: "regions", data: regions, pickable: true, stroked: true, filled: true,
      getPolygon: (d: any) => rect(d.r.box),
      getFillColor: (d: any) => {
        const isSpine = !xray || spineRegions?.has(d.i);
        return rgba(ROLE_COLOR[d.r.role as keyof typeof ROLE_COLOR], isSpine ? fillAlpha : Math.max(4, Math.round(fillAlpha * 0.25)));
      },
      getLineColor: (d: any) => {
        if ((selection?.type === "region" && selection.index === d.i) || (hover?.type === "region" && hover.index === d.i)) {
          return rgba(INK.primary);
        }
        const isSpine = !xray || spineRegions?.has(d.i);
        return rgba(ROLE_COLOR[d.r.role as keyof typeof ROLE_COLOR], isSpine ? (d.r.depth === 1 ? 210 : 140) : 36);
      },
      getLineWidth: (d: any) => (selection?.type === "region" && selection.index === d.i ? 2.5 : d.r.depth === 1 ? 1.5 : 1),
      lineWidthUnits: "pixels",
      updateTriggers: { getFillColor: [fillAlpha, xray], getLineColor: [selection, hover, xray], getLineWidth: selection },
    }));

    // --- region edges (L0) -----------------------------------------------------------------------
    const focus = new Set(regions.filter(({ r }) => r.box[2] * scale >= REGION_LABEL_PX).map((d) => d.i));
    if (level === 0 && !p.tour) {
      const redges = focusedRegionEdges(graph, focus, activeRegion)
        .map(([a, b, w]) => ({
          a, b, path: curve(center(graph.regions[a].box), center(graph.regions[b].box)), w,
          spine: !xray || (spineRegions?.has(a) && spineRegions?.has(b)),
        }));
      L.push(new PathLayer({
        id: "region-edges", data: redges, getPath: (d: any) => d.path, widthUnits: "pixels",
        getWidth: (d: any) => (d.spine ? 1.1 : 0.6) + Math.log2(1 + d.w) * 0.55,
        getColor: (d: any) => rgba(INK.secondary, activeRegion !== null ? 210 : d.spine ? 115 : 22),
        capRounded: true,
        updateTriggers: { getWidth: xray, getColor: [activeRegion, xray] },
      }));
    }

    const refBox = (r: NodeRef): Box | null => {
      if (r.t === "region") return graph.regions[r.i].box;
      if (r.t === "file") return graph.files[r.i].box;
      const s = symbolsByFile.byId.get(r.id);
      return s && expanded.has(s.file) ? s.box : null;
    };
    const readable = (r: NodeRef, b: Box) => r.t === "region"
      ? b[2] * scale >= 40 : r.t === "file" ? dotFiles.includes(r.i) : b[2] * scale >= SYMBOL_PX;
    const rels = graph.relations.map((rel) => {
      if (p.tour || !refAtLevel(rel.src, level) || !refAtLevel(rel.dst, level) || !relationTouchesNode(rel, active)) return null;
      const a = refBox(rel.src), b = refBox(rel.dst);
      if (!a || !b || (activeRegion === null && (!readable(rel.src, a) || !readable(rel.dst, b))) || (!inView(a) && !inView(b))) return null;
      const path = curve(center(a), center(b), 0.12);
      return { rel, path, mid: path[7], end: path[path.length - 1] };
    }).filter(Boolean) as { rel: Relation; path: [number, number][]; mid: [number, number]; end: [number, number] }[];
    L.push(new PathLayer({
      id: "relations", data: rels, pickable: true, getPath: (d: any) => d.path, widthUnits: "pixels",
      getWidth: 2.2, getColor: (d: any) => rgba(RELATION_INK, d.rel.stale ? 90 : 210), capRounded: true,
    }));
    L.push(new ScatterplotLayer({
      id: "relation-ends", data: rels, getPosition: (d: any) => d.end, getFillColor: rgba(RELATION_INK, 210),
      getRadius: 3.2, radiusUnits: "pixels",
    }));

    // --- file boxes and symbols (L2) ------------------------------------------------------------
    const drawnBoxFiles = boxFiles.filter((i) => i === activeFile || graph.files[i].box[2] * scale >= 2);
    L.push(new PolygonLayer({
      id: "file-boxes", data: drawnBoxFiles, pickable: true, stroked: true, filled: true,
      getPolygon: (i: number) => rect(graph.files[i].box),
      getFillColor: (i: number) => {
        const isFocus = activeFile === i || !xray || spineFiles?.has(i);
        return rgba(INK.box, isFocus ? 238 : 65);
      },
      getLineColor: (i: number) => {
        if (activeFile === i) return rgba("#e1251b", 255);
        const isSpine = !xray || spineFiles?.has(i);
        return rgba(isSpine ? INK.line : INK.muted, isSpine ? 220 : 55);
      },
      getLineWidth: (i: number) => (activeFile === i ? 2.5 : xray && spineFiles?.has(i) ? 1.6 : 1), lineWidthUnits: "pixels",
      updateTriggers: { getFillColor: [activeFile, xray, p.dark], getLineColor: [activeFile, xray, p.dark], getLineWidth: [activeFile, xray] },
    }));
    const syms: SymbolNode[] = [];
    for (const fi of boxFiles) for (const s of symbolsByFile.m.get(fi) ?? []) if (s.box[2] * scale >= SYMBOL_PX && inView(s.box)) syms.push(s);
    const activeSym = active?.type === "symbol" ? active.id : null;
    L.push(new PolygonLayer({
      id: "symbols", data: syms, pickable: true, stroked: true, filled: true,
      getPolygon: (s: SymbolNode) => rect(s.box),
      getFillColor: (s: SymbolNode) => {
        const isFocus = s.id === activeSym || s.file === activeFile || !xray || spineFiles?.has(s.file);
        return rgba(p.dark ? (s.kind === "module_scope" ? "#283748" : INK.box) : SYMBOL_FILL[s.kind] ?? "#f8f7f4", isFocus ? 255 : 65);
      },
      getLineColor: (s: SymbolNode) => (s.id === activeSym ? rgba("#e1251b", 255) : rgba(INK.line, !xray || s.file === activeFile || spineFiles?.has(s.file) ? 220 : 50)),
      getLineWidth: (s: SymbolNode) => (s.id === activeSym ? 2.5 : 1), lineWidthUnits: "pixels",
      updateTriggers: { getFillColor: [activeSym, activeFile, xray, p.dark], getLineColor: [activeSym, activeFile, xray], getLineWidth: activeSym },
    }));

    // --- symbol edges at L2; aggregated file edges at L1 -------------------------------------------
    const edgeData: { path: [number, number][]; color: RGBA; w: number; end: [number, number] }[] = [];
    if (p.tour) {
      // nothing
    } else if (level === 2 && activeFile !== null) {
      const seen = new Set<string>();
      for (const c of chunks.values())
        for (const e of c.edges as SymEdge[]) {
          const [src, dst, type] = e;
          const hit = active?.type === "symbol"
            ? src === active.id || src.startsWith(active.id + ".") || dst === active.id || dst.startsWith(active.id + ".")
            : fileIndex.get(src.split("#")[0]) === activeFile || fileIndex.get(dst.split("#")[0]) === activeFile;
          const key = src + "|" + dst + "|" + type;
          if (!hit || seen.has(key)) continue;
          seen.add(key);
          const a = pos(src), b = pos(dst);
          if (a && b && (a[0] !== b[0] || a[1] !== b[1]))
            edgeData.push({ path: curve(a, b), color: rgba(EDGE_COLOR[type] ?? INK.muted, 220), w: 1.6, end: b });
        }
    } else if (level === 1 && activeFile !== null) {
      const vis = new Set(dotFiles);
      for (const [a, b, w, types] of fileEdges.get(activeFile) ?? []) {
        if (!vis.has(a) || !vis.has(b)) continue;
        const pa = center(graph.files[a].box), pb = center(graph.files[b].box);
        const type = types.includes("calls") ? "calls" : types.includes("inherits") ? "inherits" : types[0];
        edgeData.push({ path: curve(pa, pb), color: rgba(EDGE_COLOR[type] ?? INK.muted, 200), w: 1 + Math.min(3, Math.log2(1 + w) * 0.5), end: pb });
      }
    } else if (level === 1) {
      const vis = new Set(dotFiles);
      const picked: [number, number, number, string[]][] = [];
      for (const e of rankedFileEdges) {
        if (!vis.has(e[0]) || !vis.has(e[1])) continue;
        picked.push(e);
        if (picked.length === 150) break;
      }
      picked.forEach(([a, b, w]) => {
        const pb = center(graph.files[b].box);
        const bothSpine = xray && spineFiles?.has(a) && spineFiles?.has(b);
        const alpha = !xray ? 70 : bothSpine ? 185 : 18;
        edgeData.push({
          path: bundledFilePath(graph.files[a].box, graph.files[b].box,
            graph.regions[graph.files[a].region].box, graph.regions[graph.files[b].region].box),
          color: rgba(bothSpine ? "#145da0" : INK.secondary, alpha),
          w: (bothSpine ? 1.4 : 0.8) + Math.min(2, Math.log2(1 + w) * 0.4),
          end: pb,
        });
      });
    }
    L.push(new PathLayer({
      id: "edges", data: edgeData, getPath: (d: any) => d.path, getColor: (d: any) => d.color,
      getWidth: (d: any) => d.w, widthUnits: "pixels", capRounded: true, jointRounded: true,
    }));
    L.push(new ScatterplotLayer({
      id: "edge-ends", data: edgeData, getPosition: (d: any) => d.end, getFillColor: (d: any) => d.color,
      getRadius: 2.6, radiusUnits: "pixels",
    }));

    // --- file dots (L1) -------------------------------------------------------------------------
    L.push(new ScatterplotLayer({
      id: "file-dots", data: dotFiles, pickable: true, stroked: true, filled: true,
      getPosition: (i: number) => center(graph.files[i].box),
      getRadius: (i: number) => {
        const boost = xray && spineFiles?.has(i) ? 1.3 : 1;
        return (2.5 + 6 * Math.sqrt(graph.files[i].rank)) * labelScale * boost;
      },
      radiusUnits: "pixels",
      getFillColor: (i: number) => {
        const k = graph.files[i].kind;
        const isSpine = activeFile === i || !xray || spineFiles?.has(i);
        return rgba(k === "source" ? INK.secondary : k === "test" ? INK.muted : "#b5b4ad", isSpine ? 240 : 45);
      },
      getLineColor: (i: number) => (activeFile === i ? rgba("#e1251b", 255) : (xray && spineFiles?.has(i)) || graph.files[i].entry ? rgba(INK.primary) : rgba(INK.surface, xray ? 60 : 255)),
      getLineWidth: (i: number) => (activeFile === i ? 3 : (xray && spineFiles?.has(i)) || graph.files[i].entry ? 2 : 1), lineWidthUnits: "pixels",
      radiusMinPixels: 2.5,
      updateTriggers: { getRadius: [labelScale, xray], getFillColor: [activeFile, xray, p.dark], getLineColor: [activeFile, xray], getLineWidth: [activeFile, xray] },
    }));

    // --- labels: greedy placement in screen space, most important first --------------------------
    const toScreen = (x: number, y: number): [number, number] => [(x - view[0]) * scale, (y - view[1]) * scale];
    const placed: [number, number, number, number][] = [];
    const fits = (r: [number, number, number, number]) => {
      if (r[2] <= 0 || r[3] <= 0) return false;
      for (const q of placed) if (r[0] < q[0] + q[2] && r[0] + r[2] > q[0] && r[1] < q[1] + q[3] && r[1] + r[3] > q[1]) return false;
      placed.push(r);
      return true;
    };
    const textW = textWidthApprox;

    // --- on-map story & highlight pins (placed first so core episode badges never get crowded out!) ---
    const visiblePins = (p.spine?.pins ?? []).filter((pin) => inView(pin.box)).filter((pin) => {
      const [sx, sy] = toScreen(pin.pos[0], pin.pos[1]);
      const w = textW(pin.badge, 11.5) + 16;
      return fits([sx - w / 2, sy - 11, w, 22]);
    });

    const regionLabels = regions.filter(({ r }) => r.box[2] * scale >= REGION_LABEL_PX)
      .sort((a, b) => {
        if (xray) {
          const sa = spineRegions?.has(a.i) ? 0 : 1, sb = spineRegions?.has(b.i) ? 0 : 1;
          if (sa !== sb) return sa - sb;
        }
        return a.r.depth - b.r.depth || b.r.box[2] - a.r.box[2];
      })
      .map((d) => {
        const size = (d.r.depth === 1 ? 15 : 12.5) * labelScale;
        const x = Math.max(d.r.box[0], view[0]) + 6 / scale, y = Math.max(d.r.box[1], view[1]) + 6 / scale;
        const [sx, sy] = toScreen(x, y);
        const room = toScreen(d.r.box[0] + d.r.box[2], 0)[0] - sx - 10;
        let text = d.r.name;
        while (text.length > 3 && textW(text, size) > room) text = text.slice(0, -2) + "…";
        return { ...d, x, y, size, text, rect: [sx - 4, sy - 2, textW(text, size) + 8, size + 6] as [number, number, number, number] };
      })
      .filter((d) => fits(d.rect));
    L.push(new TextLayer({
      ...MAP_FONT, id: "region-labels", data: regionLabels, characterSet: "auto", fontFamily: FONT, fontWeight: 600,
      getText: (d: any) => d.text, getPosition: (d: any) => [d.x, d.y], getSize: (d: any) => d.size,
      getColor: (d: any) => rgba(INK.primary, !xray || spineRegions?.has(d.i) ? 255 : 95),
      getTextAnchor: "start", getAlignmentBaseline: "top",
      background: true, backgroundPadding: [4, 2], getBackgroundColor: rgba(INK.surface, 225),
      updateTriggers: { getColor: [xray, p.dark] },
    }));

    const filteredBoxFiles = xray ? [
      ...boxFiles.filter((i) => i === activeFile || spineFiles?.has(i)),
      ...boxFiles.filter((i) => i !== activeFile && !spineFiles?.has(i)),
    ] : boxFiles;
    const filteredDotFiles = xray ? dotFiles.filter((i) => i === activeFile || spineFiles?.has(i)) : dotFiles;
    const fileLabels = placeFileLabels(graph, view, scale, labelScale, filteredBoxFiles, filteredDotFiles, leafPx, p.levelLock, activeFile, fits);
    L.push(new TextLayer({
      ...MAP_FONT, id: "file-labels", data: fileLabels, characterSet: "auto", fontFamily: FONT,
      getText: (d: any) => d.text,
      getPosition: (d: any) => d.pos,
      getSize: (d: any) => d.size,
      getColor: (d: any) => {
        const isSpine = d.i === activeFile || !xray || spineFiles?.has(d.i);
        return rgba(d.inside ? INK.primary : INK.secondary, isSpine ? 255 : 85);
      },
      getTextAnchor: (d: any) => (d.inside ? "start" : "middle"), getAlignmentBaseline: (d: any) => (d.inside ? "top" : d.box ? "center" : "top"),
      getPixelOffset: (d: any) => d.offset, fontWeight: 500,
      updateTriggers: { getText: [vs.zoom, labelScale, xray], getPosition: [vs.zoom, labelScale], getColor: [p.dark, vs.zoom, xray, activeFile], getTextAnchor: [vs.zoom, labelScale], getAlignmentBaseline: [vs.zoom, labelScale], getPixelOffset: [vs.zoom, labelScale] },
    }));
    const relLabels = rels.filter((d) => {
      const [sx, sy] = toScreen(d.mid[0], d.mid[1]);
      const w = textW(d.rel.label, 11 * labelScale) + 8;
      return fits([sx - w / 2, sy - 9 * labelScale, w, 18 * labelScale]);
    });
    L.push(new TextLayer({
      ...MAP_FONT, id: "relation-labels", data: relLabels, characterSet: "auto", fontFamily: FONT, fontWeight: 500,
      getText: (d: any) => d.rel.label, getPosition: (d: any) => d.mid, getSize: 11 * labelScale, getColor: rgba(INK.primary),
      getTextAnchor: "middle", getAlignmentBaseline: "center", background: true, backgroundPadding: [4, 2],
      getBackgroundColor: rgba(INK.surface, 240), getBorderColor: rgba(RELATION_INK, 160), getBorderWidth: 1,
    }));
    const symLabels = syms.filter((s) => s.box[2] * scale >= SYMBOL_LABEL_PX * labelScale && s.box[3] * scale >= 11 * labelScale);
    L.push(new TextLayer({
      ...MAP_FONT, id: "symbol-labels", data: symLabels, characterSet: "auto", fontFamily: FONT,
      getText: (s: SymbolNode) => {
        const max = Math.max(3, Math.floor((s.box[2] * scale - 12) / (6.6 * labelScale)));
        const t = (KIND_MARK[s.kind] ?? "") + symbolName(s);
        return t.length > max ? t.slice(0, max - 1) + "…" : t;
      },
      getPosition: (s: SymbolNode) => [s.box[0] + 5, s.box[1] + Math.min(s.box[3] / 2, 11)],
      getSize: 11 * labelScale, getColor: (s: SymbolNode) => rgba(s.kind === "class" || s.kind === "interface" ? INK.primary : INK.secondary, !xray || s.file === activeFile || spineFiles?.has(s.file) ? 255 : 80),
      getTextAnchor: "start", getAlignmentBaseline: "center",
      updateTriggers: { getText: [vs.zoom, labelScale], getColor: [xray, activeFile, p.dark] },
    }));

    if (visiblePins.length && !p.tour) {
      L.push(new TextLayer({
        ...MAP_FONT, id: "spine-pins", data: visiblePins, pickable: true, characterSet: "auto", fontFamily: FONT, fontWeight: 700,
        getText: (d: SpinePin) => d.badge,
        getPosition: (d: SpinePin) => d.pos,
        getSize: 11.5,
        getTextAnchor: "middle", getAlignmentBaseline: "center",
        background: true, backgroundPadding: [7, 3],
        getColor: (d: SpinePin) => rgba(d.card.id === p.activeCardId ? "#ffffff" : d.order === 0 ? "#ffffff" : INK.primary),
        getBackgroundColor: (d: SpinePin) => rgba(
          d.card.id === p.activeCardId ? "#e1251b" : d.order === 0 ? "#145da0" : p.dark ? "#2c3542" : "#fffaf0",
          245,
        ),
        getBorderColor: (d: SpinePin) => rgba(d.card.id === p.activeCardId ? "#e1251b" : d.order === 0 ? "#145da0" : "#c98500", 230),
        getBorderWidth: 1.5,
        updateTriggers: { getColor: [p.activeCardId, p.dark], getBackgroundColor: [p.activeCardId, p.dark], getBorderColor: p.activeCardId },
      }));
    }

    // --- the active tour ------------------------------------------------------------------------
    if (p.tour) {
      const { tour, step } = p.tour;
      const legs = tour.steps.map((s, i) => {
        if (i === 0) return null;
        const from = tour.steps[s.from ?? i - 1] ?? tour.steps[i - 1];
        const pts = [center(from.box), ...s.hops, center(s.box)];
        return { i, path: pts.length > 2 ? pts : curve(pts[0], pts[1], 0.15) };
      }).filter(Boolean) as { i: number; path: [number, number][] }[];
      L.push(new PathLayer({
        id: "tour-route", data: legs, getPath: (d: any) => d.path, widthUnits: "pixels", capRounded: true, jointRounded: true,
        getWidth: (d: any) => (d.i === step ? 4 : 2),
        getColor: (d: any) => rgba(INK.primary, d.i === step ? 235 : d.i < step ? 120 : 60),
        updateTriggers: { getWidth: step, getColor: step },
      }));
      const hops = tour.steps[step].hops.map((pt) => ({ pt }));
      L.push(new ScatterplotLayer({
        id: "tour-hops", data: hops, getPosition: (d: any) => d.pt,
        getRadius: 3.5, radiusUnits: "pixels", getFillColor: rgba(INK.surface), getLineColor: rgba(INK.primary),
        stroked: true, getLineWidth: 1.5, lineWidthUnits: "pixels",
      }));
      const stops = tour.steps.map((s, i) => ({ i, pt: center(s.box) }));
      L.push(new ScatterplotLayer({
        id: "tour-stops", data: stops, getPosition: (d: any) => d.pt, radiusUnits: "pixels", stroked: true,
        getRadius: (d: any) => (d.i === step ? 13 : 10), lineWidthUnits: "pixels", getLineWidth: 2,
        getFillColor: (d: any) => rgba(d.i === step ? INK.primary : INK.surface),
        getLineColor: (d: any) => rgba(INK.primary, d.i <= step ? 255 : 140),
        updateTriggers: { getRadius: step, getFillColor: step, getLineColor: step },
      }));
      L.push(new TextLayer({
        ...MAP_FONT, id: "tour-numbers", data: stops, getPosition: (d: any) => d.pt, getText: (d: any) => String(d.i + 1),
        getSize: 11, fontWeight: 700, fontFamily: FONT, getTextAnchor: "middle", getAlignmentBaseline: "center",
        getColor: (d: any) => rgba(d.i === step ? INK.surface : INK.primary), updateTriggers: { getColor: step },
      }));
    }
    return L;
  }, [frame, symbolsByFile, chunks, hover, selection, vs, size, p.tour, p.levelLock, p.dark, rankedFileEdges, fileEdges, xray, spineFiles, spineRegions, p.spine, p.activeCardId]);

  return (
    <DeckGL
      views={new OrthographicView({ id: "map" })}
      viewState={vs as any}
      controller={{ scrollZoom: { speed: 0.012, smooth: true }, inertia: 250, doubleClickZoom: true }}
      onViewStateChange={({ viewState }: any) => p.setViewState({ target: viewState.target, zoom: viewState.zoom })}
      layers={layers}
      getCursor={({ isHovering, isDragging }: any) => (isDragging ? "grabbing" : isHovering ? "pointer" : "grab")}
      onHover={(info: any) => {
        const o = info.object, id = info.layer?.id;
        if (id === "spine-pins") return updateHover(null);
        if (frame.level === 0 && info.coordinate) {
          const index = regionAtPoint(graph, info.coordinate);
          return updateHover(index === null ? null : { type: "region", index });
        }
        if (o === undefined || o === null) return updateHover(null);
        if (id === "regions") updateHover({ type: "region", index: o.i });
        else if (id === "file-dots" || id === "file-boxes") updateHover({ type: "file", index: o });
        else if (id === "symbols") updateHover({ type: "symbol", id: o.id, file: o.file });
        else updateHover(null);
      }}
      onClick={(info: any) => {
        const o = info.object, id = info.layer?.id;
        if (id === "spine-pins" && o?.card) {
          p.openCard?.(o.card);
          return;
        }
        if (frame.level === 0) {
          const index = info.coordinate ? regionAtPoint(graph, info.coordinate) : id === "regions" ? o?.i ?? null : null;
          p.select(index === null ? null : { type: "region", index });
          if (index !== null && !p.levelLock) p.setViewState(fitView(graph.regions[index].box, size, 0.92));
          return;
        }
        if (o === undefined || o === null) return p.select(null);
        if (id === "symbols") p.select({ type: "symbol", id: o.id, file: o.file });
        else if (id === "file-boxes") p.select({ type: "file", index: o });
        else if (id === "file-dots") {
          p.select({ type: "file", index: o });
          p.setViewState(fitView(graph.files[o].box, size, 0.45));
        } else if (id === "regions") {
          p.select({ type: "region", index: o.i });
          p.setViewState(fitView((o.r as Region).box, size, 0.92));
        }
      }}
      getTooltip={({ object, layer }: any) => {
        if (object === undefined || object === null || !layer) return null;
        const style = { background: INK.surface, color: INK.primary, fontFamily: FONT, fontSize: "12px",
          border: "1px solid #d6d5ce", borderRadius: "4px", padding: "6px 8px", maxWidth: "420px" };
        if (layer.id === "spine-pins") {
          const pin = object as SpinePin;
          return { text: `${pin.card.title}\n${pin.card.summary}\n(点击进入三栏真代码带读)`, style };
        }
        if (layer.id === "regions") {
          const r = object.r as Region;
          return { text: `${r.name}\n${r.responsibility ? r.responsibility + "\n" : ""}${r.role} · ${r.files} files${r.auto ? " · draft" : ""}`, style };
        }
        if (layer.id === "relations") {
          const rel = object.rel as Relation;
          return { text: `${rel.label} (${rel.family})\n${rel.rationale}${rel.stale ? "\n⚠ " + rel.stale : ""}`, style };
        }
        const f = layer.id === "symbols" ? graph.files[(object as SymbolNode).file] : graph.files[object as number];
        if (layer.id === "symbols") {
          const s = object as SymbolNode;
          return { text: `${symbolName(s)} (${s.kind})\n${s.sig ? s.sig + "\n" : ""}${s.note ?? s.doc ?? ""}`.trim(), style };
        }
        return { text: `${f.id}\n${f.note ?? f.doc ?? `${f.lines} lines`}`, style };
      }}
    />
  );
}
