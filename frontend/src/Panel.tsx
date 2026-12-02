import type React from "react";
import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import type {
  Chunk, CodeCalloutBlock, CodeNoiseSkip, CodeUnitEvidence, DeclarationFold, Explainer, GlossaryTerm, Graph, NodeRef, Relation, Selection, SymbolNode,
} from "./types";
import { loadChunk, loadCode, loadSyntax } from "./data";
import { EDGE_COLOR, ROLE_COLOR } from "./palette";
import { t, type Key } from "./i18n";
import { codeLanguage, codeWindow, hasGrammar, highlightCode, MAX_HIGHLIGHT_CHARS, type Token, type TokenLines } from "./syntax";
import Markdown from "./Markdown";
import { isMarkdown } from "./markdownClient";
import { symbolName } from "./symbolName";
import { buildSpotlightFolds, buildUnitCleanFolds, foldedCodeRows, type ExtendedFold } from "./codeFolds";
import { ExplainerList } from "./Explainers";
import { explainersFor } from "./explainerLinks";
import { UnitFlow } from "./UnitFlow";

export interface ActiveSpotlight {
  stepTitle?: string;
  units?: CodeUnitEvidence[];
  ranges?: [number, number][];
  blocks?: CodeCalloutBlock[];
  skips?: CodeNoiseSkip[];
  note?: string;
}

interface Props {
  graph: Graph;
  chunks: Map<number, Chunk>;
  selection: Exclude<Selection, null>;
  navigate: (s: Selection) => void;
  close: () => void;
  width: number;
  maxWidth?: number;
  setWidth: (width: number) => void;
  resetWidth?: () => void;
  openCard: (card: Explainer) => void;
  spotlight?: ActiveSpotlight | null;
  returnBookmark?: { label: string; restore: () => void } | null;
  jumpFromTerm?: (target: string) => void;
}

const fileOf = (id: string) => {
  const hi = id.indexOf("#");
  return hi < 0 ? id : id.slice(0, hi);
};
const symQualOf = (id: string) => {
  const hi = id.indexOf("#");
  return hi < 0 ? id : id.slice(hi + 1);
};
const IDENT_SPLIT = /([A-Za-z_$][A-Za-z0-9_$]*)/g;
const IDENT_TEST = /^[A-Za-z_$][A-Za-z0-9_$]*$/;

function buildGlossaryLookup(glossary?: Record<string, GlossaryTerm>): Map<string, GlossaryTerm> {
  const m = new Map<string, GlossaryTerm>();
  if (!glossary) return m;
  for (const [k, v] of Object.entries(glossary)) {
    m.set(k, v);
    const tail = k.includes(".") ? k.split(".").pop()! : null;
    if (tail && !m.has(tail)) m.set(tail, v);
  }
  return m;
}

function Note({ text, stale, path, openFile }: { text?: string; stale?: string; path?: string; openFile?: (path: string, anchor?: string) => boolean }) {
  if (!text) return null;
  return (
    <div className="note">
      <Markdown text={text} path={path} openFile={openFile} />
      {stale && <span className="badge warn">{t(stale === "orphan" ? "orphan" : "stale")}</span>}
    </div>
  );
}

const sameRef = (a: NodeRef, b: NodeRef) =>
  a.t === b.t && (a.t === "symbol" ? a.id === (b as any).id : a.i === (b as any).i);

function refName(graph: Graph, r: NodeRef): string {
  if (r.t === "region") return graph.regions[r.i].name;
  if (r.t === "file") return graph.files[r.i].id.split("/").pop()!;
  return symQualOf(r.id);
}

function refSelection(r: NodeRef): Selection {
  return r.t === "region" ? { type: "region", index: r.i } : r.t === "file" ? { type: "file", index: r.i }
    : { type: "symbol", id: r.id, file: r.file };
}

function Relations({ graph, me, navigate, path, openFile }: { graph: Graph; me: NodeRef; navigate: (s: Selection) => void; path?: string; openFile?: (path: string, anchor?: string) => boolean }) {
  const mine = graph.relations.filter((r) => sameRef(r.src, me) || sameRef(r.dst, me));
  if (!mine.length) return null;
  return (
    <section>
      <h4>{t("relations")} <span className="muted">{mine.length}</span></h4>
      <ul className="rels">
        {mine.map((r: Relation) => {
          const out = sameRef(r.src, me);
          const other = out ? r.dst : r.src;
          return (
            <li key={r.id} onClick={() => navigate(refSelection(other))} title={r.rationale}>
              <div>
                {out ? <><span className="rel-label">{r.label}</span> → <strong>{refName(graph, other)}</strong></>
                     : <><strong>{refName(graph, other)}</strong> <span className="rel-label">{r.label}</span> →</>}
                <span className="kind"> {r.family}</span>
                {r.stale && <span className="badge warn">{t(r.stale === "orphan" ? "orphan" : "stale")}</span>}
              </div>
              <div className="muted small"><Markdown text={r.rationale} path={path} openFile={openFile} /></div>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

function inRanges(n: number, ranges?: [number, number][], from?: number, to?: number): boolean {
  if (ranges && ranges.length) return ranges.some(([a, b]) => n >= a && n <= b);
  return Boolean(from && n >= from && n <= (to ?? from));
}

function renderSegmentWithGlossary(
  text: string,
  className: string | undefined,
  glossaryMap: Map<string, GlossaryTerm>,
  activeTermName: string | undefined,
  onPickTerm: (term: GlossaryTerm) => void,
  keyPrefix: string,
): React.ReactNode {
  if (!glossaryMap.size || !text) {
    return className ? <span key={keyPrefix} className={className}>{text}</span> : text;
  }
  const parts = text.split(IDENT_SPLIT);
  if (parts.length === 1) {
    const hit = IDENT_TEST.test(text) ? glossaryMap.get(text) : undefined;
    if (!hit) return className ? <span key={keyPrefix} className={className}>{text}</span> : text;
    return (
      <span key={keyPrefix}
            className={`${className ? className + " " : ""}term-gloss${activeTermName === hit.term ? " active" : ""}`}
            onMouseEnter={() => onPickTerm(hit)}
            onClick={(e) => { e.stopPropagation(); onPickTerm(hit); }}
            title={`${hit.term}: ${hit.what}`}>
        {text}
      </span>
    );
  }
  return parts.map((part, idx) => {
    if (!part) return null;
    const hit = IDENT_TEST.test(part) ? glossaryMap.get(part) : undefined;
    if (!hit) return className ? <span key={`${keyPrefix}:${idx}`} className={className}>{part}</span> : part;
    return (
      <span key={`${keyPrefix}:${idx}`}
            className={`${className ? className + " " : ""}term-gloss${activeTermName === hit.term ? " active" : ""}`}
            onMouseEnter={() => onPickTerm(hit)}
            onClick={(e) => { e.stopPropagation(); onPickTerm(hit); }}
            title={`${hit.term}: ${hit.what}`}>
        {part}
      </span>
    );
  });
}

const leadingWidth = (line: string) => (line.match(/^[ \t]*/)?.[0] ?? "").replace(/\t/g, "    ").length;

// Wrapped source drops the line's own indent and draws it as padding instead, so the first visual line keeps its
// column and continuation lines hang 4 columns further in.
function hangingIndent(line: string): React.CSSProperties {
  return { paddingLeft: `${leadingWidth(line) + 4}ch`, textIndent: "-4ch" };
}

// Lines may break after `=`, `(` or `,` and before `.`, never inside a name. Break points can fall between tokens,
// so the previous character is carried across them.
function wrappedLine(
  tokens: { text: string; className?: string }[],
  glossaryMap: Map<string, GlossaryTerm>,
  activeTermName: string | undefined,
  onPickTerm: (term: GlossaryTerm) => void,
  lineNo: number,
): React.ReactNode[] {
  let trimming = true;
  let prev = "";
  return tokens.map((tok, i) => {
    let text = tok.text;
    if (trimming) {
      text = text.replace(/^[ \t]+/, "");
      if (text) trimming = false;
    }
    if (!text) return null;
    const body: React.ReactNode[] = [];
    let start = 0;
    let segIdx = 0;
    const pushSeg = (seg: string) => {
      if (!seg) return;
      body.push(
        <Fragment key={`s${segIdx++}`}>
          {renderSegmentWithGlossary(seg, undefined, glossaryMap, activeTermName, onPickTerm, `${lineNo}:${i}:${segIdx}`)}
        </Fragment>,
      );
    };
    for (let j = 0; j <= text.length; j++) {
      const ch = j < text.length ? text[j] : "";
      const before = j === 0 ? prev : text[j - 1];
      if (j < text.length && (j > 0 || prev) && ("=(,".includes(before) || ch === ".") && before !== " " && before !== ".") {
        if (j > start) pushSeg(text.slice(start, j));
        body.push(<wbr key={`w${j}`} />);
        start = j;
      }
    }
    pushSeg(text.slice(start));
    prev = text[text.length - 1];
    return tok.className ? <span key={i} className={tok.className}>{body}</span> : <Fragment key={i}>{body}</Fragment>;
  });
}

function Code({
  chunk, path, lang, from, to, folds, hlRanges, callouts, skips, tall, symbolsForSpotlight, unitMode, ioBanner, glossaryMap, onJumpTerm, wrap, hideTermStrip,
}: {
  chunk: number;
  path: string;
  lang: string | null;
  from?: number;
  to?: number;
  folds?: DeclarationFold[];
  hlRanges?: [number, number][];
  callouts?: CodeCalloutBlock[];
  skips?: CodeNoiseSkip[];
  tall?: boolean;
  symbolsForSpotlight?: SymbolNode[];
  unitMode?: { symbol?: SymbolNode; childUnits?: SymbolNode[]; focusRange?: [number, number] };
  ioBanner?: { input?: string; output?: string };
  glossaryMap: Map<string, GlossaryTerm>;
  onJumpTerm?: (target: string) => void;
  /** Soft-wrap long lines; continuation lines hang 4 columns past the line's own indent. */
  wrap?: boolean;
  hideTermStrip?: boolean;
}) {
  const [opened, setOpened] = useState<Set<string>>(new Set());
  const [text, setText] = useState<string | null | undefined>(undefined);
  const [expanded, setExpanded] = useState<{ from?: number; to?: number; lines: number } | null>(null);
  const [activeTerm, setActiveTerm] = useState<GlossaryTerm | null>(null);
  const [viewWidth, setViewWidth] = useState(380);
  const rangeKey = hlRanges ? hlRanges.map((r) => r.join("-")).join(",") : `${from ?? ""}-${to ?? ""}:${unitMode?.focusRange?.join("-") ?? ""}`;
  useEffect(() => { setOpened(new Set()); setActiveTerm(null); }, [path, rangeKey]);

  const computedUnitFolds = useMemo(() => {
    if (!unitMode || text == null || !from || !to) return undefined;
    return buildUnitCleanFolds(
      text,
      from,
      to,
      unitMode.childUnits ?? [],
      unitMode.focusRange ? [unitMode.focusRange] : [],
      unitMode.symbol,
    );
  }, [text, unitMode, from, to]);

  const computedSpotlightFolds = useMemo(() => {
    if (unitMode || !hlRanges?.length || text == null) return undefined;
    const total = text.split("\n").length;
    return buildSpotlightFolds(total, hlRanges, symbolsForSpotlight ?? [], 3, skips ?? []);
  }, [unitMode, text, hlRanges, symbolsForSpotlight, skips]);

  const activeFolds: ExtendedFold[] | undefined = computedUnitFolds ?? computedSpotlightFolds ?? folds;
  const defaultLimit = unitMode ? 600 : 400;
  const lineLimit = expanded?.from === from && expanded?.to === to ? expanded?.lines ?? defaultLimit : defaultLimit;
  const keepBoundedRange = Boolean(unitMode && from && to);
  // Fold BEFORE slicing (`Infinity` in `codeWindow` when `activeFolds` or `keepBoundedRange` is set)
  // so >800-line classes or god functions NEVER have their bottom `return` chopped off!
  const excerpt = useMemo(
    () => (text == null ? null : codeWindow(
      text,
      keepBoundedRange ? from : (activeFolds ? undefined : from),
      keepBoundedRange ? to : (activeFolds ? undefined : to),
      activeFolds || keepBoundedRange ? Infinity : lineLimit,
    )),
    [text, from, to, lineLimit, activeFolds, keepBoundedRange],
  );
  const effectiveHlRanges = unitMode ? (unitMode.focusRange ? [unitMode.focusRange] : undefined) : hlRanges;
  const rows = useMemo(
    () => (excerpt ? foldedCodeRows(excerpt.lines, excerpt.lo, (activeFolds ?? []).filter((f) => !opened.has(f.id)), computedSpotlightFolds ? callouts ?? [] : []) : []),
    [excerpt, activeFolds, opened, computedSpotlightFolds, callouts],
  );

  const [highlight, setHighlight] = useState<{ key: string; baseLo: number; rows: TokenLines | null } | null>(null);
  const language = codeLanguage(lang, path);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const el = ref.current;
    if (!el || typeof ResizeObserver !== "function") return;
    const apply = () => setViewWidth(Math.max(240, el.clientWidth));
    apply();
    const ro = new ResizeObserver(apply);
    ro.observe(el);
    return () => ro.disconnect();
  }, [text]);

  const visibleBounds = useMemo(() => {
    let minLn = Infinity, maxLn = 0;
    for (const r of rows.slice(0, lineLimit)) {
      if (r.kind === "line") {
        if (r.n < minLn) minLn = r.n;
        if (r.n > maxLn) maxLn = r.n;
      }
    }
    return minLn <= maxLn ? { minLn, maxLn } : null;
  }, [rows, lineLimit]);

  useEffect(() => {
    let live = true;
    if (!excerpt || text == null) { setHighlight(null); return; }
    const hlKey = `${path}:${excerpt.lo}:${visibleBounds?.minLn ?? 0}-${visibleBounds?.maxLn ?? 0}`;
    if (hasGrammar(language)) {
      let hlPrefix = excerpt.prefix;
      let baseLo = excerpt.lo;
      if (hlPrefix.length > MAX_HIGHLIGHT_CHARS && visibleBounds) {
        const allLines = text.split("\n");
        baseLo = Math.max(1, visibleBounds.minLn - 50);
        const capHi = Math.min(allLines.length, visibleBounds.maxLn + 20);
        const sliced = allLines.slice(baseLo - 1, capHi).join("\n");
        if (sliced.length <= MAX_HIGHLIGHT_CHARS) {
          // tokenize expects prefix from 1..hi with `lo`; when total prefix > limit, highlight just the visible slice from line 1 of slice!
          highlightCode(sliced, language, 1).then((r) => { if (live) setHighlight({ key: hlKey, baseLo, rows: r }); }).catch(() => {});
          return () => { live = false; };
        }
      }
      highlightCode(hlPrefix, language, baseLo).then((r) => { if (live) setHighlight({ key: hlKey, baseLo, rows: r }); }).catch(() => {});
    } else {
      loadSyntax(chunk).then((c) => {
        if (live) setHighlight({ key: hlKey, baseLo: excerpt.lo, rows: c[path]?.slice(excerpt.lo - 1, excerpt.hi) ?? null });
      }).catch(() => {});
    }
    return () => { live = false; };
  }, [excerpt, text, visibleBounds, language, chunk, path]);

  useEffect(() => {
    let live = true;
    setText(undefined);
    loadCode(chunk).then((c) => live && setText(c[path] ?? null));
    return () => { live = false; };
  }, [chunk, path]);

  useEffect(() => {
    const scroller = ref.current;
    if (!scroller) return;
    const firstTarget = scroller.querySelector<HTMLElement>(".code-callout, .hl");
    scroller.scrollTop = firstTarget ? Math.max(0, firstTarget.offsetTop - 18) : 0;
    scroller.scrollLeft = 0;
  }, [text, from, to, rangeKey, activeFolds?.length]);

  const termsInView = useMemo(() => {
    if (!glossaryMap.size) return [];
    const found = new Map<string, GlossaryTerm>();
    for (const extra of [ioBanner?.input, ioBanner?.output]) {
      if (!extra) continue;
      for (const tok of extra.split(IDENT_SPLIT)) {
        const g = IDENT_TEST.test(tok) ? glossaryMap.get(tok) : undefined;
        if (g && !found.has(g.term)) found.set(g.term, g);
      }
    }
    for (const r of rows.slice(0, lineLimit)) {
      if (r.kind !== "line") continue;
      if (effectiveHlRanges?.length && !inRanges(r.n, effectiveHlRanges)) continue;
      for (const tok of r.text.split(IDENT_SPLIT)) {
        if (!IDENT_TEST.test(tok)) continue;
        const g = glossaryMap.get(tok);
        if (g && !found.has(g.term)) found.set(g.term, g);
      }
    }
    if (!found.size) {
      for (const r of rows.slice(0, Math.min(80, lineLimit))) {
        if (r.kind !== "line") continue;
        for (const tok of r.text.split(IDENT_SPLIT)) {
          const g = IDENT_TEST.test(tok) ? glossaryMap.get(tok) : undefined;
          if (g && !found.has(g.term)) found.set(g.term, g);
        }
      }
    }
    return [...found.values()].slice(0, 10);
  }, [rows, lineLimit, effectiveHlRanges, glossaryMap, ioBanner?.input, ioBanner?.output]);

  if (text === undefined) return <div className="muted">…</div>;
  if (text === null) return <div className="muted">{t("noCode")}</div>;
  const remaining = activeFolds || keepBoundedRange ? Math.max(0, rows.length - lineLimit) : excerpt!.remaining;
  const tokens = highlight?.rows ?? null;
  const tokenBaseLo = highlight?.baseLo ?? excerpt!.lo;

  return (
    <>
      {ioBanner?.input && (
        <div className="unit-io unit-io-in">
          <span className="unit-io-tag">{t("unitInLabel")}</span>
          <span className="unit-io-val">
            {renderSegmentWithGlossary(ioBanner.input, undefined, glossaryMap, activeTerm?.term, setActiveTerm, "io:in")}
          </span>
        </div>
      )}
      <div className={`code${tall ? " spotlight-code" : ""}${wrap ? " wrap" : ""}`} ref={ref} style={{ "--code-view-w": `${viewWidth}px` } as React.CSSProperties}>
        <div className="code-lines">
        {rows.slice(0, lineLimit).map((row) => {
          if (row.kind === "fold") {
            const isNoise = Boolean(row.fold.noise);
            const isDoc = Boolean(row.fold.doc);
            const isChild = Boolean(row.fold.childUnit);
            const isMid = Boolean(row.fold.midFold);
            const foldLabel = isNoise ? t("noiseSkipped") : isDoc ? t("docstringFolded") : isChild ? t("childUnitFolded")
              : isMid ? t("midBodyFolded") : computedSpotlightFolds ? t("surroundingFold") : t("foldedDeclaration");
            return (
              <div className={`code-fold${isNoise ? " noise-fold" : ""}${isDoc || isMid ? " doc-fold" : ""}`} key={row.fold.id}>
                <span className="ln">{row.fold.from}–{row.fold.to}</span>
                <button onClick={() => setOpened((prev) => new Set([...prev, row.fold.id]))}>
                  {isNoise || isDoc || isMid
                    ? `░ [${foldLabel} · ${row.fold.to - row.fold.from + 1} ${t("lines")} · 点击展开]`
                    : `▸ ${row.fold.name} · ${foldLabel} (${row.fold.to - row.fold.from + 1} ${t("lines")})`}
                </button>
              </div>
            );
          }
          if (row.kind === "callout") {
            return (
              <div className="code-callout" key={row.id}>
                <div className="code-callout-card">
                  {row.label && <div className="code-callout-label">💬 {row.label}</div>}
                  <div className="code-callout-body">{!row.label ? "💬 " : ""}{row.body}</div>
                </div>
              </div>
            );
          }
          const { n, text: l } = row;
          const k = n - tokenBaseLo;
          const lineTokens: Token[] | undefined = k >= 0 ? tokens?.[k] : undefined;
          const rowHighlighted = unitMode
            ? Boolean(effectiveHlRanges?.length && inRanges(n, effectiveHlRanges))
            : inRanges(n, effectiveHlRanges, from, to);
          return (
            <div key={n} className={rowHighlighted ? "hl" : ""}>
              <span className="ln">{n}</span>
              <span className="source-line" style={wrap ? hangingIndent(l) : undefined}>
                {wrap
                  ? wrappedLine(lineTokens?.length ? lineTokens : [{ text: l || " " }], glossaryMap, activeTerm?.term, setActiveTerm, n)
                  : lineTokens?.length
                  ? lineTokens.map((token, i) =>
                      renderSegmentWithGlossary(token.text, token.className, glossaryMap, activeTerm?.term, setActiveTerm, `${n}:${i}`),
                    )
                  : renderSegmentWithGlossary(l || " ", undefined, glossaryMap, activeTerm?.term, setActiveTerm, `${n}:plain`)}
              </span>
            </div>
          );
        })}
        {remaining > 0 && <div className="code-more"><button className="fit" onClick={() => setExpanded({ from, to, lines: lineLimit + 400 })}>
          {t("showMoreCode")} · {remaining} {t("lines")}</button></div>}
        </div>
      </div>
      {ioBanner?.output && (
        <div className="unit-io unit-io-out">
          <span className="unit-io-tag">{t("unitOutLabel")}</span>
          <span className="unit-io-val">
            {renderSegmentWithGlossary(ioBanner.output, undefined, glossaryMap, activeTerm?.term, setActiveTerm, "io:out")}
          </span>
        </div>
      )}

      {activeTerm && (
        <div className="term-card" role="region" aria-label={activeTerm.term}>
          <div className="term-card-head">
            <strong>🔍 <span className="mono">{activeTerm.term}</span></strong>
            {activeTerm.shape && <span className="term-shape mono">{activeTerm.shape}</span>}
            <button type="button" className="term-close" onClick={() => setActiveTerm(null)} aria-label={t("close")}>×</button>
          </div>
          <div className="term-row"><b>{t("termWhat")}：</b><span>{activeTerm.what}</span></div>
          {activeTerm.example && <div className="term-row"><b>{t("termExample")}：</b><span>{activeTerm.example}</span></div>}
          {activeTerm.target && onJumpTerm && (
            <div className="term-foot">
              <button type="button" className="chip term-jump" onClick={() => onJumpTerm(activeTerm.target!)}>
                {t("termJump")} · {activeTerm.target.split("/").slice(-2).join("/")}
              </button>
            </div>
          )}
        </div>
      )}

      {!hideTermStrip && termsInView.length > 0 && (
        <div className="term-strip">
          <div className="term-strip-title">{t("termGlossTitle")}</div>
          <div className="term-pills">
            {termsInView.map((g) => (
              <button key={g.term} type="button"
                      className={`chip term-pill${activeTerm?.term === g.term ? " on" : ""}`}
                      onClick={() => setActiveTerm((prev) => (prev?.term === g.term ? null : g))}>
                🔍 {g.term}
              </button>
            ))}
          </div>
        </div>
      )}
    </>
  );
}

function Source({
  chunk, path, lang, from, to, openFile, anchor, moduleScope, symbolNode, childUnits, spotlightRanges, spotlightBlocks, spotlightSkips, fileSymbols, glossaryMap, onJumpTerm,
}: {
  chunk: number;
  path: string;
  lang: string | null;
  from?: number;
  to?: number;
  openFile: (path: string, anchor?: string) => boolean;
  anchor?: string;
  moduleScope?: SymbolNode;
  symbolNode?: SymbolNode;
  childUnits?: SymbolNode[];
  spotlightRanges?: [number, number][];
  spotlightBlocks?: CodeCalloutBlock[];
  spotlightSkips?: CodeNoiseSkip[];
  fileSymbols?: SymbolNode[];
  glossaryMap: Map<string, GlossaryTerm>;
  onJumpTerm?: (target: string) => void;
}) {
  const [fullFile, setFullFile] = useState(false);
  const markdown = isMarkdown(lang, path);
  const hasIncomingSpotlight = Boolean(spotlightRanges && spotlightRanges.length);
  const [mode, setMode] = useState<"preview" | "source">(hasIncomingSpotlight ? "source" : "preview");
  useEffect(() => {
    setFullFile(false);
    if (hasIncomingSpotlight) setMode("source");
  }, [path, spotlightRanges, hasIncomingSpotlight]);
  const [source, setSource] = useState<string | null | undefined>();
  useEffect(() => {
    if (!markdown) return;
    let live = true;
    loadCode(chunk).then((c) => { if (live) setSource(c[path] ?? null); });
    return () => { live = false; };
  }, [chunk, path, markdown]);
  const text = useMemo(() => source?.split("\n").slice((from ?? 1) - 1, to).join("\n"), [source, from, to]);
  const hasSpotlight = Boolean(hasIncomingSpotlight && (!markdown || mode === "source"));
  const isBoundedSymbol = Boolean(!moduleScope && !hasSpotlight && from && to);
  return <section className="source-section">
    <div className="source-heading"><h4>{t(markdown ? "document" : "code")}</h4>
      {(hasSpotlight || moduleScope || isBoundedSymbol) && (
        <button className="fit scope-view" aria-pressed={!fullFile} onClick={() => setFullFile((v) => !v)}>
          {fullFile ? (hasSpotlight ? t("spotlightOnly") : t("moduleCodeOnly")) : t("viewFullFile")}
        </button>
      )}
      {markdown && <div className="source-modes" role="group" aria-label={t("documentView")}>
        <button aria-pressed={mode === "preview"} onClick={() => setMode("preview")}>{t("preview")}</button>
        <button aria-pressed={mode === "source"} onClick={() => setMode("source")}>{t("source")}</button>
      </div>}
    </div>
    {!markdown || mode === "source" ? <Code key={fullFile ? "full" : hasSpotlight ? "spot" : "scope"} chunk={chunk} path={path} lang={lang}
      from={fullFile || moduleScope || hasSpotlight ? undefined : from}
      to={fullFile || moduleScope || hasSpotlight ? undefined : to}
      folds={!hasSpotlight && moduleScope && !fullFile ? moduleScope.folds : undefined}
      unitMode={isBoundedSymbol && !fullFile ? { symbol: symbolNode, childUnits } : undefined}
      hlRanges={hasSpotlight ? spotlightRanges : undefined}
      callouts={hasSpotlight && !fullFile ? spotlightBlocks : undefined}
      skips={hasSpotlight && !fullFile ? spotlightSkips : undefined}
      symbolsForSpotlight={hasSpotlight && !fullFile ? fileSymbols : undefined}
      tall={hasSpotlight}
      glossaryMap={glossaryMap}
      onJumpTerm={onJumpTerm} />
      : source === null ? <div className="muted">{t("noCode")}</div>
      : text === undefined ? <div className="muted">…</div>
      : <div className="markdown-preview"><Markdown text={text} path={path} openFile={openFile} anchor={anchor} /></div>}
  </section>;
}

function EdgeList({ title, items, navigate, nameOf }: { title: string; items: { id: string; type: string; count: number }[]; navigate: (id: string) => void; nameOf: (id: string) => string }) {
  if (!items.length) return null;
  return (
    <section>
      <h4>{title} <span className="muted">{items.length}</span></h4>
      <ul className="list">
        {items.slice(0, 30).map((e) => (
          <li key={e.id + e.type} onClick={() => navigate(e.id)} title={e.id}>
            <span className="swatch line" style={{ background: EDGE_COLOR[e.type] ?? "#8a8984" }} />
            <span className="mono">{nameOf(e.id)}</span>
            <span className="muted"> {e.type}{e.count > 1 ? ` ×${e.count}` : ""} · {(e.id.split("#")[0]).split("/").slice(-2).join("/")}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}

export default function Panel({
  graph, chunks, selection, navigate, close, width, maxWidth, setWidth, resetWidth, openCard, spotlight, returnBookmark, jumpFromTerm,
}: Props) {
  const panelRef = useRef<HTMLElement>(null);
  const drag = useRef<{ x: number; width: number } | null>(null);
  const [textZoom, setTextZoom] = useState(1);
  const changeZoom = (delta: number) => setTextZoom((z) => Math.max(0.75, Math.min(2, Math.round((z + delta) * 100) / 100)));
  useEffect(() => {
    const panel = panelRef.current;
    const onWheel = (e: WheelEvent) => {
      if (!e.ctrlKey && !e.metaKey) return;
      e.preventDefault();
      e.stopPropagation();
      if (e.deltaY) changeZoom(e.deltaY < 0 ? 0.1 : -0.1);
    };
    panel?.addEventListener("wheel", onWheel, { passive: false });
    return () => panel?.removeEventListener("wheel", onWheel);
  }, []);
  const glossaryMap = useMemo(() => buildGlossaryLookup(graph.glossary), [graph.glossary]);
  const fileIndex = useMemo(() => new Map(graph.files.map((f, i) => [f.id, i])), [graph]);
  const scopeIds = useMemo(() => new Set(graph.files.map((f) => f.module_scope).filter(Boolean)), [graph]);
  const fileEdges = useMemo(() => {
    type Item = { id: string; type: string; count: number };
    const out = new Map<number, Item[]>(), inc = new Map<number, Item[]>();
    const at = (m: Map<number, Item[]>, i: number) => m.get(i) ?? m.set(i, []).get(i)!;
    for (const [a, b, w, types] of graph.file_edges) {
      at(out, a).push({ id: graph.files[b].id, type: types[0], count: Math.round(w) });
      at(inc, b).push({ id: graph.files[a].id, type: types[0], count: Math.round(w) });
    }
    for (const list of [...out.values(), ...inc.values()]) list.sort((x, y) => y.count - x.count);
    return { out, inc };
  }, [graph]);
  const nameOf = (id: string) => scopeIds.has(id) ? t("moduleScope") : id.includes("#") ? symQualOf(id) : id.split("/").pop()!;
  const [chunk, setChunk] = useState<Chunk | null>(null);
  const fileIdx = selection.type === "file" ? selection.index : selection.type === "symbol" ? selection.file : null;
  const file = fileIdx !== null ? graph.files[fileIdx] : null;
  const [documentAnchor, setDocumentAnchor] = useState<{ path: string; anchor?: string } | null>(null);
  const openFile = (path: string, anchor?: string) => {
    const index = fileIndex.get(path);
    if (index === undefined) return false;
    setDocumentAnchor({ path, anchor });
    navigate({ type: "file", index });
    return true;
  };

  useEffect(() => {
    let live = true;
    setChunk(null);
    if (file) loadChunk(file.chunk).then((c) => { if (live) setChunk(c); });
    return () => { live = false; };
  }, [file?.chunk]);

  const goId = (id: string) => {
    const fi = fileIndex.get(fileOf(id));
    if (fi === undefined) return;
    navigate(id.includes("#") ? { type: "symbol", id, file: fi } : { type: "file", index: fi });
  };

  const handleJumpTerm = jumpFromTerm ?? goId;

  const cards = useMemo(() => explainersFor(graph, selection), [graph, selection]);
  const explainers = <ExplainerList cards={cards} open={openCard} />;
  const symbolIndex = useMemo(() => {
    const all = new Map<string, SymbolNode>();
    for (const c of [chunk, ...chunks.values()]) for (const s of c?.symbols ?? []) all.set(s.id, s);
    return all;
  }, [chunk, chunks]);
  const fileSymbols = useMemo(
    () => (fileIdx === null ? [] : [...symbolIndex.values()].filter((s) => s.file === fileIdx)),
    [symbolIndex, fileIdx],
  );
  const symbolDetail = useMemo(() => {
    if (selection.type !== "symbol") return null;
    const s = symbolIndex.get(selection.id);
    const out = new Map<string, { id: string; type: string; count: number }>();
    const inc = new Map<string, { id: string; type: string; count: number }>();
    const mine = (id: string) => id === selection.id || id.startsWith(selection.id + ".");
    for (const c of [chunk, ...chunks.values()])
      for (const [a, b, type, , count] of c?.edges ?? []) {
        if (mine(a) && !mine(b)) out.set(b + type, { id: b, type, count });
        if (mine(b) && !mine(a)) inc.set(a + type, { id: a, type, count });
      }
    const kids = [...symbolIndex.values()].filter((x) => x.parent === selection.id);
    return { s, out: [...out.values()], inc: [...inc.values()], kids };
  }, [selection, symbolIndex, chunk, chunks]);

  let body: React.ReactElement;
  if (spotlight?.units?.length) {
    const unitFile = (target: string) => {
      const idx = fileIndex.get(fileOf(target));
      return idx !== undefined ? graph.files[idx] : null;
    };
    const unitSym = (target: string) => (target.includes("#") ? symbolIndex.get(target) : undefined);
    const resolveTypeTarget = (typeName: string): string | undefined => {
      const fromGloss = glossaryMap.get(typeName)?.target;
      if (fromGloss) return fromGloss;
      for (const sym of symbolIndex.values()) {
        if (sym.name === typeName && (sym.kind === "class" || sym.kind === "interface" || sym.kind === "struct" || sym.kind === "type")) {
          return sym.id;
        }
      }
      return undefined;
    };
    body = (
      <UnitFlow
        units={spotlight.units}
        glossary={glossaryMap}
        nameOf={(target) => { const s = unitSym(target); return s ? symbolName(s) : fileOf(target).split("/").pop()!; }}
        locOf={(target, line) => `${fileOf(target).split("/").pop()}:${line ?? unitSym(target)?.start ?? 1}`}
        onOpen={handleJumpTerm}
        onOpenFile={(target) => handleJumpTerm(fileOf(target))}
        resolveTypeTarget={resolveTypeTarget}
        renderSource={(target, focus) => {
          const f = unitFile(target);
          if (!f) return null;
          const s = unitSym(target);
          const kids = s ? [...symbolIndex.values()].filter((x) => x.parent === s.id) : [];
          const from = s ? s.start : Math.max(1, (focus?.[0] ?? 1) - 2);
          const to = s ? s.end : Math.min(f.lines, focus ? focus[1] + 2 : 80);
          return (
            <Code key={`${target}:${focus?.join("-") ?? ""}`} chunk={f.chunk} path={f.id} lang={f.lang} from={from} to={to}
                  unitMode={{ symbol: s, childUnits: kids, focusRange: focus }}
                  glossaryMap={glossaryMap} onJumpTerm={handleJumpTerm} wrap hideTermStrip />
          );
        }}
      />
    );
  } else if (selection.type === "region") {
    const r = graph.regions[selection.index];
    const kids = graph.regions.map((x, i) => ({ x, i })).filter(({ x }) => x.parent === selection.index);
    const files = graph.files.map((f, i) => ({ f, i })).filter(({ f }) => f.region === selection.index)
      .sort((a, b) => b.f.rank - a.f.rank);
    body = (
      <>
        <div className="eyebrow"><span className="swatch" style={{ background: ROLE_COLOR[r.role] }} />{t(r.role as Key)}{r.auto && <span className="badge">{t("draft")}</span>}</div>
        <h2>{r.name}</h2>
        {r.responsibility && <div className="resp"><Markdown text={r.responsibility} openFile={openFile} /></div>}
        <Note text={r.note} stale={r.stale} openFile={openFile} />
        <div className="mono muted">{r.path || "/"}</div>
        {explainers}
        <Relations graph={graph} me={{ t: "region", i: selection.index }} navigate={navigate} openFile={openFile} />
        {kids.length > 0 && (
          <section>
            <h4>{t("regions")} <span className="muted">{kids.length}</span></h4>
            <ul className="list">
              {kids.map(({ x, i }) => (
                <li key={i} onClick={() => navigate({ type: "region", index: i })}>
                  <span className="swatch" style={{ background: ROLE_COLOR[x.role] }} />{x.name}<span className="muted"> {x.files}</span>
                </li>
              ))}
            </ul>
          </section>
        )}
        {files.length > 0 && (
          <section>
            <h4>{t("files")} <span className="muted">{files.length}</span></h4>
            <ul className="list">
              {files.slice(0, 40).map(({ f, i }) => (
                <li key={i} onClick={() => navigate({ type: "file", index: i })}>
                  <span className="mono">{f.id.slice(r.path ? r.path.length + 1 : 0)}</span>
                  {f.entry && <span className="badge">{t("entry")}</span>}
                </li>
              ))}
            </ul>
          </section>
        )}
      </>
    );
  } else if (selection.type === "file" && file) {
    const out = fileEdges.out.get(fileIdx!) ?? [];
    const inc = fileEdges.inc.get(fileIdx!) ?? [];
    const syms = fileSymbols.filter((s) => !s.parent);
    const r = graph.regions[file.region];
    const effRanges: [number, number][] | undefined = spotlight?.ranges?.length
      ? spotlight.ranges
      : spotlight?.blocks?.length ? spotlight.blocks.map((b) => [b.line, b.end])
      : spotlight ? [[1, Math.min(file.lines, 40)]] : undefined;
    const rangeBadge = effRanges?.map(([a, b]) => (a === b ? `${a}` : `${a}–${b}`)).join(", ");
    const showTopNote = !spotlight?.blocks?.length && (spotlight?.note || file.note);
    if (spotlight) {
      body = (
        <>
          <div className="eyebrow" onClick={() => navigate({ type: "region", index: file.region })} style={{ cursor: "pointer" }}>
            <span className="swatch" style={{ background: ROLE_COLOR[r.role] }} />{r.name} · <span className="mono">{file.id}</span>
          </div>
          <div className="spotlight-banner">
            <div className="spotlight-head">
              <span className="spotlight-pill">{t("spotlightBanner")}</span>
              {rangeBadge && <span className="mono muted">{file.id.split("/").pop()}:{rangeBadge}</span>}
            </div>
            {spotlight.stepTitle && <strong className="spotlight-step">{spotlight.stepTitle}</strong>}
            {showTopNote && <p className="spotlight-note">{showTopNote}</p>}
          </div>
          <Source key={`${file.id}:${rangeBadge ?? ""}`} chunk={file.chunk} path={file.id} lang={file.lang} openFile={openFile}
                  anchor={documentAnchor?.path === file.id ? documentAnchor.anchor : undefined}
                  spotlightRanges={effRanges} spotlightBlocks={spotlight.blocks} spotlightSkips={spotlight.skips}
                  fileSymbols={fileSymbols} glossaryMap={glossaryMap} onJumpTerm={handleJumpTerm} />
          <details className="spotlight-more">
            <summary>{t("contextDetails")}</summary>
            {file.doc && <div className="doc"><Markdown text={file.doc} path={file.id} openFile={openFile} /></div>}
            <Note text={file.note} stale={file.stale} path={file.id} openFile={openFile} />
            <Relations graph={graph} me={{ t: "file", i: fileIdx! }} navigate={navigate} path={file.id} openFile={openFile} />
            {syms.length > 0 && (
              <section>
                <h4>{t("symbols")} <span className="muted">{syms.length}</span></h4>
                <ul className="list">
                  {syms.map((s) => (
                    <li key={s.id} onClick={() => navigate({ type: "symbol", id: s.id, file: fileIdx! })}>
                      <span className="kind">{s.kind === "module_scope" ? "▷" : s.kind}</span><span className="mono">{symbolName(s)}</span>
                    </li>
                  ))}
                </ul>
              </section>
            )}
            <EdgeList title={t("outgoing")} items={out} navigate={goId} nameOf={nameOf} />
            <EdgeList title={t("incoming")} items={inc} navigate={goId} nameOf={nameOf} />
          </details>
        </>
      );
    } else {
      body = (
        <>
          <div className="eyebrow" onClick={() => navigate({ type: "region", index: file.region })} style={{ cursor: "pointer" }}>
            <span className="swatch" style={{ background: ROLE_COLOR[r.role] }} />{r.name}
          </div>
          <h2 className="mono">{file.id.split("/").pop()}</h2>
          <div className="mono muted">{file.id}</div>
          <div className="meta">{file.kind} · {file.lang ?? "—"} · {file.lines} {t("lines")}{file.entry && <span className="badge">{t("entry")}</span>}</div>
          {file.doc && <div className="doc"><Markdown text={file.doc} path={file.id} openFile={openFile} /></div>}
          <Note text={file.note} stale={file.stale} path={file.id} openFile={openFile} />
          {file.also && file.also.length > 0 && (
            <div className="meta">{t("alsoIn")}: {file.also.map((ri) => (
              <span key={ri} className="link" onClick={() => navigate({ type: "region", index: ri })}>{graph.regions[ri].name} </span>
            ))}</div>
          )}
          {explainers}
          <Relations graph={graph} me={{ t: "file", i: fileIdx! }} navigate={navigate} path={file.id} openFile={openFile} />
          {syms.length > 0 && (
            <section>
              <h4>{t("symbols")} <span className="muted">{syms.length}</span></h4>
              <ul className="list">
                {syms.map((s) => (
                  <li key={s.id} onClick={() => navigate({ type: "symbol", id: s.id, file: fileIdx! })}>
                    <span className="kind">{s.kind === "module_scope" ? "▷" : s.kind}</span><span className="mono">{symbolName(s)}</span>
                  </li>
                ))}
              </ul>
            </section>
          )}
          <EdgeList title={t("outgoing")} items={out} navigate={goId} nameOf={nameOf} />
          <EdgeList title={t("incoming")} items={inc} navigate={goId} nameOf={nameOf} />
          <Source key={file.id} chunk={file.chunk} path={file.id} lang={file.lang} openFile={openFile}
                  anchor={documentAnchor?.path === file.id ? documentAnchor.anchor : undefined}
                  glossaryMap={glossaryMap} onJumpTerm={handleJumpTerm} />
        </>
      );
    }
  } else if (selection.type === "symbol" && file) {
    const { s, out, inc, kids } = symbolDetail!;
    const effRanges: [number, number][] | undefined = spotlight?.ranges?.length
      ? spotlight.ranges
      : spotlight?.blocks?.length ? spotlight.blocks.map((b) => [b.line, b.end])
      : spotlight && s ? [[s.start, s.end]] : undefined;
    const rangeBadge = effRanges?.map(([a, b]) => (a === b ? `${a}` : `${a}–${b}`)).join(", ");
    const showTopNote = !spotlight?.blocks?.length && (spotlight?.note || s?.note);
    body = s ? (
      spotlight ? (
        <>
          <div className="eyebrow" onClick={() => navigate({ type: "file", index: fileIdx! })} style={{ cursor: "pointer" }}>
            <span className="mono">{file.id}</span> · <span className="mono">{symbolName(s)}</span>
          </div>
          <div className="spotlight-banner">
            <div className="spotlight-head">
              <span className="spotlight-pill">{t("spotlightBanner")}</span>
              {rangeBadge && <span className="mono muted">{file.id.split("/").pop()}:{rangeBadge}</span>}
            </div>
            {spotlight.stepTitle && <strong className="spotlight-step">{spotlight.stepTitle}</strong>}
            {showTopNote && <p className="spotlight-note">{showTopNote}</p>}
          </div>
          <Source key={`${s.id}:${rangeBadge ?? ""}`} chunk={file.chunk} path={file.id} lang={file.lang}
                  from={s.start} to={s.end} openFile={openFile}
                  moduleScope={s.kind === "module_scope" ? s : undefined}
                  symbolNode={s}
                  childUnits={kids}
                  spotlightRanges={effRanges} spotlightBlocks={spotlight.blocks} spotlightSkips={spotlight.skips}
                  fileSymbols={fileSymbols} glossaryMap={glossaryMap} onJumpTerm={handleJumpTerm} />
          <details className="spotlight-more">
            <summary>{t("contextDetails")}</summary>
            {s.sig && <div className="sig mono">{s.sig}</div>}
            {s.doc && <div className="doc"><Markdown text={s.doc} path={file.id} openFile={openFile} /></div>}
            <Note text={s.note} stale={s.stale} path={file.id} openFile={openFile} />
            <Relations graph={graph} me={{ t: "symbol", id: s.id, file: fileIdx! }} navigate={navigate} path={file.id} openFile={openFile} />
            {kids.length > 0 && (
              <section>
                <h4>{t("symbols")} <span className="muted">{kids.length}</span></h4>
                <ul className="list">
                  {kids.map((k) => (
                    <li key={k.id} onClick={() => navigate({ type: "symbol", id: k.id, file: fileIdx! })}>
                      <span className="kind">{k.kind}</span><span className="mono">{k.name}</span>
                    </li>
                  ))}
                </ul>
              </section>
            )}
            <EdgeList title={t("outgoing")} items={out} navigate={goId} nameOf={nameOf} />
            <EdgeList title={t("incoming")} items={inc} navigate={goId} nameOf={nameOf} />
          </details>
        </>
      ) : (
        <>
          <div className="eyebrow" onClick={() => navigate({ type: "file", index: fileIdx! })} style={{ cursor: "pointer" }}>
            <span className="mono">{file.id}</span>
          </div>
          <h2><span className="kind">{s.kind === "module_scope" ? "▷" : s.kind}</span> <span className="mono">{symbolName(s)}</span></h2>
          {s.kind === "module_scope" && <p className="module-scope-doc">{t("moduleScopeDoc")}</p>}
          {s.sig && <div className="sig mono">{s.sig}</div>}
          {s.doc && <div className="doc"><Markdown text={s.doc} path={file.id} openFile={openFile} /></div>}
          <Note text={s.note} stale={s.stale} path={file.id} openFile={openFile} />
          {explainers}
          <Relations graph={graph} me={{ t: "symbol", id: s.id, file: fileIdx! }} navigate={navigate} path={file.id} openFile={openFile} />
          <div className="meta mono">{file.id}:{s.start}–{s.end}</div>
          {kids.length > 0 && (
            <section>
              <h4>{t("symbols")} <span className="muted">{kids.length}</span></h4>
              <ul className="list">
                {kids.map((k) => (
                  <li key={k.id} onClick={() => navigate({ type: "symbol", id: k.id, file: fileIdx! })}>
                    <span className="kind">{k.kind}</span><span className="mono">{k.name}</span>
                  </li>
                ))}
              </ul>
            </section>
          )}
          <EdgeList title={t("outgoing")} items={out} navigate={goId} nameOf={nameOf} />
          <EdgeList title={t("incoming")} items={inc} navigate={goId} nameOf={nameOf} />
          <Source key={s.id} chunk={file.chunk} path={file.id} lang={file.lang} from={s.start} to={s.end} openFile={openFile}
                  moduleScope={s.kind === "module_scope" ? s : undefined}
                  symbolNode={s}
                  childUnits={kids}
                  glossaryMap={glossaryMap} onJumpTerm={handleJumpTerm} />
        </>
      )
    ) : <div className="muted">…</div>;
  } else {
    body = <div className="muted">…</div>;
  }

  const maxPanelW = maxWidth ?? Math.max(240, window.innerWidth - 24);
  return (
    <aside className="panel" ref={panelRef} style={{ width, "--panel-scale": textZoom } as React.CSSProperties}>
      <div className="panel-resize" role="separator" aria-orientation="vertical" aria-label={t("resizePanel")}
           aria-valuemin={240} aria-valuemax={maxPanelW} aria-valuenow={Math.round(width)} tabIndex={0}
           title={t("resizePanel")}
           onDoubleClick={() => resetWidth?.()}
           onPointerDown={(e) => {
             if (e.button !== 0) return;
             e.preventDefault();
             drag.current = { x: e.clientX, width };
             e.currentTarget.setPointerCapture(e.pointerId);
           }}
           onPointerMove={(e) => {
             if (drag.current) setWidth(Math.max(240, Math.min(maxPanelW, drag.current.width + drag.current.x - e.clientX)));
           }}
           onPointerUp={(e) => { drag.current = null; e.currentTarget.releasePointerCapture(e.pointerId); }}
           onLostPointerCapture={() => { drag.current = null; }}
           onKeyDown={(e) => {
             if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
             e.preventDefault();
             setWidth(Math.max(240, Math.min(maxPanelW, width + (e.key === "ArrowLeft" ? 24 : -24))));
           }} />
      <div className="panel-toolbar">
        <span className="muted">{spotlight ? t("spotlightBanner") : t("detail")}</span>
        {returnBookmark && (
          <button type="button" className="chip return-chip" onClick={returnBookmark.restore}>
            {t("backToSpotlight")}
          </button>
        )}
        <div className="panel-zoom" title={t("panelZoomHint")}>
          <button onClick={() => changeZoom(-0.1)} disabled={textZoom <= 0.75} aria-label={t("zoomOut")}>−</button>
          <button onClick={() => setTextZoom(1)} aria-label={t("resetZoom")}>{Math.round(textZoom * 100)}%</button>
          <button onClick={() => changeZoom(0.1)} disabled={textZoom >= 2} aria-label={t("zoomIn")}>＋</button>
        </div>
        <button className="close" onClick={close} aria-label={t("close")}>×</button>
      </div>
      <div className="panel-content">{body}</div>
    </aside>
  );
}
