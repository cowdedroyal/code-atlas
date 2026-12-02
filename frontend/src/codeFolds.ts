import type { CodeCalloutBlock, CodeNoiseSkip, DeclarationFold } from "./types";

export interface ExtendedFold extends DeclarationFold {
  noise?: boolean;
  doc?: boolean;
  childUnit?: boolean;
  midFold?: boolean;
}

export type CodeRow =
  | { kind: "line"; n: number; text: string }
  | { kind: "fold"; fold: ExtendedFold }
  | { kind: "callout"; id: string; line: number; end: number; label?: string; body: string };

export function foldedCodeRows(
  lines: string[],
  lo: number,
  folds: ExtendedFold[],
  callouts: CodeCalloutBlock[] = [],
): CodeRow[] {
  const rows: CodeRow[] = [];
  const calloutsByLine = new Map<number, CodeCalloutBlock[]>();
  for (const c of callouts) {
    const list = calloutsByLine.get(c.line) ?? [];
    list.push(c);
    calloutsByLine.set(c.line, list);
  }
  let covered = 0;
  for (const [k, text] of lines.entries()) {
    const n = lo + k;
    if (n <= covered) continue;
    const fold = folds.find((f) => f.from <= n && f.to >= n);
    if (fold) {
      rows.push({ kind: "fold", fold });
      covered = fold.to;
    } else {
      const cs = calloutsByLine.get(n);
      if (cs) {
        cs.forEach((c, idx) => {
          rows.push({ kind: "callout", id: `co:${n}:${idx}`, line: c.line, end: c.end, label: c.label, body: c.body });
        });
      }
      rows.push({ kind: "line", n, text });
    }
  }
  return rows;
}

export interface SymSpan {
  id: string;
  name: string;
  kind: string;
  start: number;
  end: number;
  header_end?: number;
  body_start?: number;
  doc_span?: [number, number];
}

/**
 * Build smart noise-removing folds around `ranges` in a file of `totalLines` lines,
 * merging inner boilerplate `skips` (`TYPE_CHECKING`, logging, defensive checks) as distinct `[略]` folds.
 */
export function buildSpotlightFolds(
  totalLines: number,
  ranges: [number, number][],
  symbols: SymSpan[] = [],
  pad = 3,
  skips: CodeNoiseSkip[] = [],
): ExtendedFold[] {
  if (totalLines <= 6 || !ranges.length) return [];

  const highlightLines = new Set<number>();
  for (const [a, b] of ranges) {
    for (let ln = Math.min(a, b); ln <= Math.max(a, b); ln++) highlightLines.add(ln);
  }

  const validSkips: ExtendedFold[] = [];
  for (const sk of skips) {
    if (sk.from < 1 || sk.to > totalLines || sk.to < sk.from) continue;
    let overlapsHighlight = false;
    for (let ln = sk.from; ln <= sk.to; ln++) {
      if (highlightLines.has(ln)) { overlapsHighlight = true; break; }
    }
    if (!overlapsHighlight) {
      validSkips.push({
        from: sk.from,
        to: sk.to,
        name: sk.reason,
        id: `noise:${sk.from}-${sk.to}`,
        noise: true,
      });
    }
  }

  const effectivePad = skips.length ? Math.min(pad, 2) : pad;
  const keep: [number, number][] = [];
  for (const [a, b] of ranges) {
    const lo = Math.max(1, Math.min(a, b) - effectivePad);
    const hi = Math.min(totalLines, Math.max(a, b) + effectivePad);
    if (lo <= hi) keep.push([lo, hi]);
    for (const s of symbols) {
      if (s.kind === "module_scope") continue;
      if (s.start <= Math.max(a, b) && s.end >= Math.min(a, b) && s.start >= 1 && s.start <= totalLines) {
        const sigEnd = s.header_end ?? (s.body_start ? Math.max(s.start, s.body_start - 1) : s.start);
        keep.push([s.start, Math.min(totalLines, s.end, sigEnd)]);
      }
    }
  }
  if (!keep.length) return validSkips;
  keep.sort((x, y) => x[0] - y[0] || x[1] - y[1]);
  const merged: [number, number][] = [keep[0]];
  for (let i = 1; i < keep.length; i++) {
    const cur = merged[merged.length - 1];
    const nxt = keep[i];
    // Do not auto-bridge a gap if an explicit `noise` skip sits inside that gap!
    const hasNoiseBetween = validSkips.some((ns) => ns.from > cur[1] && ns.to < nxt[0]);
    if (!hasNoiseBetween && nxt[0] <= cur[1] + 5) cur[1] = Math.max(cur[1], nxt[1]);
    else merged.push([nxt[0], nxt[1]]);
  }

  const summarizeGap = (from: number, to: number): string => {
    const names: string[] = [];
    for (const s of symbols) {
      if (s.kind === "module_scope") continue;
      if (s.start >= from && s.start <= to && !names.includes(s.name)) names.push(s.name);
    }
    if (!names.length) return from === 1 ? "imports & setup" : "…";
    if (names.length <= 3) return names.join(", ");
    return `${names.slice(0, 3).join(", ")} +${names.length - 3}`;
  };

  const outerFolds: ExtendedFold[] = [];
  let cursor = 1;
  for (const [lo, hi] of merged) {
    const gapEnd = lo - 1;
    if (gapEnd >= cursor) {
      const matchingSkip = validSkips.find((ns) => ns.from >= cursor && ns.to <= gapEnd);
      if (matchingSkip && gapEnd - cursor <= (matchingSkip.to - matchingSkip.from + 4)) {
        outerFolds.push({ ...matchingSkip, from: cursor, to: gapEnd, id: `noise:${cursor}-${gapEnd}` });
      } else if (gapEnd - cursor + 1 >= 5) {
        outerFolds.push({ from: cursor, to: gapEnd, name: summarizeGap(cursor, gapEnd), id: `spot:${cursor}-${gapEnd}` });
      }
    }
    cursor = hi + 1;
  }
  if (totalLines - cursor + 1 >= 5) {
    outerFolds.push({ from: cursor, to: totalLines, name: summarizeGap(cursor, totalLines), id: `spot:${cursor}-${totalLines}` });
  }

  // Add any remaining inner noise skips that fell inside a merged keep window.
  for (const ns of validSkips) {
    if (!outerFolds.some((f) => !(ns.to < f.from || ns.from > f.to))) {
      outerFolds.push(ns);
    }
  }
  outerFolds.sort((a, b) => a.from - b.from);
  return outerFolds;
}

/**
 * Resolve exact 1-based inclusive `header_end` solely from backend AST coordinates (`header_end` / `body_start`).
 * Zero text scanning or character guessing on the frontend!
 */
function resolveHeaderEnd(
  symStart: number,
  symEnd: number,
  meta?: { header_end?: number; body_start?: number },
): number {
  if (meta?.header_end !== undefined && meta.header_end >= symStart && meta.header_end <= symEnd) {
    return meta.header_end;
  }
  if (meta?.body_start !== undefined && meta.body_start > symStart && meta.body_start <= symEnd) {
    return meta.body_start - 1;
  }
  return symStart;
}

/**
 * Build clean, non-truncating folds for a single minimal symbol unit `[start, end]` with ZERO string guessing:
 * 1. Exclusively consumes backend Tree-sitter AST coordinates (`header_end`, `doc_span`, `start`, `end`).
 * 2. Folding child units always preserves `c.start .. c.header_end` (decorators + multi-line signature).
 * 3. For giant flat functions (> `maxUnfoldedLines`), elides middle stretches while guaranteeing
 *    Head (`lo .. header_end + setup`) + `keepRanges` (`focus_line`) + Tail (`return`) stay visible!
 */
export function buildUnitCleanFolds(
  fileText: string,
  unitStart: number,
  unitEnd: number,
  childUnits: SymSpan[] = [],
  keepRanges: [number, number][] = [],
  unitMeta?: { header_end?: number; body_start?: number; doc_span?: [number, number] },
  maxUnfoldedLines = 180,
): ExtendedFold[] {
  const totalFileLines = fileText.split("\n").length;
  const lo = Math.max(1, unitStart);
  const hi = Math.min(totalFileLines, unitEnd);
  if (hi - lo < 3) return [];

  const keepSet = new Set<number>();
  for (const [a, b] of keepRanges) {
    for (let ln = a; ln <= b; ln++) keepSet.add(ln);
  }

  const folds: ExtendedFold[] = [];

  // 1. Fold extracted child methods/functions purely from AST `header_end`: preserves `c.start .. c.header_end`!
  for (const c of childUnits) {
    if (c.kind !== "method" && c.kind !== "function") continue;
    if (c.start <= lo || c.end > hi || c.end - c.start < 2) continue;
    const hEnd = resolveHeaderEnd(c.start, c.end, c);
    const fFrom = hEnd + 1;
    const fTo = c.end;
    if (fTo - fFrom < 1) continue;
    let hitsKeep = false;
    for (let ln = fFrom; ln <= fTo; ln++) {
      if (keepSet.has(ln)) { hitsKeep = true; break; }
    }
    if (!hitsKeep) {
      folds.push({
        from: fFrom,
        to: fTo,
        name: c.name,
        id: `child:${c.id}`,
        childUnit: true,
      });
    }
  }

  // 2. Fold multi-line docstring purely from backend AST `unitMeta.doc_span`.
  if (unitMeta?.doc_span) {
    const [dFrom, dTo] = unitMeta.doc_span;
    const uHeaderEnd = resolveHeaderEnd(lo, hi, unitMeta);
    if (dFrom > uHeaderEnd && dFrom >= lo && dTo <= hi && dTo >= dFrom + 2
        && !Array.from({ length: dTo - dFrom + 1 }, (_, i) => dFrom + i).some((x) => keepSet.has(x))) {
      folds.push({ from: dFrom, to: dTo, name: "Args / Returns", id: `doc:${dFrom}-${dTo}`, doc: true });
    }
  }

  // 3. Giant flat function (> `maxUnfoldedLines` visible lines): elide middle stretches while guaranteeing
  //    Head (`lo .. header_end + setup`) + `keepRanges` (`focus_line`) + Tail (`return` block) stay visible!
  const alreadyFolded = new Uint8Array(hi - lo + 1);
  for (const f of folds) {
    const a = Math.max(lo, f.from), b = Math.min(hi, f.to);
    for (let ln = a; ln <= b; ln++) alreadyFolded[ln - lo] = 1;
  }
  let unfoldedCount = 0;
  for (let i = 0; i < alreadyFolded.length; i++) if (!alreadyFolded[i]) unfoldedCount++;

  if (unfoldedCount > maxUnfoldedLines) {
    const protectedLine = new Uint8Array(hi - lo + 1);
    const uHeaderEnd = resolveHeaderEnd(lo, hi, unitMeta);
    const headEnd = Math.min(hi, Math.max(uHeaderEnd + 21, lo + 32));
    for (let ln = lo; ln <= headEnd; ln++) protectedLine[ln - lo] = 1;
    for (const [a, b] of keepRanges) {
      const pLo = Math.max(lo, a - 14), pHi = Math.min(hi, b + 14);
      for (let ln = pLo; ln <= pHi; ln++) protectedLine[ln - lo] = 1;
    }
    const tailStart = Math.max(lo, hi - 28);
    for (let ln = tailStart; ln <= hi; ln++) protectedLine[ln - lo] = 1;

    let gStart: number | null = null;
    for (let ln = lo; ln <= hi + 1; ln++) {
      const canFold = ln <= hi && !protectedLine[ln - lo] && !alreadyFolded[ln - lo];
      if (canFold) {
        if (gStart === null) gStart = ln;
      } else if (gStart !== null) {
        const gEnd = ln - 1;
        if (gEnd - gStart + 1 >= 15) {
          folds.push({
            from: gStart,
            to: gEnd,
            name: `${gStart}–${gEnd}`,
            id: `mid:${gStart}-${gEnd}`,
            midFold: true,
          });
        }
        gStart = null;
      }
    }
  }

  folds.sort((a, b) => a.from - b.from);
  return folds;
}
