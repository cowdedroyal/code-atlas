# Tours: walking a reader through architecture or one flow

A tour is the fastest way into an unfamiliar codebase, played stop by stop on the map. Choose the mode that fits the reader's goal:

- **`mode: "architecture"` (default for onboarding & design ownership)**: 4–8 stops walking through the **key architectural stages and design decisions** (skipping boilerplate/plumbing completely). Stops may point directly to `region:<id>`, a file, or a key symbol, and do **not** require a 6-hop static call chain between consecutive stops. Pair each stop with a Blueprint or Decision card from the `explain` skill.
- **`mode: "flow"` (default when omitted, for runtime tracing/debugging)**: 4–10 stops tracing one execution flow ("what happens when a request comes in"), where every step must be reachable within 6 hops or via `via_relation`.

## Choosing stops

- **Architecture tour**: Start with the system's core blueprint (`region:<id>`), then stop only at the 4–7 places where a non-obvious design trade-off, core data/algorithm transformation, or cross-module contract lives. Skip CLI parsing, startup scripts, logging, config loaders, and ordinary CRUD wrappers.
- **Flow tour**: Start where the outside world comes in (route handler, CLI command, message consumer, UI event) and end where the flow produces its effect. 4–10 steps.

## Each step

```json
{"at": "region:core-runtime", "text": "Owns the explicit turn loop so retries, budgets and tracing stay decoupled from model adapters.", "card": "dec-explicit-loop"}
```

- `at` is a `region:<id>` (in `mode: "architecture"`), a symbol id, or a file.
- Use IDs from `show`/`context`; generated viewer `path#@module` cards are not valid tour stops.
- `text` (≤ 220 chars) says **why this stage/decision exists and what trade-off it makes** — not what the function is called or its parameter list.
- Skip plumbing (wrappers, logging, small helpers, boilerplate startup scripts).

## Connectivity (`mode: "flow"` vs `mode: "architecture"`)

- In **`mode: "architecture"`**, steps connect conceptually across stages (for example, offline pipeline → disk artifact → runtime loader → inference server), so `validate` does not require a 6-hop static call path. If a `via_relation` is named it is still checked; if two code steps happen to have a call path, the map draws it.
- In **`mode: "flow"`**, every step after the first must be reachable from some earlier step within 6 hops (or via `via_relation` for links static analysis cannot see). Use `codeatlas path <a> <b>` while drafting.

## Hanging a step card

A step may name an explainer card:

```json
{"at": "pointcept/engines/train.py#Trainer.__init__", "text": "Assembles model, data, optimiser and hooks.",
 "card": "stage1-trainer-init"}
```

The card must already be applied, and one of its anchors must cover the step: the symbol itself, a symbol inside it,
or the file that holds it. `validate` rejects a card whose anchors explain somewhere else. In the viewer the step then
shows *Explain this step*, which opens that card without leaving the tour. Keep one card per step, and keep it small
(10–20 frames): the point of the tour is that the reader loads one step at a time, not one enormous page.

## Keeping tours true

Each step is anchored to its code. When a step's code changes the tour shows as `stale`; when consecutive
steps stop being connected it is `broken`; both appear under `agenda --type refresh` as `tour:<id>`.
Re-read and repair the steps, then validate/apply and check the refresh agenda. `codeatlas tours` lists every step
with its kind (file or symbol), the file's symbol count, and its card — a file step with many symbols is the first
thing to split, and a missing or mis-anchored card shows up before a reader hits it. Use `{"op":"confirm","id":"<tour-id>"}` for a still-correct tour; confirmation checks connectivity
and refreshes all step anchors. An unchanged upsert keeps its prior anchors.
