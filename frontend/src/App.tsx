import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import MapView, { fitView, type ViewState } from "./MapView";
import Panel, { type ActiveSpotlight } from "./Panel";
import Search from "./Search";
import { TourBar, TourMenu } from "./Tour";
import { BriefsMenu, ExplainerReader, type StepSyncEvent } from "./Explainers";
import { loadChunk, loadGraph, loadSearch } from "./data";
import { buildSpineOverlay, selectionForId, sortedExplainers } from "./explainerLinks";
import { computePaneSizing } from "./paneLayout";
import { EDGE_COLOR, ROLE_COLOR, ROLES } from "./palette";
import { t, type Key } from "./i18n";
import type { Chunk, Explainer, Graph, Level, LevelLock, Selection } from "./types";

function useWindowSize() {
  const [size, setSize] = useState({ w: window.innerWidth, h: window.innerHeight });
  useEffect(() => {
    const on = () => setSize({ w: window.innerWidth, h: window.innerHeight });
    window.addEventListener("resize", on);
    window.visualViewport?.addEventListener("resize", on);
    return () => {
      window.removeEventListener("resize", on);
      window.visualViewport?.removeEventListener("resize", on);
    };
  }, []);
  return size;
}

export default function App() {
  const [graph, setGraph] = useState<Graph | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [chunks, setChunks] = useState<Map<number, Chunk>>(new Map());
  const [selection, setSelection] = useState<Selection>(null);
  const selectionRef = useRef<Selection>(null);
  selectionRef.current = selection;
  const [level, setLevel] = useState<Level>(0);
  const [levelLock, setLevelLock] = useState<LevelLock | null>(null);
  // Ratios of viewport width; `null` lets `computePaneSizing` adapt automatically to browser dimensions & aspect ratio.
  const [panelRatio, setPanelRatio] = useState<number | null>(null);
  const [unitPanelRatio, setUnitPanelRatio] = useState<number | null>(null);
  const [docked, setDocked] = useState(true);
  const [dockRatio, setDockRatio] = useState<number | null>(null);
  const [spineOnly, setSpineOnly] = useState(true);
  const [reading, setReading] = useState<Explainer | null>(null);
  const [spotlight, setSpotlight] = useState<ActiveSpotlight | null>(null);
  const [savedSpot, setSavedSpot] = useState<{ selection: Selection; spotlight: ActiveSpotlight | null } | null>(null);
  const [dark, setDark] = useState(() => localStorage.getItem("codeatlas-theme") === "dark" ||
    (!localStorage.getItem("codeatlas-theme") && window.matchMedia("(prefers-color-scheme: dark)").matches));
  useEffect(() => { document.documentElement.dataset.theme = dark ? "dark" : "light"; }, [dark]);
  const size = useWindowSize();
  const unitPanel = Boolean(spotlight?.units?.length);
  const paneSizing = useMemo(() => computePaneSizing({
    viewport: size,
    hasLeft: Boolean(reading && docked),
    hasRight: Boolean(selection),
    unitPanel,
    dockRatio,
    panelRatio,
    unitPanelRatio,
  }), [size, reading, docked, selection, unitPanel, dockRatio, panelRatio, unitPanelRatio]);
  const actualDockWidth = paneSizing.dockWidth;
  const actualPanelWidth = paneSizing.panelWidth;
  const [vs, setVs] = useState<ViewState>({ target: [0, 0, 0], zoom: 0 });

  useEffect(() => {
    loadGraph().then((g) => {
      setGraph(g);
      const root = g.regions.find((r) => r.parent === null)!;
      setVs({ ...fitView(root.box, size), transitionDuration: 0 });
    }).catch((e) => setError(String(e)));
  }, []);

  const spine = useMemo(() => (graph ? buildSpineOverlay(graph) : undefined), [graph]);
  const orderedCards = useMemo(() => sortedExplainers(graph?.explainers), [graph]);

  const requestChunks = useCallback((ids: number[]) => {
    Promise.all(ids.map((i) => loadChunk(i).then((c) => [i, c] as const))).then((loaded) => {
      setChunks((prev) => {
        const next = new Map(prev);
        for (const [i, c] of loaded) next.set(i, c);
        return next;
      });
    });
  }, []);

  const navigateWithInsets = useCallback((s: Selection, keepSpotlight = false, leftReserve = 0) => {
    selectionRef.current = s;
    if (!keepSpotlight) setSpotlight(null);
    if (!graph || !s) return setSelection(s);
    setSelection(s);
    const free = { top: 64, left: leftReserve, right: actualPanelWidth + 24, bottom: 80 };
    if (s.type === "region") setVs(fitView(graph.regions[s.index].box, size, 0.88, free));
    else if (s.type === "file") {
      requestChunks([graph.files[s.index].chunk]);
      setVs(fitView(graph.files[s.index].box, size, 0.52, free));
    } else {
      const f = graph.files[s.file];
      requestChunks([f.chunk]);
      setVs(fitView(f.box, size, 0.58, free));
      loadSearch().then((rows) => {
        const current = selectionRef.current;
        if (current?.type !== "symbol" || current.id !== s.id) return;
        const hit = rows.find((x) => x[3] === s.id);
        if (!hit) return;
        const box = [hit[4], hit[5], hit[6], hit[7]] as [number, number, number, number];
        const availW = Math.max(160, size.w - free.left - free.right);
        if (box[2] * Math.min(availW / f.box[2], size.h / f.box[3]) * 0.58 < 90) setVs(fitView(box, size, 0.32, free));
      });
    }
  }, [graph, size, requestChunks, actualPanelWidth]);

  const navigate = useCallback((s: Selection) => {
    navigateWithInsets(s, Boolean(reading && docked), reading && docked ? actualDockWidth + 24 : 0);
  }, [navigateWithInsets, reading, docked, actualDockWidth]);

  const [tourAt, setTourAt] = useState<{ i: number; step: number } | null>(null);
  const goStep = useCallback((i: number, step: number) => {
    if (!graph) return;
    setSpotlight(null);
    const tour = graph.tours[i], s = tour.steps[step];
    setTourAt({ i, step });
    const r = s.ref;
    const frame = (x: typeof s) => (x.ref.t === "symbol" ? graph.files[x.ref.file].box : x.box);
    if (r.t === "symbol") {
      setSelection({ type: "symbol", id: r.id, file: r.file });
      requestChunks([graph.files[r.file].chunk]);
    } else setSelection(r.t === "file" ? { type: "file", index: r.i } : { type: "region", index: r.i });
    const cur = frame(s);
    const prev = step > 0 ? frame(tour.steps[s.from ?? step - 1] ?? tour.steps[step - 1]) : null;
    const free = { top: 60, left: reading && docked ? actualDockWidth + 24 : 0, right: actualPanelWidth + 24, bottom: 200 };
    if (prev) {
      const x0 = Math.min(cur[0], prev[0]), y0 = Math.min(cur[1], prev[1]);
      const x1 = Math.max(cur[0] + cur[2], prev[0] + prev[2]), y1 = Math.max(cur[1] + cur[3], prev[1] + prev[3]);
      if (x1 - x0 <= cur[2] * 6 && y1 - y0 <= cur[3] * 6) return setVs(fitView([x0, y0, x1 - x0, y1 - y0], size, 0.85, free));
    }
    setVs(fitView(cur, size, 0.75, free));
  }, [graph, size, requestChunks, actualPanelWidth, reading, docked, actualDockWidth]);

  const closeReader = useCallback(() => {
    setReading(null);
    setSpotlight(null);
  }, []);

  const openExplainer = useCallback((c: Explainer) => {
    setReading(c);
  }, []);

  const openCard = useCallback((id: string) => {
    const c = graph?.explainers?.find((x) => x.id === id);
    if (c) setReading(c);
  }, [graph]);

  const handleStepSync = useCallback((ev: StepSyncEvent) => {
    if (!graph || !reading) return;
    const codeAtoms = reading.anchors.filter((a) => !a.startsWith("region:"));
    const fallbackTarget = codeAtoms.length
      ? codeAtoms[Math.min(ev.step, codeAtoms.length - 1)]
      : reading.anchors[Math.min(ev.step, Math.max(0, reading.anchors.length - 1))];
    const targetId = ev.code?.target || fallbackTarget;
    if (!targetId) return;
    const sel = selectionForId(graph, targetId);
    if (!sel) return;
    setSavedSpot(null);
    if (ev.code?.units?.length) {
      const unitChunkIds = new Set<number>();
      for (const u of ev.code.units) {
        const uSel = selectionForId(graph, u.target);
        if (uSel?.type === "file") unitChunkIds.add(graph.files[uSel.index].chunk);
        else if (uSel?.type === "symbol") unitChunkIds.add(graph.files[uSel.file].chunk);
      }
      if (unitChunkIds.size) requestChunks([...unitChunkIds]);
    }
    setSpotlight({
      stepTitle: ev.title,
      units: ev.code?.units,
      ranges: ev.code?.ranges,
      blocks: ev.code?.blocks,
      skips: ev.code?.skips,
      note: ev.code?.note,
    });
    if (docked) {
      navigateWithInsets(sel, true, actualDockWidth + 24);
    }
  }, [graph, reading, docked, actualDockWidth, navigateWithInsets]);

  const jumpFromTerm = useCallback((target: string) => {
    if (!graph) return;
    const sel = selectionForId(graph, target);
    if (!sel) return;
    if (selection && spotlight) {
      setSavedSpot({ selection, spotlight });
    }
    navigateWithInsets(sel, false, reading && docked ? actualDockWidth + 24 : 0);
  }, [graph, selection, spotlight, navigateWithInsets, reading, docked, actualDockWidth]);

  if (error) return <div className="splash">{error}</div>;
  if (!graph) return <div className="splash">{t("loading")}</div>;
  const root = graph.regions.find((r) => r.parent === null)!;
  const m = graph.meta;
  const activeTour = tourAt ? { tour: graph.tours[tourAt.i], step: tourAt.step } : null;

  return (
    <div className="app">
      <MapView graph={graph} chunks={chunks} requestChunks={requestChunks} viewState={vs} setViewState={setVs}
               size={size} selection={selection} select={(s) => {
                 if (s && selection && spotlight) setSavedSpot({ selection, spotlight });
                 setSpotlight(null);
                 setSelection(s);
               }}
               onLevel={setLevel} levelLock={levelLock} tour={activeTour} dark={dark}
               spine={spine} spineOnly={spineOnly} activeCardId={reading?.id ?? null} openCard={openExplainer} />
      <header className="top">
        <div className="brand"><strong>{m.repo}</strong><span className="muted mono">{m.commit?.slice(0, 7)}</span></div>
        <Search graph={graph} navigate={navigate} />
        {orderedCards.length > 0 && (
          <button className={`fit guide-cta${reading ? " active" : ""}`}
                  onClick={() => { setDocked(true); setReading(reading ?? orderedCards[0]); }}>
            {t("startGuide")}
          </button>
        )}
        {spine?.hasSpine && (
          <button className={`fit spine-toggle${spineOnly ? " on" : ""}`} aria-pressed={spineOnly}
                  title={t("spineFilterHint")} onClick={() => setSpineOnly((v) => !v)}>
            {t("spineFilter")}
          </button>
        )}
        <ol className="levels">
          {(["level0", "level1", "level2"] as Key[]).map((k, i) => (
            <li key={k} className={i === level ? "on" : ""}>
              <button aria-pressed={i === level} title={t("chooseLevelHint")}
                      onClick={() => setLevelLock({ level: i as Level, zoom: vs.zoom })}>L{i} {t(k)}</button>
            </li>
          ))}
        </ol>
        <button className={`fit level-lock${levelLock ? " locked" : ""}`} aria-pressed={!!levelLock}
                title={t(levelLock ? "unlockLevelHint" : "lockLevelHint")}
                onClick={() => setLevelLock((prev) => prev ? null : { level, zoom: vs.zoom })}>
          {levelLock ? `L${levelLock.level} ${t("locked")}` : t("lockLevel")}
        </button>
        <TourMenu graph={graph} start={(i) => goStep(i, 0)} />
        <BriefsMenu graph={graph} open={openExplainer} />
        <button className="fit" onClick={() => { setDark((v) => !v); localStorage.setItem("codeatlas-theme", dark ? "light" : "dark"); }}>
          {t(dark ? "lightMode" : "darkMode")}</button>
        <button className="fit" onClick={() => {
          setSelection(null);
          setSpotlight(null);
          setVs(fitView(root.box, size, 0.9, { left: reading && docked ? actualDockWidth + 24 : 0, top: 64, bottom: 40 }));
        }}>{t("fit")}</button>
      </header>
      {activeTour && (!reading || !docked) && <TourBar graph={graph} tour={activeTour.tour} step={activeTour.step} go={(s) => goStep(tourAt!.i, s)}
                              exit={() => setTourAt(null)} paused={Boolean(reading && !docked)}
                              openCard={openCard} />}
      <footer className="legend" style={activeTour || (reading && docked) ? { display: "none" } : undefined}>
        <div className="legend-row">
          <span className="legend-title">{t("roles")}</span>
          {ROLES.map((r) => <span key={r} className="item"><span className="swatch" style={{ background: ROLE_COLOR[r] }} />{t(r as Key)}</span>)}
        </div>
        <div className="legend-row">
          <span className="legend-title">{t("edges")}</span>
          {["calls", "instantiates", "inherits", "references", "imports"].map((e) => (
            <span key={e} className="item"><span className="swatch line" style={{ background: EDGE_COLOR[e] }} />{e}</span>
          ))}
          {graph.relations.length > 0 && (
            <span className="item"><span className="swatch line" style={{ background: "#0b0b0b", height: 3 }} />{t("semantic")}</span>
          )}
          <span className="muted stats">
            {m.files_mapped} {t("files")} · {m.symbols} {t("symbols")} · {t("assets")}: {Object.values(m.assets).reduce((a, b) => a + b, 0)}
          </span>
        </div>
      </footer>
      {selection && <Panel graph={graph} chunks={chunks} selection={selection} navigate={navigate}
                           close={() => { setSelection(null); setSpotlight(null); setSavedSpot(null); }}
                           width={actualPanelWidth} maxWidth={paneSizing.maxPanelWidth}
                           setWidth={(w) => (unitPanel ? setUnitPanelRatio : setPanelRatio)(w / Math.max(1, size.w))}
                           resetWidth={() => (unitPanel ? setUnitPanelRatio(null) : setPanelRatio(null))}
                           openCard={openExplainer} spotlight={spotlight}
                           jumpFromTerm={jumpFromTerm}
                           returnBookmark={savedSpot ? {
                             label: "",
                             restore: () => {
                               const prev = savedSpot;
                               setSavedSpot(null);
                               setSpotlight(prev.spotlight);
                               navigateWithInsets(prev.selection, true, reading && docked ? actualDockWidth + 24 : 0);
                             },
                           } : null} />}
      {reading && <ExplainerReader card={reading} graph={graph} dark={dark}
                                   docked={docked} setDocked={setDocked}
                                   dockWidth={actualDockWidth} maxDockWidth={paneSizing.maxDockWidth}
                                   setDockWidth={(w) => setDockRatio(w / Math.max(1, size.w))}
                                   resetDockWidth={() => setDockRatio(null)}
                                   close={closeReader} navigate={navigate} onStep={handleStepSync}
                                   activeTour={activeTour} openCard={openCard}
                                   jumpTourCard={tourAt ? (stepIdx, cid) => { goStep(tourAt.i, stepIdx); openCard(cid); } : undefined} />}
    </div>
  );
}
