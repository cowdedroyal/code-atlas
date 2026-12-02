"""Comprehensive multi-language Tree-sitter anchor resolution, noise folding, glossary, and card compiler tests.

Covers all Code Atlas language categories:
- Tier 1: Python, TypeScript, TSX, JavaScript, Go, Java, Rust, C#, C, C++
- SFC: Vue, Svelte (<script lang="ts"> + <template>)
- Outline & Docs: Markdown (headings, long sections, lists, tables, compact & large code fences), YAML, TOML, JSON, SQL, Dockerfile, Makefile
- Tier 2: Ruby, PHP, Kotlin, Swift, Bash
"""

from __future__ import annotations

import pytest
import yaml

from code_atlas.code_anchor import detect_noise_folds, resolve_anchor
from code_atlas.scan import scan
from code_atlas.semantic import changeset
from code_atlas.semantic.card_compile import compile_specs
from code_atlas.semantic.glossary import apply_glossary
from code_atlas.site import build_data


def test_python_anchor_statement_header_branch_and_noise_folds():
    src = "\n".join([
        "from typing import TYPE_CHECKING, cast",            # 1
        "class AgentRunner:",                                # 2
        "    async def _run_impl(self, starting_agent):",    # 3
        "        current_turn = 0",                          # 4
        "        while True:",                               # 5
        "            logger.debug(",                         # 6
        "                'starting turn %s', current_turn",  # 7
        "            )",                                     # 8
        "            if TYPE_CHECKING:",                     # 9
        "                starting_agent = cast(",            # 10
        "                    object, starting_agent",        # 11
        "                )",                                 # 12
        "            all_input_guardrails = (",              # 13
        "                starting_agent.input_guardrails",   # 14
        "                if current_turn == 0",              # 15
        "                else []",                           # 16
        "            )",                                     # 17
        "            if current_turn == 1:",                 # 18
        "                do_first()",                        # 19
        "            elif current_turn == 2:",               # 20
        "                await save_turn(",                  # 21
        "                    all_input_guardrails",          # 22
        "                )",                                 # 23
        "                continue",                          # 24
        "            else:",                                 # 25
        "                break",                             # 26
    ]) + "\n"

    # 1. Matching a large `while True:` loop highlights only its header line, NOT all 22 lines!
    assert resolve_anchor(src, "src/run.py", "python", "while True:") == (5, 5)

    # 2. Matching a middle line inside a multi-line assignment expands to the entire statement [13, 17]!
    assert resolve_anchor(src, "src/run.py", "python", "if current_turn == 0") == (13, 17)
    assert resolve_anchor(src, "src/run.py", "python", "starting_agent.input_guardrails") == (13, 17)

    # 3. Matching a compact `elif` header expands to just that `elif` branch [20, 24], excluding `if` [18-19] and `else` [25-26]!
    assert resolve_anchor(src, "src/run.py", "python", "elif current_turn == 2:") == (20, 24)

    # 4. Automatic noise detection catches multi-line `logger.debug` [6, 8] and `if TYPE_CHECKING:` [9, 12]!
    noise = detect_noise_folds(src, "src/run.py", "python", 4, 18, keep_lines={5, 13, 14, 15, 16, 17})
    assert {"from": 6, "to": 8, "reason": "日志与调试打印，不影响主流程"} in noise
    assert {"from": 9, "to": 12, "reason": "Python 静态类型检查标注，运行时不执行"} in noise


def test_markdown_headings_lists_tables_and_code_fences():
    md = "\n".join([
        "# Architecture Guide",                              # 1
        "",                                                  # 2
        "## Compact Section",                                # 3
        "",                                                  # 4
        "First paragraph line 1",                            # 5
        "line 2 of compact section.",                        # 6
        "",                                                  # 7
        "## Long Approval Flow",                             # 8
        "",                                                  # 9
        "Intro explaining how sensitive tools pause the loop",  # 10
        "before side effects happen.",                       # 11
        "",                                                  # 12
        "- **Step 1**: Mark tool with `needs_approval=True`",   # 13
        "  so the runner intercepts it.",                    # 14
        "- **Step 2**: Call `state.approve(item)`.",         # 15
        "",                                                  # 16
        "| Mode | Behaviour |",                              # 17
        "| --- | --- |",                                     # 18
        "| preserve_all | Keeps every RunItem |",            # 19
        "| normalized | Uses filtered history |",            # 20
        "",                                                  # 21
        "```python",                                         # 22
        "state = result.to_state()",                         # 23
        "state.approve(approval_item)",                      # 24
        "```",                                               # 25
        "",                                                  # 26
        *([f" Filler paragraph line {i}." for i in range(1, 20)]),  # 27..45 (makes Long Approval Flow > 18 lines)
        "",                                                  # 46
        "```python",                                         # 47 (large > 24-line fence)
        *([f"x_{i} = {i}" for i in range(1, 22)]),           # 48..68
        "final_res = compute_total(",                        # 69
        "    x_1, x_2,",                                     # 70
        ")",                                                 # 71
        *([f"y_{i} = {i}" for i in range(1, 6)]),            # 72..76
        "```",                                               # 77
    ]) + "\n"

    # 1. Compact section heading -> full compact section [3, 6] (no trailing blank line 7 overhang)
    lo, hi = resolve_anchor(md, "docs/guide.md", "markdown", "## Compact Section")
    assert lo == 3 and hi in (6, 7)

    # 2. Long section heading -> heading + first intro paragraph [8, 11], NOT all 38 lines!
    assert resolve_anchor(md, "docs/guide.md", "markdown", "## Long Approval Flow") == (8, 11)

    # 3. Multi-line Markdown list item -> exact list item [13, 14]
    assert resolve_anchor(md, "docs/guide.md", "markdown", "needs_approval=True") == (13, 14)

    # 4. Markdown pipe table row -> full table [17, 20]
    assert resolve_anchor(md, "docs/guide.md", "markdown", "preserve_all") == (17, 20)

    # 5. Compact fenced code block -> full code fence including delimiters [22, 25]
    assert resolve_anchor(md, "docs/guide.md", "markdown", "state.approve(approval_item)") == (22, 25)

    # 6. Huge fenced code block (> 24 lines) -> AST-expands the inner Python multi-line call [69, 71]!
    assert resolve_anchor(md, "docs/guide.md", "markdown", "compute_total(") == (69, 71)


@pytest.mark.parametrize(
    "path,lang,src,needle,expected",
    [
        # Tier 1: TypeScript
        (
            "src/client.ts", "typescript",
            "export async function run() {\n  const res = await fetch(\n    '/api/items',\n    { method: 'POST' }\n  );\n  return res;\n}\n",
            "'/api/items'", (2, 5),
        ),
        # Tier 1: TSX
        (
            "src/View.tsx", "tsx",
            "export function View() {\n  const el = (\n    <button\n      disabled={false}\n    >Go</button>\n  );\n  return el;\n}\n",
            "disabled={false}", (2, 6),
        ),
        # Tier 1: Go
        (
            "internal/svc.go", "go",
            "package svc\nfunc Place() error {\n\tres, err := client.Call(\n\t\tctx,\n\t\treq,\n\t)\n\treturn err\n}\n",
            "client.Call(", (3, 6),
        ),
        # Tier 1: Java
        (
            "App.java", "java",
            "class App {\n  void run() {\n    Order o = service.place(\n      userId,\n      items\n    );\n  }\n}\n",
            "service.place(", (3, 6),
        ),
        # Tier 1: Rust
        (
            "src/lib.rs", "rust",
            "pub fn process() {\n    let out = builder\n        .step_one()\n        .finish();\n}\n",
            ".step_one()", (2, 4),
        ),
        # Tier 1: C#
        (
            "Program.cs", "csharp",
            "class Program {\n  void Main() {\n    var res = client.Send(\n      payload,\n      timeout\n    );\n  }\n}\n",
            "client.Send(", (3, 6),
        ),
        # Tier 1: C & C++
        (
            "src/main.c", "c",
            "int main(void) {\n  int rc = connect_db(\n    host,\n    port\n  );\n  return rc;\n}\n",
            "connect_db(", (2, 5),
        ),
        (
            "src/main.cpp", "cpp",
            "int run() {\n  auto v = engine.dispatch(\n    req,\n    opts\n  );\n  return v;\n}\n",
            "engine.dispatch(", (2, 5),
        ),
        # SFC: Vue & Svelte (<script lang="ts"> shifted line numbers!)
        (
            "src/Comp.vue", "vue",
            "<template>\n  <div>{{ count }}</div>\n</template>\n<script lang=\"ts\">\nconst total = compute(\n  a,\n  b\n);\n</script>\n",
            "compute(", (5, 8),
        ),
        (
            "src/Widget.svelte", "svelte",
            "<script lang=\"ts\">\nlet items = loadItems(\n  page,\n  limit\n);\n</script>\n<p>{items.length}</p>\n",
            "loadItems(", (2, 5),
        ),
        # Outline: YAML, TOML, JSON, SQL, Dockerfile, Makefile
        (
            "docker-compose.yaml", "yaml",
            "services:\n  redis:\n    image: redis:7\n    ports:\n      - '6379:6379'\n  web:\n    image: nginx\n",
            "image: redis:7", (3, 3),
        ),
        (
            "pyproject.toml", "toml",
            "[project]\nname = 'demo'\ndependencies = [\n  'pyyaml',\n  'typer',\n]\n",
            "'pyyaml'", (3, 6),
        ),
        (
            "package.json", "json",
            "{\n  \"name\": \"demo\",\n  \"scripts\": {\n    \"test\": \"node --test\",\n    \"build\": \"vite build\"\n  }\n}\n",
            "\"scripts\":", (3, 6),
        ),
        (
            "schema.sql", "sql",
            "CREATE TABLE users (\n  id INT PRIMARY KEY,\n  email TEXT NOT NULL\n);\nSELECT 1;\n",
            "email TEXT NOT NULL", (1, 4),
        ),
        (
            "Dockerfile", "dockerfile",
            "FROM python:3.12-slim\nRUN apt-get update && \\\n    apt-get install -y git\nCMD [\"python\"]\n",
            "apt-get install", (2, 3),
        ),
        (
            "Makefile", "makefile",
            "build:\n\tnpm test\n\tnpm run build\n\nclean:\n\trm -rf dist\n",
            "npm run build", (1, 3),
        ),
        # Tier 2: Ruby, PHP, Kotlin, Swift, Bash
        (
            "app/job.rb", "ruby",
            "class Job\n  def perform\n    res = Client.post(\n      url,\n      body\n    )\n  end\nend\n",
            "Client.post(", (3, 6),
        ),
        (
            "src/Runner.php", "php",
            "<?php\nfunction go() {\n  $res = send_req(\n    $url,\n    $data\n  );\n}\n",
            "send_req(", (3, 6),
        ),
        (
            "src/Main.kt", "kotlin",
            "fun main() {\n  val out = service.fetch(\n    id,\n    opts\n  )\n}\n",
            "service.fetch(", (2, 5),
        ),
        (
            "Sources/App.swift", "swift",
            "func run() {\n  let out = client.load(\n    path: p,\n    retry: true\n  )\n}\n",
            "retry: true", (2, 5),
        ),
        (
            "scripts/deploy.sh", "bash",
            "#!/usr/bin/env bash\ndocker build \\\n  -t demo:latest \\\n  .\necho done\n",
            "-t demo:latest", (2, 4),
        ),
    ],
)
def test_universal_tree_sitter_anchor_across_all_supported_languages(path, lang, src, needle, expected):
    span = resolve_anchor(src, path, lang, needle)
    assert span == expected, f"{lang} ({path}): got {span}, expected {expected}"


def test_glossary_and_single_spec_card_compiler_end_to_end(tmp_path):
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / "docs").mkdir(parents=True)
    (repo / "src" / "guardrail.py").write_text(
        "class InputGuardrail:\n    def __init__(self, fn, run_in_parallel=True):\n        self.fn = fn\n        self.run_in_parallel = run_in_parallel\n",
        "utf-8",
    )
    (repo / "src" / "runner.py").write_text(
        "from typing import TYPE_CHECKING\n"
        "from .guardrail import InputGuardrail\n\n"
        "class Runner:\n"
        "    def run(self, starting_agent, run_config, current_turn=0):\n"
        "        while True:\n"
        "            if TYPE_CHECKING:\n"
        "                x = 1\n"
        "                y = 2\n"
        "            all_input_guardrails = (\n"
        "                starting_agent.input_guardrails + (run_config.input_guardrails or [])\n"
        "                if current_turn == 0\n"
        "                else []\n"
        "            )\n"
        "            return all_input_guardrails\n",
        "utf-8",
    )
    (repo / "docs" / "guide.md").write_text(
        "# Runner Guide\n\n## Guardrail Order\n\nInput guardrails only execute on turn 0\nto avoid duplicate checks on resume.\n",
        "utf-8",
    )
    scan(repo)
    changeset.apply(repo, {
        "intent": "init-regions",
        "config": {"language": "zh"},
        "regions": [{"id": "core", "name": "核心编排", "role": "orchestration", "responsibility": "主循环与护栏调度。"}],
        "assign": [{"match": "", "region": "core"}],
    })

    # 1. Apply glossary (omitting `target` on `input_guardrails` — compiler auto-resolves `src/guardrail.py#InputGuardrail` via `shape`!)
    gfile = tmp_path / "glossary.yaml"
    gfile.write_text(yaml.safe_dump({
        "terms": {
            "input_guardrails": {
                "shape": "list[InputGuardrail]（前置安检函数列表）",
                "what": "挂在入口的一串检查器对象，每个包着 1 个检查函数和并行开关。",
                "example": "客服场景检查用户是否在诱导越狱，违规立即中断。",
            },
        },
    }, allow_unicode=True), "utf-8")
    grep = apply_glossary(repo, gfile)
    assert grep["ok"], grep

    # 2. Write two compact `.spec.yaml` files (one blueprint touching Python + Markdown, one decision card)
    specs_dir = tmp_path / "specs"
    specs_dir.mkdir()
    (specs_dir / "repo-blueprint.yaml").write_text(yaml.safe_dump({
        "id": "repo-blueprint",
        "kind": "blueprint",
        "order": 0,
        "nav_label": "全景主骨架",
        "title": "0. 一句提问怎么跑完主循环",
        "lead": "跟着一次请求看懂 Runner 与安检名单怎么配合。",
        "scene": {
            "layout": "flow",
            "nodes": [
                {"id": "user", "kind": "chip", "text": "用户提问"},
                {"id": "runner", "kind": "record", "text": "Runner", "rows": ["turn: 0"]},
            ],
            "edges": [{"from": "user", "to": "runner", "label": "进入循环"}],
            "steps": [
                {
                    "title": "1. 启动主循环",
                    "detail": "你看左边，用户提问递给 `Runner.run` 后开启 `while True` 主循环。",
                    "focus": ["user", "runner"],
                    "active_edges": [["user", "runner"]],
                    "code": {
                        "target": "src/runner.py#Runner.run",
                        "blocks": [
                            {"label": "① 对应左图：开启主循环", "match": "while True:", "body": "每一圈问一次大模型。"},
                            {"label": "② 对应左图：组装安检函数列表", "match": "starting_agent.input_guardrails",
                             "body": "把 Agent 自带安检与全局安检拼成总名单。"},
                        ],
                    },
                },
                {
                    "title": "2. 文档契约印证",
                    "detail": "你看文档里明确写了只在第 0 轮执行安检。",
                    "focus": ["runner"],
                    "code": {
                        "target": "docs/guide.md",
                        "blocks": [
                            {"label": "① 官方契约说明", "match": "## Guardrail Order", "body": "文档明确规定只在第 0 轮跑入口安检。"},
                        ],
                    },
                },
                {
                    "title": "3. 返回组装结果",
                    "detail": "你看右边最后把拼好的列表交回后续步骤。",
                    "focus": ["runner"],
                    "code": {
                        "target": "src/runner.py#Runner.run",
                        "blocks": [
                            {"label": "① 返回本轮生效的安检名单", "match": "return all_input_guardrails", "body": "交回给执行器。"},
                        ],
                    },
                },
                {
                    "title": "4. 闭环完成",
                    "detail": "你看整条最小闭环就这么串起来了。",
                    "focus": ["user", "runner"],
                    "active_edges": [["user", "runner"]],
                    "code": {
                        "target": "src/guardrail.py#InputGuardrail",
                        "blocks": [
                            {"label": "① 安检器对象结构", "match": "self.run_in_parallel =", "body": "记录检查函数与是否并发抢跑。"},
                        ],
                    },
                },
            ],
        },
    }, allow_unicode=True), "utf-8")

    (specs_dir / "dec-01-guardrails.yaml").write_text(yaml.safe_dump({
        "id": "dec-01-guardrails",
        "kind": "decision",
        "order": 1,
        "nav_label": "首轮安检",
        "title": "★ 1. 为什么只在第 0 轮拼装安检函数",
        "lead": "断点恢复或第 2 轮工具回传时，为什么不能把入口安检再跑一遍？",
        "scene": {
            "layout": "split",
            "nodes": [
                {"id": "turn0", "side": "left", "kind": "record", "text": "首轮进门", "rows": ["turn: 0"]},
                {"id": "guard", "side": "right", "kind": "record", "text": "InputGuardrail", "rows": ["parallel: true"]},
            ],
            "edges": [{"from": "turn0", "to": "guard", "label": "首轮挂载"}],
            "steps": [
                {
                    "title": f"{i}. 步骤 {i}",
                    "detail": f"你看左边第 {i} 步，检查 `current_turn == 0` 决定是否挂载 `InputGuardrail`。",
                    "focus": ["turn0", "guard"],
                    "active_edges": [["turn0", "guard"]],
                    "code": {
                        "target": "src/runner.py#Runner.run",
                        "blocks": [
                            {"label": f"① 对应左图第 {i} 步", "match": "starting_agent.input_guardrails",
                             "body": f"第 {i} 步核对：只在第 0 轮把两处安检函数合并，后续轮次给空列表。"},
                        ],
                    },
                }
                for i in range(1, 5)
            ],
        },
        "tradeoff": {
            "naive_label": "平庸做法：每轮问模型前都无脑跑一遍安检",
            "naive": "多轮工具调用时白烧多倍延迟与费用。",
            "pick_label": "本仓做法：仅 current_turn == 0 时拼装名单 [有据：src/runner.py:10]",
            "pick": "首轮拦住违规输入即可。<b>真实代价</b>：后续工具返回脏数据时需靠工具护栏另行拦截。",
        },
        "quizzes": [
            {"q": "追问 1：input_guardrails 里装的到底是什么？", "a": "装的是 <a href=\"atlas://src/guardrail.py#InputGuardrail\">InputGuardrail</a> 实例列表。"},
        ],
    }, allow_unicode=True), "utf-8")

    crep = compile_specs(repo, specs_dir, apply=True, build_tour=True, browser=False)
    assert crep["ok"], crep
    assert crep["applied"] == ["repo-blueprint", "dec-01-guardrails"]
    assert crep["tour"] == "architecture-highlights"

    built = build_data(repo)
    # Glossary exported with auto-resolved `src/guardrail.py#InputGuardrail` target!
    assert built["graph"]["glossary"]["input_guardrails"]["target"] == "src/guardrail.py#InputGuardrail"
    # Verify Tree-sitter resolved exact lines [10, 14] AND auto-detected `if TYPE_CHECKING:` noise fold [7, 9]!
    bp_html = built["cards"]["repo-blueprint"]
    assert "0. 全景主骨架" in bp_html and "1. 首轮安检" in bp_html
    assert '"line":10,"end":14' in bp_html
    assert '"from":7,"to":9,"reason":"Python 静态类型检查标注，运行时不执行"' in bp_html
    # Markdown section `## Guardrail Order` resolved cleanly to lines [3, 6]!
    assert '"line":3,"end":6' in bp_html
    # Closing `</a>` preserved properly in quiz HTML!
    dec_html = built["cards"]["dec-01-guardrails"]
    assert 'href="atlas://src/guardrail.py#InputGuardrail">InputGuardrail</a>' in dec_html
    assert "&lt;/a&gt;" not in dec_html

    # Also test minimal-unit IO (`units`) compilation and dynamic animation gate!
    import json
    unit_spec = tmp_path / "specs_unit" / "dec-02-unit-io.yaml"
    unit_spec.parent.mkdir(parents=True, exist_ok=True)
    unit_spec.write_text(
        """
id: dec-02-unit-io
kind: decision
order: 2
title: "★ 2. 最小单位 IO 铁证测试"
lead: "测试直接绑定最小符号单位与具体输入输出。"
opening_quiz:
  q: "先想 10 秒：InputGuardrail 自己跑循环吗？"
  a: "不跑，见 <a href=\\"atlas://src/guardrail.py#InputGuardrail\\">InputGuardrail</a>。"
scene:
  layout: flow
  nodes:
    - { id: g, kind: record, text: "安检器", rows: ["parallel: True"] }
    - { id: r, kind: box, text: "主循环" }
  edges:
    - { from: g, to: r, label: "注册" }
  steps:
    - title: "1. 构造安检对象"
      detail: "先看安检器怎么把校验函数包起来，默认允许并行执行。"
      focus: [g]
      badge: { g: "✓ 初始化" }
      units:
        - symbol: "src/guardrail.py#InputGuardrail.__init__"
          call: "guard = InputGuardrail(check_topic, run_in_parallel=True)"
          gist: "保存校验函数与并行标记"
          in: [{ var: args, fields: { fn: check_topic, run_in_parallel: True } }]
          out: [{ var: guard, type: InputGuardrail, fields: { fn: check_topic, run_in_parallel: True } }]
    - title: "2. 进入主循环"
      detail: "主循环只在首轮收集安检列表并启动检查。"
      focus: [g, r]
      active_edges: [[g, r]]
      patch: { g: { parallel: "已并发启动" } }
      units:
        - symbol: "src/runner.py#Runner.run"
          call: "result = Runner.run(triage_agent, '营业时间?')"
          gist: "首轮组装安检名单并发起循环"
          in: [{ var: starting_agent, type: Agent, fields: { input_guardrails: [InputGuardrail(check_topic)] } }]
          out: [{ var: result, fields: { value: "'ok'" } }]
          mark: [value]
          steps:
            - { text: "首轮拼出安检名单", match: "all_input_guardrails = (", reads: [input_guardrails], writes: [value] }
    - title: "3. 后续轮次跳过首轮安检"
      detail: "到了第 2 轮以后，输入安检列表直接置空不再重复跑。"
      focus: [r]
      patch: { g: { parallel: "第2轮跳过" } }
      units:
        - symbol: "src/runner.py#Runner.run"
          call: "result = Runner.run(state)"
          gist: "非首轮给空安检列表"
          in: [{ var: state, fields: { current_turn: 1 } }]
          out: [{ var: result, fields: { all_input_guardrails: "[]" } }]
    - title: "4. 核对契约文档"
      detail: "文档也明确约定了首轮并发与串行安检的规则。"
      focus: [g, r]
      badge: { r: "✓ 完成" }
      units:
        - symbol: "docs/guide.md#Runner Guide/Guardrail Order"
          gist: "说明安检执行顺序约定"
brief:
  where: "入口在 <a href=\\"atlas://src/runner.py#Runner.run\\">Runner.run</a>。"
  pitfalls: "断点恢复时不再重跑首轮输入安检。"
""",
        "utf-8",
    )
    u_res = compile_specs(repo, unit_spec, apply=True, browser=False)
    assert u_res["ok"], u_res
    u_baked = json.loads((repo / ".codemap" / "explainers" / "dec-02-unit-io" / "media" / "decision.json").read_text("utf-8"))
    assert u_baked["scene"]["steps"][0]["code"]["units"][0]["target"] == "src/guardrail.py#InputGuardrail.__init__"
    flow = u_baked["scene"]["steps"][1]["code"]["units"][0]
    assert flow["call"].startswith("result = Runner.run(")
    assert flow["steps"][0]["lines"] == [10, 14]
    assert flow["steps"][0]["reads"] == ["input_guardrails"]
    assert flow["out"][0]["rows"][0] == {"k": "value", "v": "'ok'", "mark": True}
    assert flow["in"][0]["rows"][0]["sub"] == [["[0]", "InputGuardrail(check_topic)"]]

    # Sentences in `in`/`out` and Chinese mixed into values are rejected with a fix-it message.
    orig_unit_yaml = unit_spec.read_text("utf-8")
    bad = orig_unit_yaml.replace(
        'in: [{ var: state, fields: { current_turn: 1 } }]', 'in: "current_turn=1 的时候"'
    ).replace("'ok'", "成功")
    unit_spec.write_text(bad, "utf-8")
    b_res = compile_specs(repo, unit_spec, apply=False, browser=False)
    assert not b_res["ok"]
    joined = "\n".join(b_res["errors"])
    assert "are boxes, not sentences" in joined and "mixes Chinese into code" in joined

    # Auto-resolved `type_target` + auto-discovered remaining class fields into `more:`
    assert u_baked["scene"]["steps"][0]["code"]["units"][0]["out"][0]["type_target"] == "src/guardrail.py#InputGuardrail"
    partial = orig_unit_yaml.replace(
        'out: [{ var: guard, type: InputGuardrail, fields: { fn: check_topic, run_in_parallel: True } }]',
        'out: [{ var: guard, type: InputGuardrail, fields: { fn: check_topic } }]',
    )
    unit_spec.write_text(partial, "utf-8")
    p_res = compile_specs(repo, unit_spec, apply=True, browser=False)
    assert p_res["ok"], p_res
    p_baked = json.loads((repo / ".codemap" / "explainers" / "dec-02-unit-io" / "media" / "decision.json").read_text("utf-8"))
    out_box = p_baked["scene"]["steps"][0]["code"]["units"][0]["out"][0]
    assert out_box["type_target"] == "src/guardrail.py#InputGuardrail"
    assert any(r["k"] == "run_in_parallel" and r.get("schema") is True for r in out_box.get("more", []))

    # Ellipsis placeholders (`...` / `…`) in `call` and IO values are strictly rejected.
    ellip = orig_unit_yaml.replace(
        'call: "result = Runner.run(state)"',
        'call: "result = Runner.run(...)"',
    ).replace(
        "fields: { fn: check_topic, run_in_parallel: True }",
        "fields: { fn: 'ModelResponse(output=[ResponseOutputMessage(...)])', run_in_parallel: True }",
    )
    unit_spec.write_text(ellip, "utf-8")
    e_res = compile_specs(repo, unit_spec, apply=False, browser=False)
    assert not e_res["ok"]
    e_joined = "\n".join(e_res["errors"])
    assert "do not use `...` / `…` in `call`" in e_joined
    assert "never hide nested data behind ellipses" in e_joined
