<div align="center">

# Code Atlas

**把任意代码仓库变成一张可缩放的架构地图与交互式动画讲解台。**

[![在线演示](https://img.shields.io/badge/在线演示-GitHub_Pages-2563eb?style=for-the-badge&logo=githubpages&logoColor=white)](https://cowdedroyal.github.io/code-atlas/)
[![CI](https://img.shields.io/github/actions/workflow/status/cowdedroyal/code-atlas/ci.yml?branch=main&style=for-the-badge&label=CI)](https://github.com/cowdedroyal/code-atlas/actions/workflows/ci.yml)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776ab?style=for-the-badge&logo=python&logoColor=white)](pyproject.toml)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache_2.0-16a34a?style=for-the-badge)](LICENSE)

[English](README.md) | **简体中文**

[打开在线地图](https://cowdedroyal.github.io/code-atlas/) · [快速开始](#快速开始) · [交互式讲解卡](#交互式讲解卡) · [接入 Agent 技能](#让-agent-编写语义地图) · [配套仓库 atlas-explainer](https://github.com/cowdedroyal/atlas-explainer/blob/master/README.zh-CN.md)

</div>

<p align="center">
  <img src="docs/images/overview-map.png" alt="Code Atlas L0 业务分区与跨模块语义关系总览图" width="100%" />
</p>

> 打开一个陌生的大型仓库，按人类直觉逐层看懂：**业务分区 → 文件依赖 → 符号调用 → 带动画与真实数据流的源码精讲**。所有语义标注沉淀在仓库 `.codemap/` 中随 Git 演进，一键构建为纯静态站点托管到 GitHub Pages。

---

## 为什么做 Code Atlas？

Code Atlas 将代码地图明确拆成**权责清晰的两层**：

```mermaid
%%{init: {"flowchart": {"htmlLabels": false, "padding": 20}}}%%
flowchart LR
  Repo["仓库源码"]
  Scan["Tree-sitter / SCIP<br/>确定性增量扫描"]
  Agent["Coding Agent<br/>Claude Code / Codex"]
  Index["index.db<br/>符号与调用图"]
  Sem[".codemap/<br/>分区、注释与讲解卡"]
  Build["codeatlas build"]
  Site["纯静态站点<br/>地图 · 精读 · 放映"]

  Repo --> Scan --> Index --> Build
  Repo --> Agent --> Sem --> Build
  Build --> Site
```

- **结构层（绝对确定）** — 使用 Tree-sitter（并支持叠加 [SCIP](https://github.com/sourcegraph/scip) 编译器级索引）增量提取文件、嵌套符号、导入绑定、调用链、继承关系与模块顶层执行。运行一次 `codeatlas scan` 即可保持准确，**零大模型幻觉**。
- **语义层（Agent 共创、可评审）** — 业务分区、架构职责、带代码证据的跨区关系、去黑话术语生词本、架构漫游与交互式讲解卡，全部以可读 YAML/JSONL/HTML 存放在 `.codemap/` 中。一旦底层源码变动，受影响的锚点会自动标黄提示待复核。

---

## 核心体验一览

### 1. 四级无极缩放地图

| 层级 | 你看到什么 | 连线代表什么 |
|---|---|---|
| **L0 区域** | 按架构角色着色的系统核心业务分区 | 分区之间的聚合结构权重与 Agent 编写的语义关系 |
| **L1 文件** | 分区内的文件分布与聚合枢纽边 | 静态 `import` 与跨文件调用汇总 |
| **L2 符号** | 类、方法、函数、常量以及顶层执行派生的 **模块作用域** 卡片 | 调用、继承、实例化与引用关系 |
| **L3 详情** | 签名、Markdown 注释、上下游调用链、高亮源码与关联讲解卡 | 点击任意符号或类型直接跳转 |

### 2. 三栏联动工作台：左栏活体动画 + 中栏地图 + 右栏 `B = f(A)` 代码数据流

打开任意讲解卡后，界面进入自动适配浏览器宽屏比例的三栏精读工作台：

- **左栏（活体 `<ex-scene>` 动画）** — 由 `record` / `list` / `box` / `chip` 构成的真实状态跳变图，支持单帧 **🔊 非自动推进朗读**、漫游剧集导航与锚点直达。
- **中栏（语义地图）** — 随当前讲解帧自动高亮并聚焦对应模块与调用边。
- **右栏（`UnitFlow` 精读卡片）** — 最小函数级 `B = f(A)` 卡片：完整调用式、真实具象输入输出（严禁 `...` 省略号占位）、可展开 `▸ 完整字段` 抽屉、可点击 `: Type ↗` 类型定义、Tree-sitter 精准行段源码跳转，以及一键 **↩ 返回刚才带读代码** 书签。

<p align="center">
  <img src="docs/images/explainer-unitflow.png" alt="Code Atlas 三栏精读工作台：左栏活体动画、中栏地图、右栏 UnitFlow B=f(A) 代码卡片" width="100%" />
</p>

### 3. 宽屏自动放映模式（Cinema Mode）

一键进入全屏 **放映** 模式：左侧宽屏状态机动画与右侧口播字幕、逐帧进度条同步推进，支持 **⏮ 上一集 / 下一集 ⏭** 跨卡连续播放与本地/自然神经音色朗读，全程运行在零外链 CSP 沙箱中。

<p align="center">
  <img src="docs/images/cinema-mode.png" alt="Code Atlas 宽屏自动放映模式与上下集切换" width="100%" />
</p>

---

## 快速开始

```bash
# PyPI 发布后可直接通过 uvx 启动（分发名 repo-code-atlas）
uvx repo-code-atlas serve -r path/to/your-repo
```

从源码克隆运行（获取最新完整功能）：

```bash
git clone --recurse-submodules https://github.com/cowdedroyal/code-atlas.git
cd code-atlas
uv sync
(cd frontend && npm ci && npm run build)

uv run codeatlas serve -r path/to/your-repo   # 扫描 + 构建 + 启动 http://127.0.0.1:8765
```

> **名称说明**：PyPI 包分发名为 **`repo-code-atlas`**，CLI 命令为 **`codeatlas`**，Python 模块名为 **`code_atlas`**。

### 常用 CLI 命令（全部输出结构化 JSON）

```bash
codeatlas scan                     # 增量 Tree-sitter 扫描（仅重解析改动文件）
codeatlas scan --scip index.scip   # 叠加 SCIP 索引获取编译器级精确引用
codeatlas status                   # 查看语言覆盖、符号规模、语义层健康度与过期统计
codeatlas show <id|name> --code    # 查看文件/符号及其上下游依赖与源码
codeatlas build -o _site           # 构建可部署至 GitHub Pages 的纯静态站点（--no-source 可隐藏源码）
```

- `serve` 默认监听 `.codemap/` 语义文件变动并自动重构建，刷新浏览器即可看到最新效果（可用 `--no-watch` 关闭）。
- Tree-sitter 语言语法包会在首次使用时自动按需下载并缓存。

---

## 让 Agent 编写语义地图

安装内置的 Agent 技能后，即可让 Claude Code、Codex 等编程助手自动为你的仓库生成语义地图：

```bash
codeatlas skill install                      # → ~/.claude/skills/codeatlas
codeatlas skill install --target agents      # → <repo>/.agents/skills/codeatlas
codeatlas skill install --target <directory> # → <directory>/codeatlas
```

随后只需对 Agent 说「给这个仓库画一张代码地图」，它会通过以下可校验、可回滚的命令完成建设：

```bash
codeatlas outline                   # 全仓目录、入口文件、关键模块与外部依赖鸟瞰
codeatlas context <dir|region:id>   # 查看成员文件、docstring、核心符号与进出依赖
codeatlas agenda                    # 按优先级列出待办任务（分区、归属、连边、刷新、注释）
codeatlas validate -f cs.json       # 变更集干跑校验；`apply -f cs.json` 写入 .codemap/
codeatlas glossary apply -f gl.yaml # 校验并写入仓库术语生词本（支持源码悬停解释与跳转）
codeatlas path <a> <b>              # 查询两个符号间的真实调用链用于编排漫游路线
codeatlas log / revert <run>        # 查看变更历史或一键回滚任意一次 Agent 操作
```

所有分区都按系统能力命名并归属八种标准角色（`interface`、`orchestration`、`core`、`state`、`integration`、`presentation`、`foundation`、`tooling`）；每条关系与漫游站点必须绑定真实代码证据，代码变更后会自动在 `agenda` 提示复核。

---

## 交互式讲解卡

讲解卡专门沉淀「这段核心逻辑到底怎么跑起来的」高价值答案，将真实样本、活体 SVG 状态机、图表与 `B = f(A)` 代码流封装在 `.codemap/explainers/<id>/` 中随仓库提交：

```bash
codeatlas card compile specs/ -r . --apply --tour  # 编译紧凑 YAML 卡稿（Tree-sitter 自动锚定行段、禁省略号校验、自动建漫游）
codeatlas card search "pipeline"                   # 写新卡前先搜索已有卡片避免重复
codeatlas card bake DIR                            # 烘焙活体场景、Vega-Lite 图表或雪碧图动画
codeatlas card validate DIR                        # 安全静态检查（CSP / 零外链 / 体积预算）与锚点校验
codeatlas card apply DIR                           # 落库至 .codemap/explainers/（支持 revert）
codeatlas card confirm ID                          # 源码改动复核无误后刷新锚点哈希
```

讲解卡规范、CSP 打包器、前端交互组件套件（`<ex-scene>`、`<ex-chart>`、`<ex-anim>`、`<ex-flow>`、`<ex-qa>`）与真实浏览器几何审计器维护在独立配套仓库 **[atlas-explainer](https://github.com/cowdedroyal/atlas-explainer/blob/master/README.zh-CN.md)**（[在线地图](https://cowdedroyal.github.io/atlas-explainer/)），以子模块挂载在 `extensions/atlas-explainer`，并通过 `uv run python scripts/sync_explainer_kit.py` 同步到内置 `src/code_atlas/explainer_kit/`。

---

## 语言支持矩阵

| 梯队 | 支持语言 | 解析深度 |
|---|---|---|
| **Tier 1** | Python、TypeScript、TSX、JavaScript、Vue/Svelte `<script>` | 嵌套符号、精确导入绑定（相对路径、包、`tsconfig` 路径、`__init__` 重导出、`sys.path`）、`self`/`this`/`super` 继承链解析 |
| **Tier 1** | Go、Java、Rust、C、C++、C# | 规则驱动遍历器：`go.mod`、Java 包、C# 命名空间、Rust `crate`/`super`/`mod`、C/C++ `#include` 头文件跳转至定义、接收者类型推断 |
| **Tier 2** | `tree-sitter-language-pack` 其余全部语言（Kotlin、Ruby、PHP、Swift、Scala 等） | 语法树符号提取、`tags.scm` 调用、路径导入与同包解析 |
| **大纲层** | Markdown、YAML、TOML、JSON、SQL、Dockerfile、Makefile | 标题、顶层键、表、构建阶段与目标；Markdown 互链自动成边 |

<details>
<summary><strong>交互细节、大仓基准与本地开发指南</strong></summary>

### 交互亮点
- **层级锁定**：点击 `L0` / `L1` / `L2` 锁定当前缩放层级，缩放平移时保持信息密度稳定；点击空白处清除选中聚焦。
- **模块作用域卡片**：L2 自动为顶层执行代码生成派生卡片，折叠函数/类定义体并保留原始行号。
- **按屏幕比例自适应三栏**：左右栏宽度会根据浏览器宽高比自动分配（拖曳分隔线微调，双击分隔线恢复默认比例）。内置 193 种 `highlight.js` 语法高亮（Web Worker 异步运行）及 Tree-sitter 回退高亮。
- **Markdown 渲染**：注释、关系说明、漫游与 `.md` 文件均支持预览/源码切换及仓内链接点击直达。

### 万级文件大仓基线（Windows 笔记本实测）
- **10,000 文件 / 170,000 符号**合成 Python 仓库：全量并行扫描 `18 s`，单文件增量重扫 `9 s`
- `codeatlas build` 耗时 `13 s`（`graph.json` 3.5 MB，按需加载搜索索引 15 MB，220 个约 330 KB 空间分块）
- 区域到符号缩放过程无超过 50 ms 的主线程阻塞，每屏仅按需加载约 4 个分块

### 本地开发与回归测试

```bash
uv sync
uv run pytest
uv run python scripts/sync_explainer_kit.py --check
cd frontend && npm ci && npm test && npm run build && cd ..
uv run codeatlas build -r .
```

相关设计文档：[docs/design.md](docs/design.md) · [docs/explainer-design.md](docs/explainer-design.md) · [docs/validation.md](docs/validation.md)

</details>

---

## 开源协议

Apache-2.0 — 详见 [LICENSE](LICENSE)。
