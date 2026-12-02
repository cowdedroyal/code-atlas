import { useEffect, useMemo, useRef, useState } from "react";
import type { CardKind, CodeSpotlight, Explainer, Graph, Selection, Tour } from "./types";
import { loadCard } from "./data";
import { parseCardMessage, selectionForId, sortedExplainers } from "./explainerLinks";
import { t, type Key } from "./i18n";

const KIND_KEY: Record<CardKind, Key> = { blueprint: "blueprint", decision: "decision", drilldown: "drilldown" };

/** Short chip text: a region's name, or the file name (with `#symbol`) rather than the whole path. */
function anchorLabel(graph: Graph, anchor: string): string {
  if (anchor.startsWith("region:")) return graph.regions.find((r) => r.id === anchor)?.name ?? anchor;
  const hi = anchor.indexOf("#");
  const path = hi < 0 ? anchor : anchor.slice(0, hi);
  const symbol = hi < 0 ? "" : anchor.slice(hi + 1);
  return path.split("/").pop() + (symbol ? "#" + symbol : "");
}

export function BriefsMenu({ graph, open }: { graph: Graph; open: (card: Explainer) => void }) {
  const [show, setShow] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const off = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) setShow(false); };
    document.addEventListener("mousedown", off);
    return () => document.removeEventListener("mousedown", off);
  }, []);
  const sorted = useMemo(() => sortedExplainers(graph.explainers), [graph.explainers]);
  if (!sorted.length) return null;
  return (
    <div className="briefs-menu" ref={ref}>
      <button className="fit" onClick={() => setShow(!show)}>{t("briefs")} {sorted.length}</button>
      {show && (
        <ul className="results">
          {sorted.map((c) => (
            <li key={c.id} onMouseDown={() => { setShow(false); open(c); }}>
              <span>
                {c.kind && <span className={`kind-pill ${c.kind}`}>{t(KIND_KEY[c.kind])}</span>}
                {c.title}
                {c.state && <span className="badge warn">{t(c.state === "orphan" ? "orphan" : "stale")}</span>}
              </span>
              <span className="muted">{c.context?.problem || c.summary}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

export function ExplainerList({ cards, open }: { cards: Explainer[]; open: (card: Explainer) => void }) {
  if (!cards.length) return null;
  return (
    <section>
      <h4>{t("explanations")} <span className="muted">{cards.length}</span></h4>
      <ul className="list cards">
        {cards.map((c) => (
          <li key={c.id} onClick={() => open(c)} title={c.questions.join("\n")}>
            <div>
              {c.kind && <span className={`kind-pill ${c.kind}`}>{t(KIND_KEY[c.kind])}</span>}
              <strong>{c.title}</strong>
              {c.state && <span className="badge warn">{t(c.state === "orphan" ? "orphan" : "stale")}</span>}
            </div>
            <div className="muted small">{c.context?.problem || c.summary}</div>
          </li>
        ))}
      </ul>
    </section>
  );
}

export interface StepSyncEvent {
  step: number;
  total: number;
  title: string;
  code: CodeSpotlight | null;
}

interface ReaderProps {
  card: Explainer;
  graph: Graph;
  dark: boolean;
  docked: boolean;
  setDocked: (v: boolean) => void;
  dockWidth: number;
  maxDockWidth?: number;
  setDockWidth: (w: number) => void;
  resetDockWidth?: () => void;
  close: () => void;
  navigate: (s: Selection) => void;
  onStep?: (ev: StepSyncEvent) => void;
  activeTour?: { tour: Tour; step: number } | null;
  jumpTourCard?: (stepIndex: number, cardId: string) => void;
  openCard?: (cardId: string) => void;
}

interface Box { x: number; y: number; w: number; h: number }
const MIN_W = 360, MIN_H = 240;
const HANDLES = ["n", "s", "e", "w", "ne", "nw", "se", "sw"] as const;
type Handle = (typeof HANDLES)[number];

const BASE_W = 784, MIN_SCALE = 1, MAX_SCALE = 3;

function scaleFor(width: number): number {
  return Math.min(MAX_SCALE, Math.max(MIN_SCALE, Math.round((width / BASE_W) * 100) / 100));
}

const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, v));

function fit(b: Box): Box {
  const w = Math.min(window.innerWidth, Math.max(MIN_W, b.w)), h = Math.min(window.innerHeight, Math.max(MIN_H, b.h));
  return { w, h, x: clamp(b.x, 0, window.innerWidth - w), y: clamp(b.y, 0, window.innerHeight - h) };
}

function resized(start: Box, handle: Handle, dx: number, dy: number): Box {
  let { x, y, w, h } = start;
  const right = start.x + start.w, bottom = start.y + start.h;
  if (handle.includes("e")) w = clamp(start.w + dx, MIN_W, window.innerWidth - x);
  if (handle.includes("w")) { w = clamp(start.w - dx, MIN_W, right); x = right - w; }
  if (handle.includes("s")) h = clamp(start.h + dy, MIN_H, window.innerHeight - y);
  if (handle.includes("n")) { h = clamp(start.h - dy, MIN_H, bottom); y = bottom - h; }
  return { x, y, w, h };
}

export function ExplainerReader({
  card, graph, dark, docked, setDocked, dockWidth, maxDockWidth, setDockWidth, resetDockWidth, close, navigate, onStep,
  activeTour, jumpTourCard, openCard,
}: ReaderProps) {
  const frame = useRef<HTMLIFrameElement>(null);
  const [html, setHtml] = useState<string | null | undefined>(undefined);
  const [height, setHeight] = useState(240);
  const [box, setBox] = useState<Box | null>(null);
  const dialog = useRef<HTMLDivElement>(null);
  const body = useRef<HTMLDivElement>(null);
  const [scale, setScale] = useState(1);
  const scaleRef = useRef(scale);
  scaleRef.current = scale;
  const [cinema, setCinema] = useState(false);
  const cinemaRef = useRef(cinema);
  cinemaRef.current = cinema;
  const drag = useRef<{ handle: Handle; x: number; y: number; start: Box } | null>(null);
  const dockDrag = useRef<{ x: number; width: number } | null>(null);
  const [dragging, setDragging] = useState(false);
  const onStepRef = useRef(onStep);
  onStepRef.current = onStep;
  const openCardRef = useRef(openCard);
  openCardRef.current = openCard;
  const dockedRef = useRef(docked);
  dockedRef.current = docked;
  const language = card.language ?? graph.meta.language;
  const orderedCards = useMemo(() => sortedExplainers(graph.explainers), [graph.explainers]);
  const curIdx = orderedCards.findIndex((c) => c.id === card.id);
  const navPayloadRef = useRef<{ index: number; total: number; prev: { id: string; title: string } | null; next: { id: string; title: string } | null } | null>(null);
  navPayloadRef.current = openCard && orderedCards.length > 1 && curIdx >= 0 ? {
    index: curIdx,
    total: orderedCards.length,
    prev: curIdx > 0 ? { id: orderedCards[curIdx - 1].id, title: orderedCards[curIdx - 1].title } : null,
    next: curIdx < orderedCards.length - 1 ? { id: orderedCards[curIdx + 1].id, title: orderedCards[curIdx + 1].title } : null,
  } : null;

  useEffect(() => {
    const el = body.current;
    if (!el) return;
    const apply = () => setScale(scaleFor(el.clientWidth));
    apply();
    const raf = requestAnimationFrame(apply);
    if (typeof ResizeObserver !== "function") {
      window.addEventListener("resize", apply);
      return () => window.removeEventListener("resize", apply);
    }
    const ro = new ResizeObserver(apply);
    ro.observe(el);
    return () => { cancelAnimationFrame(raf); ro.disconnect(); };
  }, [docked, dockWidth]);

  useEffect(() => {
    const on = () => setBox((b) => (b ? fit(b) : b));
    window.addEventListener("resize", on);
    return () => window.removeEventListener("resize", on);
  }, []);

  useEffect(() => {
    if (!dragging) return;
    const move = (e: PointerEvent) => {
      if (dockDrag.current) {
        const hi = maxDockWidth ?? Math.round(window.innerWidth * 0.56);
        const nextW = clamp(dockDrag.current.width + (e.clientX - dockDrag.current.x), 300, Math.max(300, hi));
        setDockWidth(nextW);
        return;
      }
      const d = drag.current;
      if (d) setBox(resized(d.start, d.handle, e.clientX - d.x, e.clientY - d.y));
    };
    const end = () => { drag.current = null; dockDrag.current = null; setDragging(false); };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", end);
    window.addEventListener("pointercancel", end);
    window.addEventListener("blur", end);
    return () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", end);
      window.removeEventListener("pointercancel", end);
      window.removeEventListener("blur", end);
    };
  }, [dragging, setDockWidth, maxDockWidth]);

  useEffect(() => {
    let live = true;
    setHtml(undefined);
    loadCard(card.id).then((h) => live && setHtml(h));
    return () => { live = false; };
  }, [card.id]);

  const sendTheme = () =>
    frame.current?.contentWindow?.postMessage({ type: "atlas:theme", theme: dark ? "dark" : "light", lang: language, scale: cinemaRef.current ? 1 : scaleRef.current }, "*");
  const sendNav = () => {
    const nav = navPayloadRef.current;
    if (nav) frame.current?.contentWindow?.postMessage({ type: "atlas:nav", ...nav }, "*");
  };
  useEffect(() => { sendTheme(); }, [dark, language, scale, cinema, html]);
  useEffect(() => { sendNav(); }, [curIdx, orderedCards, html]);

  useEffect(() => {
    const on = (e: MessageEvent) => {
      if (e.source !== frame.current?.contentWindow) return;
      if (e.data && typeof e.data === "object" && (e.data as Record<string, unknown>).type === "atlas:close") { close(); return; }
      const msg = parseCardMessage(e.data);
      if (!msg) return;
      if (msg.type === "atlas:ready") { sendTheme(); sendNav(); }
      else if (msg.type === "atlas:height") { if (!cinema) setHeight(msg.height); }
      else if (msg.type === "atlas:cinema") setCinema(msg.action === "enter");
      else if (msg.type === "atlas:nav-card") { openCardRef.current?.(msg.id); }
      else if (msg.type === "atlas:playback") { /* the card has its own 放映 button */ }
      else if (msg.type === "atlas:step") {
        onStepRef.current?.({ step: msg.step, total: msg.total, title: msg.title, code: msg.code });
      } else {
        const s = selectionForId(graph, msg.target);
        if (s) {
          navigate(s);
          if (!dockedRef.current) close();
        }
      }
    };
    window.addEventListener("message", on);
    return () => window.removeEventListener("message", on);
  }, [graph, navigate, close, dark, language, cinema]);

  useEffect(() => {
    frame.current?.contentWindow?.postMessage({ type: "atlas:cinema", on: cinema }, "*");
  }, [cinema, html]);

  useEffect(() => {
    const on = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      e.stopImmediatePropagation();
      if (cinema) {
        frame.current?.contentWindow?.postMessage({ type: "atlas:cinema", on: false }, "*");
        setCinema(false);
      } else close();
    };
    window.addEventListener("keydown", on, true);
    return () => window.removeEventListener("keydown", on, true);
  }, [close, cinema]);

  const isDocked = docked && !cinema;

  return (
    <div className={`reader-backdrop${cinema ? " cinema" : isDocked ? " docked" : ""}`}
         style={isDocked ? { width: dockWidth } : undefined}
         onMouseDown={(e) => { if (e.target === e.currentTarget && !cinema && !isDocked) close(); }}>
      <div className={`reader${box && !cinema && !isDocked ? " sized" : ""}${cinema ? " cinema" : isDocked ? " docked" : ""}${dragging ? " dragging" : ""}`}
           ref={dialog} role={isDocked ? "region" : "dialog"}
           aria-modal={isDocked ? undefined : "true"} aria-label={card.title}
           style={cinema || isDocked ? undefined : box ? { left: box.x, top: box.y, width: box.w, height: box.h } : undefined}>
        {isDocked && (
          <div className="dock-resize" role="separator" aria-orientation="vertical" title={t("resizeCard")}
               onPointerDown={(e) => {
                 if (e.button !== 0) return;
                 e.preventDefault();
                 dockDrag.current = { x: e.clientX, width: dockWidth };
                 setDragging(true);
               }}
               onDoubleClick={() => resetDockWidth?.()} />
        )}
        {!cinema && !isDocked && HANDLES.map((handle) => (
          <div key={handle} className={`reader-grip ${handle}`} title={t("resizeCard")}
               onPointerDown={(e) => {
                 if (e.button !== 0 || !dialog.current) return;
                 e.preventDefault();
                 const r = dialog.current.getBoundingClientRect();
                 drag.current = { handle, x: e.clientX, y: e.clientY, start: { x: r.left, y: r.top, w: r.width, h: r.height } };
                 setDragging(true);
                 e.currentTarget.setPointerCapture(e.pointerId);
               }}
               onPointerUp={(e) => {
                 drag.current = null;
                 setDragging(false);
                 if (e.currentTarget.hasPointerCapture?.(e.pointerId)) e.currentTarget.releasePointerCapture(e.pointerId);
               }}
               onLostPointerCapture={() => { drag.current = null; setDragging(false); }}
               onDoubleClick={() => setBox(null)} />
        ))}
        <header className="reader-head">
          <div>
            <div className="eyebrow">
              {card.kind ? <span className={`kind-pill ${card.kind}`}>{t(KIND_KEY[card.kind])}</span> : t("explanations")}
              {card.context?.role && <span className="gps-role">{card.context.role}</span>}
              {card.state && <span className="badge warn">{t(card.state === "orphan" ? "orphan" : "stale")}</span>}
              <div className="reader-actions">
                {curIdx > 0 && openCard && (
                  <button type="button" className="chip nav-chip" onClick={() => openCard(orderedCards[curIdx - 1].id)}>{t("prevCard")}</button>
                )}
                {curIdx >= 0 && curIdx < orderedCards.length - 1 && openCard && (
                  <button type="button" className="chip nav-chip" onClick={() => openCard(orderedCards[curIdx + 1].id)}>{t("nextCard")}</button>
                )}
                <button type="button" className="chip mode-chip" onClick={() => setDocked(!docked)}>
                  {t(docked ? "floatReader" : "dockReader")}
                </button>
              </div>
            </div>
            <h2>{card.title}</h2>
            {(() => {
              const gpsTour = activeTour?.tour ?? graph.tours.find((tr) => tr.steps.some((st) => st.card === card.id));
              if (gpsTour) {
                return (
                  <div className="gps-bar">
                    <div className="gps-steps">
                      <span className="gps-tour-name">{gpsTour.title}</span>
                      {gpsTour.steps.map((st, idx) => {
                        const isCur = st.card === card.id || (activeTour?.tour.id === gpsTour.id && idx === activeTour.step);
                        const label = `${idx}. ${anchorLabel(graph, st.at)}`;
                        return (
                          <button key={`${st.at}-${idx}`} type="button"
                                  className={`gps-step${isCur ? " on" : ""}`}
                                  disabled={!st.card || (!jumpTourCard && !openCard)}
                                  onClick={() => {
                                    if (!st.card) return;
                                    if (activeTour?.tour.id === gpsTour.id && jumpTourCard) jumpTourCard(idx, st.card);
                                    else openCard?.(st.card);
                                  }}
                                  title={st.text}>
                            {label}
                          </button>
                        );
                      })}
                    </div>
                  </div>
                );
              }
              if (orderedCards.length > 1) {
                return (
                  <div className="gps-bar">
                    <div className="gps-steps">
                      {orderedCards.map((c, idx) => (
                        <button key={c.id} type="button"
                                className={`gps-step${c.id === card.id ? " on" : ""}`}
                                onClick={() => openCard?.(c.id)}
                                title={c.title}>
                          {c.kind === "blueprint" ? "0. 主骨架" : `★ ${idx}`}
                        </button>
                      ))}
                    </div>
                  </div>
                );
              }
              return <p className="muted">{card.summary}</p>;
            })()}
            <div className="reader-anchors">
              <span className="muted">{t("explains")}</span>
              {card.anchors.map((a) => {
                const s = selectionForId(graph, a);
                return <button key={a} className={`chip${card.stale_nodes?.includes(a) ? " warn" : ""}`} disabled={!s}
                               onClick={() => { if (s) { navigate(s); if (!isDocked) close(); } }} title={a}>{anchorLabel(graph, a)}</button>;
              })}
            </div>
          </div>
          <button className="close" onClick={close} aria-label={t("close")}>×</button>
        </header>
        <div className="reader-body" ref={body}>
          {html === undefined ? <div className="muted">…</div>
            : html === null ? <div className="muted">{t("cardUnavailable")}</div>
            : <iframe ref={frame} className="reader-frame" title={card.title} sandbox="allow-scripts" allow="autoplay" srcDoc={html}
                      style={{ height: cinema ? "100%" : height }}
                      onLoad={() => {
                        sendTheme();
                        sendNav();
                        frame.current?.contentWindow?.postMessage({ type: "atlas:cinema", on: cinema }, "*");
                      }} />}
        </div>
      </div>
    </div>
  );
}
