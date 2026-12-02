<div align="center">

# Code Atlas

**A zoomable architecture map and interactive code explainer for any repository.**

[![Live Demo](https://img.shields.io/badge/Live_Demo-GitHub_Pages-2563eb?style=for-the-badge&logo=githubpages&logoColor=white)](https://cowdedroyal.github.io/code-atlas/)
[![CI](https://img.shields.io/github/actions/workflow/status/cowdedroyal/code-atlas/ci.yml?branch=main&style=for-the-badge&label=CI)](https://github.com/cowdedroyal/code-atlas/actions/workflows/ci.yml)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776ab?style=for-the-badge&logo=python&logoColor=white)](pyproject.toml)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache_2.0-16a34a?style=for-the-badge)](LICENSE)

**English** | [简体中文](README.zh-CN.md)

[Explore Live Map](https://cowdedroyal.github.io/code-atlas/) · [Quick Start](#quick-start) · [Interactive Explainers](#interactive-explainer-cards) · [Agent Skill](#letting-an-agent-write-the-meaning-layer) · [atlas-explainer](https://github.com/cowdedroyal/atlas-explainer)

</div>

<p align="center">
  <img src="docs/images/overview-map.png" alt="Code Atlas L0 semantic regions and cross-module relationships" width="100%" />
</p>

> Open a large codebase and understand it top-down: **Regions → Files → Symbols → Live Animated Walkthroughs** — stored right inside your repo's `.codemap/` and deployable as a zero-backend static site.

---

## Why Code Atlas?

Code Atlas separates a repository map into **two layers with clear ownership**:

```mermaid
flowchart LR
  Repo["Repository Source"] --> Scan["Tree-sitter / SCIP Scanner\n(deterministic, incremental)"]
  Repo --> Agent["Coding Agent + Skill\n(Claude Code / Codex)"]
  Scan --> Index[".codemap/cache/index.db\nFiles, symbols, imports, calls"]
  Agent --> Sem[".codemap/ (committed)\nRegions, notes, relations,\nglossary, tours & explainers"]
  Index --> Build["codeatlas build"]
  Sem --> Build
  Build --> Site["Static Site (GitHub Pages / local)\nZoomable Map + UnitFlow + Cinema"]
```

- **Structure (Deterministic)** — Files, nested symbols, imports, calls, inheritance, and module-scope execution are extracted incrementally with Tree-sitter (plus optional [SCIP](https://github.com/sourcegraph/scip) indexes). One `codeatlas scan` keeps it exact with zero LLM involvement.
- **Meaning (Agent-Authored, Reviewable)** — Business regions, design rationale, semantic relations with code evidence, domain glossaries, guided tours, and animated explainer cards live as plain YAML/JSONL/HTML in `.codemap/`. When source code changes, affected anchors are automatically flagged stale.

---

## Visual Tour

### 1. Four Zoom Levels on One Canvas

| Zoom | What You See | What Lines Mean |
|---|---|---|
| **L0 Regions** | Logical areas of the system, colour-coded by architectural role | Aggregated structural weights & agent-written semantic relations |
| **L1 Files** | Every file inside its region with hub-routed overview edges | Static imports and aggregated cross-file calls |
| **L2 Symbols** | Classes, methods, functions, constants, and derived **module scope** cards | Calls, inheritance, instantiation, and references |
| **L3 Detail** | Signature, Markdown notes, callers/callees, syntax-highlighted source, and explanations | Click any symbol or type to jump seamlessly |

### 2. Three-Column Reading Workbench: Live Scene + Map + `B = f(A)` Data Flow

Click any explainer card to open a synchronized three-pane workspace that automatically adapts its proportions to your viewport aspect ratio:

- **Left pane (Live `<ex-scene>`)** — Clickable state diagrams (`record`, `list`, `box`, `chip`) with diff animations, per-frame inline read-aloud (`🔊`, without forcing auto-advance), and tour breadcrumbs.
- **Center pane (Semantic Map)** — Automatically focuses the active symbols and relations on the canvas.
- **Right pane (`UnitFlow`)** — Minimal function-level `B = f(A)` cards with concrete input/output values (no `...` placeholders), expandable full-field drawers, clickable `: Type ↗` links, exact Tree-sitter line jumps, and a one-click return bookmark (`↩`).

<p align="center">
  <img src="docs/images/explainer-unitflow.png" alt="Code Atlas three-column workbench with live ex-scene animation and UnitFlow code cards" width="100%" />
</p>

### 3. Widescreen Cinema Mode

Switch any explainer card into **Cinema Mode** for a full-bleed narrated walkthrough with frame controls, `⏮ Prev / Next ⏭` episode switching across the whole tour, and local/neural speech synthesis — completely offline inside a CSP-locked sandbox.

<p align="center">
  <img src="docs/images/cinema-mode.png" alt="Code Atlas widescreen Cinema playback mode with episode navigation" width="100%" />
</p>

---

## Quick Start

```bash
# Run directly with uvx (once published on PyPI as repo-code-atlas)
uvx repo-code-atlas serve -r path/to/your-repo
```

From a local clone (recommended for the latest features):

```bash
git clone --recurse-submodules https://github.com/cowdedroyal/code-atlas.git
cd code-atlas
uv sync
(cd frontend && npm ci && npm run build)

uv run codeatlas serve -r path/to/your-repo   # scan + build + serve http://127.0.0.1:8765
```

> **Package note:** The PyPI distribution name is **`repo-code-atlas`**; the CLI command is **`codeatlas`** and the Python package is **`code_atlas`**.

### Core CLI Commands (all emit JSON)

```bash
codeatlas scan                     # incremental Tree-sitter scan (only changed files re-parsed)
codeatlas scan --scip index.scip   # overlay compiler-grade SCIP references
codeatlas status                   # language coverage, symbol counts, semantic health & staleness
codeatlas show <id|name> --code    # inspect a file/symbol with callers, callees & source
codeatlas build -o _site           # build a static site for GitHub Pages (--no-source to omit code)
```

- `serve` scans and builds once, then watches `.codemap/` semantic files and rebuilds automatically on changes (disable with `--no-watch`).
- Tree-sitter grammars are downloaded on first use by `tree-sitter-language-pack` and cached locally.

---

## Letting an Agent Write the Meaning Layer

Install the bundled agent skill so Claude Code, Codex, or any Agent Skills-compatible assistant can map your repository:

```bash
codeatlas skill install                      # → ~/.claude/skills/codeatlas
codeatlas skill install --target agents      # → <repo>/.agents/skills/codeatlas
codeatlas skill install --target <directory> # → <directory>/codeatlas
```

Then ask your agent: **"map this repo"**. It drives these structured, revertible commands:

```bash
codeatlas outline                   # directories, entry points, key files & externals
codeatlas context <dir|region:id>   # members, docstrings, symbols, inbound/outbound dependencies
codeatlas agenda                    # prioritized semantic tasks (regionize, assign, link, refresh, annotate)
codeatlas validate -f cs.json       # dry-run a changeset; `apply -f cs.json` commits to .codemap/
codeatlas glossary apply -f gl.yaml # validate & write domain glossary for inline term popovers
codeatlas path <a> <b>              # verify call chains between two symbols for guided tours
codeatlas log / revert <run>        # inspect history or roll back any agent run
```

Regions are named by capability and tagged with one of eight architectural roles (`interface`, `orchestration`, `core`, `state`, `integration`, `presentation`, `foundation`, `tooling`). Every relation and tour step requires real code evidence; if underlying code changes, Code Atlas flags it stale in `agenda` until reviewed and confirmed (`confirm`).

---

## Interactive Explainer Cards

Explainer cards answer deep *"how does this actually work?"* questions with real data samples, live SVG state diagrams, charts, and anchored `B = f(A)` code flows stored in `.codemap/explainers/<id>/`.

```bash
codeatlas card compile specs/ -r . --apply --tour  # compile YAML specs with Tree-sitter line anchoring
codeatlas card search "pipeline"                   # find existing cards before authoring a new one
codeatlas card bake DIR                            # bake scenes, Vega-Lite charts, or sprite sheets
codeatlas card validate DIR                        # lint HTML/CSP security & verify every anchor exists
codeatlas card apply DIR                           # install into .codemap/explainers/ (revertible)
codeatlas card confirm ID                          # refresh anchors after reviewing a stale card
```

The card format, CSP security packer, component kit (`<ex-scene>`, `<ex-chart>`, `<ex-anim>`, `<ex-flow>`, `<ex-qa>`), and browser geometry auditor live in the companion repository **[atlas-explainer](https://github.com/cowdedroyal/atlas-explainer)** ([Live Map](https://cowdedroyal.github.io/atlas-explainer/)), mounted here at `extensions/atlas-explainer` and vendored into `src/code_atlas/explainer_kit/` via `uv run python scripts/sync_explainer_kit.py`.

---

## Language Support

| Tier | Languages | Capabilities |
|---|---|---|
| **Tier 1** | Python, TypeScript, TSX, JavaScript, Vue/Svelte `<script>` | Nested symbols, precise import bindings (relative, packages, `tsconfig` paths, re-exports, `__init__`, `sys.path`), `self`/`this`/`super` dispatch |
| **Tier 1** | Go, Java, Rust, C, C++, C# | Spec-driven walker: `go.mod`, Java packages, C# namespaces, Rust `crate`/`super`/`mod`, C/C++ `#include` header→definition redirection, receiver type inference |
| **Tier 2** | All other `tree-sitter-language-pack` grammars (Kotlin, Ruby, PHP, Swift, Scala, …) | Grammar structure symbols, `tags.scm` calls, path imports, same-package resolution |
| **Outline** | Markdown, YAML, TOML, JSON, SQL, Dockerfile, Makefile | Headings, top-level keys, tables, stages, targets; Markdown links become edges |

<details>
<summary><strong>Exploring the Map, Large Repositories & Development Details</strong></summary>

### Viewer Interactions
- **Level locking**: Click `L0` / `L1` / `L2` to lock a zoom level while panning; click empty canvas to clear focus.
- **Module scope**: L2 derives a card for top-level execution outside named declarations, folding declaration bodies while preserving original line numbers.
- **Responsive panes & syntax highlighting**: Left/right panes auto-size to your browser aspect ratio (drag edges to resize; double-click divider to reset). Syntax highlighting runs in Web Workers across 193 bundled `highlight.js` grammars plus Tree-sitter fallbacks.
- **Markdown preview**: Notes, rationales, tours, and `.md` files support rendered Preview/Source toggling with clickable repository links.

### Large Repository Baseline
Earlier benchmarks on a synthetic Python repo (**10,000 files / 170,000 symbols**, Windows laptop):
- Full parallel scan: `18 s` · Single-file incremental rescan: `9 s`
- `codeatlas build`: `13 s` (`graph.json` 3.5 MB, lazy search index 15 MB, 220 spatial chunks of ~330 KB)
- Region → symbol zoom: no main-thread task > 50 ms; ~4 chunks fetched per viewport

### Development & Testing

```bash
uv sync
uv run pytest
uv run python scripts/sync_explainer_kit.py --check
cd frontend && npm ci && npm test && npm run build && cd ..
uv run codeatlas build -r .
```

Design notes: [docs/design.md](docs/design.md) · [docs/explainer-design.md](docs/explainer-design.md) · [docs/validation.md](docs/validation.md)

</details>

---

## License

Apache-2.0 — see [LICENSE](LICENSE).
