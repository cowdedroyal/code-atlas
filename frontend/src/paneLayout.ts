/**
 * Compute responsive widths for the left docked explainer card and right detail/code panel
 * based on the browser viewport dimensions and aspect ratio (`w / h`).
 *
 * Manual drags are stored as fractions of viewport width so resizing or moving the browser
 * between displays keeps the user's chosen proportion; passing `null` restores auto-fit.
 */

export interface ViewportSize {
  w: number;
  h: number;
}

export interface PaneSizingInput {
  viewport: ViewportSize;
  hasLeft: boolean;
  hasRight: boolean;
  unitPanel: boolean;
  dockRatio: number | null;
  panelRatio: number | null;
  unitPanelRatio: number | null;
}

export interface PaneSizing {
  dockWidth: number;
  panelWidth: number;
  maxDockWidth: number;
  maxPanelWidth: number;
  aspect: number;
}

const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, v));

function lerp(a: number, b: number, t: number): number {
  return a + (b - a) * clamp(t, 0, 1);
}

/**
 * Target fraction of viewport width when auto-sizing.
 * - Tall/narrow viewports (`aspect < 1.35`): tighten panes so the middle map stays usable.
 * - Standard 16:10 / 16:9 desktops (`1.35 <= aspect <= 2.0`): generous ~1/3 · 1/3 · 1/3 split
 *   that scales comfortably from laptops (1280px) up to QHD/4K monitors (2560px+).
 * - Ultrawide viewports (`aspect > 2.0`): slightly lower percentage with generous px caps so
 *   lines stay readable while the map gets wide breathing room.
 */
function autoDockRatio(w: number, aspect: number, hasRight: boolean): number {
  const sizeBoost = clamp((w - 1280) / 1280, 0, 1); // 0 at 1280px -> 1 at 2560px+
  let ratio: number;
  if (aspect < 1.35) {
    ratio = lerp(0.27, 0.30, (aspect - 0.8) / 0.55);
  } else if (aspect <= 2.05) {
    ratio = lerp(0.305, 0.325, sizeBoost);
  } else {
    ratio = lerp(0.32, 0.295, (aspect - 2.05) / 0.75);
  }
  if (!hasRight) ratio += 0.035;
  return ratio;
}

function autoRightRatio(w: number, aspect: number, hasLeft: boolean, unitPanel: boolean): number {
  const sizeBoost = clamp((w - 1280) / 1280, 0, 1);
  let ratio: number;
  if (aspect < 1.35) {
    ratio = unitPanel ? lerp(0.31, 0.33, (aspect - 0.8) / 0.55) : lerp(0.28, 0.30, (aspect - 0.8) / 0.55);
  } else if (aspect <= 2.05) {
    ratio = unitPanel ? lerp(0.335, 0.355, sizeBoost) : lerp(0.305, 0.325, sizeBoost);
  } else {
    ratio = unitPanel ? lerp(0.345, 0.315, (aspect - 2.05) / 0.75) : lerp(0.32, 0.295, (aspect - 2.05) / 0.75);
  }
  if (!hasLeft) ratio += 0.035;
  return ratio;
}

export function computePaneSizing(input: PaneSizingInput): PaneSizing {
  const w = Math.max(320, Math.round(input.viewport.w));
  const h = Math.max(240, Math.round(input.viewport.h));
  const aspect = w / h;

  const minDock = Math.min(320, Math.max(240, Math.round(w * 0.26)));
  const minPanel = Math.min(280, Math.max(220, Math.round(w * 0.24)));
  // Always keep a readable map channel between the left and right panes (plus outer 12px margins).
  const minCenter = Math.max(180, Math.round(w * (aspect < 1.35 ? 0.22 : 0.24)));

  const hardMaxDock = Math.max(minDock, Math.round(w * (input.hasRight ? 0.48 : 0.56)));
  const hardMaxPanel = Math.max(minPanel, Math.round(w * (input.hasLeft ? 0.48 : 0.56)));

  const autoMaxDock = input.hasRight ? 1040 : 1120;
  const autoMaxPanel = input.unitPanel ? (input.hasLeft ? 1080 : 1160) : (input.hasLeft ? 1000 : 1100);

  const desiredDock = input.dockRatio !== null
    ? Math.round(w * input.dockRatio)
    : Math.min(autoMaxDock, Math.round(w * autoDockRatio(w, aspect, input.hasRight)));

  const activeRightRatio = input.unitPanel ? input.unitPanelRatio : input.panelRatio;
  const desiredPanel = activeRightRatio !== null
    ? Math.round(w * activeRightRatio)
    : Math.min(autoMaxPanel, Math.round(w * autoRightRatio(w, aspect, input.hasLeft, input.unitPanel)));

  let dockWidth = clamp(desiredDock, minDock, hardMaxDock);
  let panelWidth = clamp(desiredPanel, minPanel, hardMaxPanel);

  // When both panes are visible, guarantee they never collide with each other or crush the map.
  if (input.hasLeft && input.hasRight) {
    const budget = Math.max(minDock + minPanel, w - minCenter - 24);
    if (dockWidth + panelWidth > budget) {
      const scale = budget / (dockWidth + panelWidth);
      dockWidth = Math.max(minDock, Math.floor(dockWidth * scale));
      panelWidth = Math.max(minPanel, Math.floor(panelWidth * scale));
    }
  }

  const maxDockWidth = input.hasRight
    ? Math.max(minDock, Math.min(hardMaxDock, w - panelWidth - minCenter - 24))
    : hardMaxDock;
  const maxPanelWidth = input.hasLeft
    ? Math.max(minPanel, Math.min(hardMaxPanel, w - dockWidth - minCenter - 24))
    : hardMaxPanel;

  return { dockWidth, panelWidth, maxDockWidth, maxPanelWidth, aspect };
}
