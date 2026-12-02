import test from "node:test";
import assert from "node:assert/strict";
import { computePaneSizing } from "../src/paneLayout.ts";

test("QHD 2560x1440 gives generous balanced left and right panes with center map room", () => {
  const s = computePaneSizing({
    viewport: { w: 2560, h: 1440 },
    hasLeft: true,
    hasRight: true,
    unitPanel: true,
    dockRatio: null,
    panelRatio: null,
    unitPanelRatio: null,
  });
  assert.ok(s.dockWidth >= 800 && s.dockWidth <= 900, `dockWidth=${s.dockWidth}`);
  assert.ok(s.panelWidth >= 860 && s.panelWidth <= 960, `panelWidth=${s.panelWidth}`);
  const center = 2560 - s.dockWidth - s.panelWidth;
  assert.ok(center >= 750, `center=${center}`);
});

test("laptop 1280x720 and narrow split windows never collide left and right panes", () => {
  for (const viewport of [{ w: 1280, h: 720 }, { w: 1024, h: 900 }, { w: 900, h: 1080 }]) {
    const s = computePaneSizing({
      viewport,
      hasLeft: true,
      hasRight: true,
      unitPanel: true,
      dockRatio: null,
      panelRatio: null,
      unitPanelRatio: null,
    });
    const center = viewport.w - s.dockWidth - s.panelWidth - 24;
    assert.ok(center >= 180, `${viewport.w}x${viewport.h}: center=${center}`);
    assert.ok(s.dockWidth >= 240 && s.panelWidth >= 220);
  }
});

test("ultrawide 3440x1440 caps auto pane widths cleanly while preserving proportional drag", () => {
  const auto = computePaneSizing({
    viewport: { w: 3440, h: 1440 },
    hasLeft: true,
    hasRight: true,
    unitPanel: true,
    dockRatio: null,
    panelRatio: null,
    unitPanelRatio: null,
  });
  assert.ok(auto.dockWidth <= 1040 && auto.dockWidth >= 960, `dockWidth=${auto.dockWidth}`);
  assert.ok(auto.panelWidth <= 1080 && auto.panelWidth >= 1000, `panelWidth=${auto.panelWidth}`);

  // Manual ratio scales proportionally across browser resize
  const draggedBig = computePaneSizing({
    viewport: { w: 2560, h: 1440 },
    hasLeft: true,
    hasRight: true,
    unitPanel: true,
    dockRatio: 0.36,
    panelRatio: null,
    unitPanelRatio: 0.34,
  });
  const draggedSmall = computePaneSizing({
    viewport: { w: 1920, h: 1080 },
    hasLeft: true,
    hasRight: true,
    unitPanel: true,
    dockRatio: 0.36,
    panelRatio: null,
    unitPanelRatio: 0.34,
  });
  assert.equal(draggedBig.dockWidth, Math.round(2560 * 0.36));
  assert.equal(draggedSmall.dockWidth, Math.round(1920 * 0.36));
});
