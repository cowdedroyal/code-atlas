import assert from "node:assert/strict";
import test from "node:test";
import { buildSpotlightFolds, buildUnitCleanFolds, foldedCodeRows } from "../src/codeFolds.ts";

test("declaration bodies become expandable folds without renumbering module code", () => {
  const lines = ['app = create()', '@app.command()', 'def run():', '    body()', '    finish()', '', 'app()'];
  const fold = { from: 4, to: 5, name: 'run', id: 'cli.py#run' };
  const rows = foldedCodeRows(lines, 1, [fold]);
  assert.deepEqual(rows.filter(r => r.kind === 'line').map(r => r.n), [1, 2, 3, 6, 7]);
  assert.deepEqual(rows[3], { kind: 'fold', fold });
  assert.equal(foldedCodeRows(lines, 1, []).length, 7);
});
test("long folded bodies do not hide later top-level execution behind a source line limit", () => {
  const lines = ['def run():', ...Array(1000).fill('    body()'), 'app()'];
  const rows = foldedCodeRows(lines, 1, [{ from: 2, to: 1001, name: 'run', id: 'run' }]);
  assert.equal(rows.length, 3);
  assert.deepEqual(rows.at(-1), { kind: 'line', n: 1002, text: 'app()' });
});


test("buildSpotlightFolds preserves enclosing class/method signatures and folds noisy gaps", () => {
  const symbols = [
    { id: "engine.py#Engine", name: "Engine", kind: "class", start: 20, end: 220 },
    { id: "engine.py#Engine._helper", name: "_helper", kind: "method", start: 25, end: 90 },
    { id: "engine.py#Engine.step", name: "step", kind: "method", start: 95, end: 180 },
    { id: "engine.py#Engine.close", name: "close", kind: "method", start: 185, end: 220 },
  ];
  const folds = buildSpotlightFolds(240, [[130, 142]], symbols, 3);
  // Header lines 20-21 (class Engine) and 95-96 (def step) plus 127-145 stay unfolded; noisy surrounding blocks fold.
  const isFolded = (ln) => folds.some((f) => ln >= f.from && ln <= f.to);
  assert.equal(isFolded(1), true);
  assert.equal(isFolded(20), false);   // class Engine header kept!
  assert.equal(isFolded(50), true);    // _helper body folded!
  assert.equal(isFolded(95), false);   // def step header kept!
  assert.equal(isFolded(110), true);   // setup lines before 127 folded!
  assert.equal(isFolded(135), false);  // core spotlight lines visible!
  assert.equal(isFolded(200), true);   // trailing close() method folded!
  assert.ok(folds.some((f) => f.name.includes("_helper")));
});


test("virtual inline callouts and inner noise skips preserve exact source line numbers", () => {
  const lines = Array.from({ length: 30 }, (_, i) => `line_${i + 1}`);
  const skips = [{ from: 12, to: 15, reason: "静态类型检查" }];
  const folds = buildSpotlightFolds(30, [[10, 10], [16, 18]], [], 1, skips);
  const callouts = [
    { line: 10, end: 10, label: "① 开启主循环", body: "每一圈问一次模型" },
    { line: 16, end: 18, label: "② 组装安检列表", body: "合并两处安检函数" },
  ];
  const rows = foldedCodeRows(lines, 1, folds, callouts);
  const calloutRows = rows.filter((r) => r.kind === "callout");
  assert.equal(calloutRows.length, 2);
  assert.equal(calloutRows[0].label, "① 开启主循环");
  const noiseFold = rows.find((r) => r.kind === "fold" && r.fold.noise);
  assert.ok(noiseFold, "expected inner noise fold between line 10 and line 16");
  // Line 16 right after callout #2 still carries its exact 1-based line number 16!
  const idxCo2 = rows.findIndex((r) => r.kind === "callout" && r.line === 16);
  assert.deepEqual(rows[idxCo2 + 1], { kind: "line", n: 16, text: "line_16" });
});


test("buildUnitCleanFolds keeps header and return intact while folding huge docstrings and child methods", () => {
  const fnLines = [
    "@classmethod",
    "async def run(cls, agent, input) -> RunResult:",
    '    """Run workflow.',
    "",
    "    Args:",
    "        agent: starting agent",
    "        input: user message",
    "        max_turns: turn cap",
    "        hooks: lifecycle hooks",
    '    """',
    "    runner = DEFAULT_RUNNER",
    "    return await runner.run(agent, input)",
  ];
  const folds = buildUnitCleanFolds(fnLines.join("\n"), 1, fnLines.length, [], [], { header_end: 2, doc_span: [4, 10] });
  assert.equal(folds.length, 1);
  assert.equal(folds[0].doc, true);
  const rows = foldedCodeRows(fnLines, 1, folds);
  const visibleLineNums = rows.filter((r) => r.kind === "line").map((r) => r.n);
  // Decorator (1), def (2), 1st summary line (3), body (11), and `return` (12) are ALL visible!
  assert.ok(visibleLineNums.includes(1));
  assert.ok(visibleLineNums.includes(2));
  assert.ok(visibleLineNums.includes(3));
  assert.ok(visibleLineNums.includes(12));

  // Class minimal unit folds child method bodies purely via AST `header_end` while keeping class fields & method headers intact
  const clsLines = [
    "class Box:",
    "    count: int = 0",
    "    def open(self):",
    "        a = 1",
    "        b = 2",
    "        c = 3",
    "        return a + b + c",
  ];
  const clsFolds = buildUnitCleanFolds(clsLines.join("\n"), 1, clsLines.length, [
    { id: "box.py#Box.open", name: "open", kind: "method", start: 3, end: 7, header_end: 3 },
  ]);
  assert.equal(clsFolds.length, 1);
  assert.equal(clsFolds[0].childUnit, true);
  assert.deepEqual([clsFolds[0].from, clsFolds[0].to], [4, 7]);
});


test("decorated child methods keep both @decorator and def signature visible via AST header_end, and 1800-line god functions keep return", () => {
  const decCls = [
    "class Spider:",
    "    name = 'demo'",
    "    @property",
    "    def running(self) -> bool:  # type: ignore",
    "        flag = True",
    "        return flag",
  ];
  const clsFolds = buildUnitCleanFolds(decCls.join("\n"), 1, decCls.length, [
    { id: "s.py#Spider.running", name: "running", kind: "method", start: 3, end: 6, header_end: 4 },
  ]);
  const clsRows = foldedCodeRows(decCls, 1, clsFolds);
  const visCls = clsRows.filter((r) => r.kind === "line").map((r) => r.n);
  // Both line 3 (`@property`) AND line 4 (`def running...`) remain visible!
  assert.deepEqual(visCls, [1, 2, 3, 4]);

  // 1,800-line flat god function (`_run_impl`): keeps `def` header + `focusRange` + bottom `return RunResult(...)`!
  const godFn = [
    "async def _run_impl(cls, agent, input):",
    ...Array.from({ length: 1798 }, (_, i) => `    step_${i + 2} = ${i + 2}`),
    "    return RunResult(final_output='done')",
  ];
  const godFolds = buildUnitCleanFolds(godFn.join("\n"), 1, 1800, [], [[950, 952]], { body_start: 2 });
  const godRows = foldedCodeRows(godFn, 1, godFolds);
  assert.ok(godRows.length < 130, `expected compact row count < 130, got ${godRows.length}`);
  const visGod = new Set(godRows.filter((r) => r.kind === "line").map((r) => r.n));
  assert.ok(visGod.has(1), "top signature line 1 must stay visible");
  assert.ok(visGod.has(951), "middle focus_line 951 must stay visible");
  assert.ok(visGod.has(1800), "bottom `return RunResult(...)` at line 1800 MUST stay visible!");
});
