import test from "node:test";
import assert from "node:assert/strict";
import { explainersFor, parseCardMessage, selectionForId } from "../src/explainerLinks.ts";

const graph = {
  regions: [{ id: "region:root" }, { id: "region:domain" }],
  files: [{ id: "app/models.py" }, { id: "main.py" }],
  explainers: [
    { id: "a", anchors: ["app/models.py#User", "region:domain"] },
    { id: "b", anchors: ["main.py"] },
    { id: "c", anchors: ["app/models.py#User.greet"] },
  ],
};

test("a file shows the cards on its symbols, a symbol the ones on its members, a region only its own", () => {
  const ids = (sel) => explainersFor(graph, sel).map((c) => c.id);
  assert.deepEqual(ids({ type: "file", index: 0 }), ["a", "c"]);
  assert.deepEqual(ids({ type: "file", index: 1 }), ["b"]);
  assert.deepEqual(ids({ type: "symbol", id: "app/models.py#User", file: 0 }), ["a", "c"]);
  assert.deepEqual(ids({ type: "symbol", id: "app/models.py#User.greet", file: 0 }), ["a", "c"]);  // a card on the class covers its methods
  assert.deepEqual(ids({ type: "symbol", id: "app/models.py#User.greeting", file: 0 }), ["a"]);  // but not a sibling that merely shares a prefix
  assert.deepEqual(ids({ type: "region", index: 1 }), ["a"]);
  assert.deepEqual(ids({ type: "region", index: 0 }), []);
  assert.deepEqual(ids(null), []);
  assert.deepEqual(explainersFor({ ...graph, explainers: undefined }, { type: "file", index: 0 }), []);
});

test("anchors and atlas:// targets resolve to selections; unknown ones do not", () => {
  assert.deepEqual(selectionForId(graph, "region:domain"), { type: "region", index: 1 });
  assert.deepEqual(selectionForId(graph, "main.py"), { type: "file", index: 1 });
  assert.deepEqual(selectionForId(graph, "app/models.py#User.greet"), { type: "symbol", id: "app/models.py#User.greet", file: 0 });
  assert.equal(selectionForId(graph, "nope.py"), null);
  assert.equal(selectionForId(graph, "region:ghost"), null);
});

test("only well-formed card messages are accepted, with heights clamped", () => {
  assert.deepEqual(parseCardMessage({ type: "atlas:ready", kit: 1 }), { type: "atlas:ready", kit: 1 });
  assert.deepEqual(parseCardMessage({ type: "atlas:height", height: 99999 }), { type: "atlas:height", height: 20000 });
  assert.deepEqual(parseCardMessage({ type: "atlas:open", target: "a.py#f" }), { type: "atlas:open", target: "a.py#f" });
  assert.deepEqual(parseCardMessage({ type: "atlas:nav-card", id: "dec-01-next-step" }), { type: "atlas:nav-card", id: "dec-01-next-step" });
  assert.equal(parseCardMessage({ type: "atlas:nav-card", id: "" }), null);
  assert.equal(parseCardMessage({ type: "atlas:nav-card", id: 5 }), null);
  assert.deepEqual(parseCardMessage({ type: "atlas:nav-card", id: "dec-01-next-step" }), { type: "atlas:nav-card", id: "dec-01-next-step" });
  for (const bad of [null, "x", {}, { type: "atlas:height", height: "5" }, { type: "atlas:height", height: NaN },
                     { type: "atlas:open", target: 5 }, { type: "atlas:open", target: "x".repeat(500) },
                     { type: "atlas:nav-card", id: "" }, { type: "atlas:nav-card", id: 5 }, { type: "other" }])
    assert.equal(parseCardMessage(bad), null);
});


test("atlas:step messages with optional code spotlight and buildSpineOverlay parse cleanly", () => {
  const stepMsg = parseCardMessage({
    type: "atlas:step",
    step: 2,
    total: 7,
    title: "3. 背压刹车",
    code: { target: "app/models.py#User", ranges: [[10, 24]], note: "检查队列上限" },
  });
  assert.deepEqual(stepMsg, {
    type: "atlas:step",
    step: 2,
    total: 7,
    title: "3. 背压刹车",
    code: { target: "app/models.py#User", ranges: [[10, 24]], note: "检查队列上限" },
  });
});


test("atlas:step parses inline callout blocks and noise skips", () => {
  const msg = parseCardMessage({
    type: "atlas:step",
    step: 0,
    total: 5,
    title: "1. 主循环",
    code: {
      target: "src/run.py#Runner.run",
      ranges: [[10, 14]],
      blocks: [{ line: 10, end: 14, label: "① 对应左图", body: "组装列表" }],
      skips: [{ from: 6, to: 9, reason: "类型检查" }],
    },
  });
  assert.equal(msg?.type, "atlas:step");
  if (msg?.type === "atlas:step") {
    assert.equal(msg.code?.blocks?.[0]?.label, "① 对应左图");
    assert.equal(msg.code?.skips?.[0]?.reason, "类型检查");
  }
});


test("atlas:step parses minimal unit IO evidence entries", () => {
  const msg = parseCardMessage({
    type: "atlas:step",
    step: 1,
    total: 6,
    title: "2. 剥离服务端只读字段",
    code: {
      target: "src/agents/items.py#ModelResponse.to_input_items",
      units: [
        {
          target: "src/agents/items.py#ModelResponse.to_input_items",
          role: "把本轮模型输出翻成下轮请求字典",
          in: "self.output = [ToolCallOutputItem(output='晴', created_by='srv')]",
          out: "return [{'type': 'function_call_output', 'output': '晴'}]",
          focus_line: [512, 516],
        },
      ],
    },
  });
  assert.equal(msg?.type, "atlas:step");
  if (msg?.type === "atlas:step") {
    assert.equal(msg.code?.units?.length, 1);
    assert.equal(msg.code?.units?.[0]?.target, "src/agents/items.py#ModelResponse.to_input_items");
    assert.deepEqual(msg.code?.units?.[0]?.focus_line, [512, 516]);
  }
});

test("atlas:step keeps structured unit flows: call, gist, IO boxes and steps", () => {
  const msg = parseCardMessage({
    type: "atlas:step",
    step: 0,
    total: 5,
    title: "存档",
    code: {
      target: "src/agents/result.py#RunResult.to_state",
      units: [
        {
          target: "src/agents/result.py#RunResult.to_state",
          call: "state = result.to_state()",
          gist: "把中断时的结果收成存档",
          in: [{ var: "result", type: "RunResult", type_target: "src/agents/result.py#RunResult", rows: [
            { k: "interruptions", v: "[ToolApprovalItem(get_temperature)]", sub: [["call_id", '"call_temp"'], ["bad"]] },
            { k: "", v: "dropped" },
          ], more: [
            { k: "last_response_id", v: "'resp_01'" },
            { k: "context_wrapper", v: "RunContextWrapper", schema: true },
          ] }],
          out: [{ var: "state", rows: [{ k: "_current_step", v: "NextStepInterruption([call_temp])", mark: true }] }],
          steps: [
            { text: "有待批项就记成等审批", target: "src/agents/result.py#_populate_state_from_result", lines: [174, 175],
              reads: ["interruptions"], writes: ["_current_step"] },
            { text: "", lines: [1, 2] },
          ],
        },
      ],
    },
  });
  assert.equal(msg?.type, "atlas:step");
  if (msg?.type !== "atlas:step") return;
  const u = msg.code?.units?.[0];
  assert.equal(u?.call, "state = result.to_state()");
  assert.equal(u?.gist, "把中断时的结果收成存档");
  assert.deepEqual(u?.in, [{ var: "result", type: "RunResult", type_target: "src/agents/result.py#RunResult", rows: [
    { k: "interruptions", v: "[ToolApprovalItem(get_temperature)]", sub: [["call_id", '"call_temp"']] },
  ], more: [
    { k: "last_response_id", v: "'resp_01'" },
    { k: "context_wrapper", v: "RunContextWrapper", schema: true },
  ] }]);
  assert.deepEqual(u?.out, [{ var: "state", rows: [{ k: "_current_step", v: "NextStepInterruption([call_temp])", mark: true }] }]);
  assert.deepEqual(u?.steps, [{ text: "有待批项就记成等审批", target: "src/agents/result.py#_populate_state_from_result",
    lines: [174, 175], reads: ["interruptions"], writes: ["_current_step"] }]);
});
