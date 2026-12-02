"""Deterministic single-spec card & tour compiler (`codeatlas card compile`).

Eliminates LLM token waste on:
1. Counting source line numbers (resolves `match:` snippets via Tree-sitter across all supported languages)
2. Identifying inline boilerplate (`TYPE_CHECKING`, logger/telemetry calls folded automatically)
3. Re-copying spoken scripts across `script.md` -> `scene.yaml` -> `index.html` -> `card.yaml` -> `tour.json`
4. Hand-coding `<ex-map>` navigation bars and HTML wrappers
"""

from __future__ import annotations

import ast
import html
import re
import textwrap
from pathlib import Path

import yaml

from ..code_anchor import detect_noise_folds, resolve_anchor
from ..explainer_kit.media import BakeError, bake_card
from ..graphdata import Index, file_of, load_index
from . import changeset, store
from .explainers import apply_card, validate_card
from .store import REGION_PREFIX

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,62}$")
_SAFE_INLINE_HTML = re.compile(r'<(/?)(code|b|strong|em|i)\s*>|<a\s+href="(atlas://[^"<>\s]+)"\s*>|(</a\s*>)', re.I)


def _esc(s: str) -> str:
    return html.escape(str(s), quote=True)


def _rich_inline(text: str) -> str:
    """Escape untrusted text while preserving safe inline `<code>`, `<b>`, `<em>`, and `<a href="atlas://...">...</a>` tags."""
    out: list[str] = []
    pos = 0
    s = str(text or "")
    for m in _SAFE_INLINE_HTML.finditer(s):
        out.append(_esc(s[pos: m.start()]))
        if m.group(3):
            out.append(f'<a href="{_esc(m.group(3))}">')
        elif m.group(4):
            out.append("</a>")
        else:
            slash, tag = m.group(1), m.group(2).lower()
            out.append(f"<{slash}{tag}>")
        pos = m.end()
    out.append(_esc(s[pos:]))
    # Also convert markdown backticks ``foo`` when not already inside <code>
    rendered = "".join(out)
    return re.sub(r"`([^`<>]+)`", lambda m: f"<code>{m.group(1)}</code>", rendered)


def _symbol_span(idx: Index, target: str) -> tuple[str, tuple[int, int] | None]:
    canon = target if target.startswith(REGION_PREFIX) else idx.canonical(target)
    if canon.startswith(REGION_PREFIX):
        return canon, None
    rel_path = file_of(canon)
    sym = idx.symbols.get(canon)
    if sym:
        return rel_path, (int(sym["start"]), int(sym["end"]))
    return rel_path, None


def _missing_target_hint(idx: Index, raw_target: str) -> str:
    rel = file_of(raw_target)
    if rel in idx.mapped:
        cands = sorted(s["id"].split("#", 1)[1] for s in idx.symbols.values() if s["path"] == rel)
        if cands:
            sample = ", ".join(f"`{rel}#{c}`" for c in cands[:8])
            return f" (available symbols in `{rel}`: {sample})"
    return " (check `codeatlas show <file>`)"


_CJK = re.compile(r"[\u3000-\u303f\u3400-\u9fff\uff00-\uffef]")
_QUOTED = re.compile(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'')
_ELLIPSIS = re.compile(r"\.\.\.|…")
_TYPE_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]*$")
_BUILTIN_TYPES = frozenset({
    "str", "int", "float", "bool", "bytes", "None", "dict", "list", "set", "tuple", "frozenset", "object", "Any",
    "string", "number", "boolean", "unknown", "void", "Array", "Record", "Map", "Set", "Promise",
})
_CALLABLE_KINDS = ("function", "method")
_TYPE_KINDS = ("class", "struct", "interface", "type", "enum")


def _code_only(s: str) -> bool:
    """True when `s` has no CJK outside string literals: values and names stay pure code."""
    return not _CJK.search(_QUOTED.sub("", s))


def _has_ellipsis(s: str) -> bool:
    """True when `s` uses lazy `...` or `…` placeholders that hide concrete fields or arguments."""
    return bool(_ELLIPSIS.search(s))


def _io_scalar(v: object) -> str:
    if v is None:
        return "None"
    if isinstance(v, bool):
        return "True" if v else "False"
    return str(v).strip()


def _resolve_type_target(idx: Index, type_name: str, prefer_path: str = "") -> str | None:
    """Resolve an IO box `type:` name (e.g. `ModelResponse`) to its indexed class/type symbol ID."""
    typ = type_name.strip()
    if not typ or not _TYPE_IDENT.match(typ) or typ in _BUILTIN_TYPES:
        return None
    short = typ.rsplit(".", 1)[-1]
    cands: list[tuple[int, int, int, str]] = []
    for sym in idx.symbols.values():
        if sym.get("kind") not in _TYPE_KINDS:
            continue
        sid = sym["id"]
        sname = sym.get("name", "")
        if sname == short or sid.endswith(f"#{typ}") or sid.endswith(f".{typ}"):
            same_file = 1 if (prefer_path and sym.get("path") == prefer_path) else 0
            exact_qual = 1 if (sid.endswith(f"#{typ}") or sname == typ) else 0
            in_deg = int(sym.get("in") or 0)
            cands.append((same_file, exact_qual, in_deg, sid))
    if not cands:
        return None
    cands.sort(key=lambda x: (-x[0], -x[1], -x[2], len(x[3]), x[3]))
    return cands[0][3]


def _extract_python_class_fields(src: str, seen_keys: set[str], max_fields: int) -> list[dict]:
    """Extract declared class/dataclass/self attributes from a Python class snippet."""
    try:
        tree = ast.parse(textwrap.dedent(src))
    except SyntaxError:
        return []
    cls = next((n for n in tree.body if isinstance(n, ast.ClassDef)), None)
    if cls is None:
        return []
    found: list[dict] = []
    seen = set(seen_keys)

    def _add(name: str, val: str) -> None:
        if not name or name.startswith("__") or name in seen or len(found) >= max_fields:
            return
        val = " ".join(val.split())
        if not val or _has_ellipsis(val):
            return
        seen.add(name)
        found.append({"k": name[:40], "v": val[:160], "schema": True})

    for stmt in cls.body:
        if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
            ann = ast.unparse(stmt.annotation)
            if ann.startswith(("ClassVar", "typing.ClassVar")):
                continue
            if stmt.value is not None and not (isinstance(stmt.value, ast.Constant) and stmt.value.value is Ellipsis):
                val = f"{ann} = {ast.unparse(stmt.value)}"
            else:
                val = ann
            _add(stmt.target.id, val)
        elif isinstance(stmt, ast.FunctionDef) and stmt.name == "__init__":
            for sub in ast.walk(stmt):
                if isinstance(sub, ast.AnnAssign) and isinstance(sub.target, ast.Attribute):
                    if isinstance(sub.target.value, ast.Name) and sub.target.value.id == "self":
                        _add(sub.target.attr, ast.unparse(sub.annotation))
                elif isinstance(sub, ast.Assign):
                    for tgt in sub.targets:
                        if isinstance(tgt, ast.Attribute) and isinstance(tgt.value, ast.Name) and tgt.value.id == "self":
                            _add(tgt.attr, ast.unparse(sub.value))
    return found


def _extract_type_fields(repo: Path, idx: Index, type_target: str, seen_keys: set[str], max_fields: int = 20) -> list[dict]:
    """Read remaining declared fields of `type_target` so the UI can offer a 'Show all fields' button."""
    if max_fields <= 0:
        return []
    rel_path, span = _symbol_span(idx, type_target)
    if span and rel_path.endswith(".py"):
        try:
            lines = (repo / rel_path).read_text("utf-8", "replace").splitlines()
            snippet = "\n".join(lines[max(0, span[0] - 1): span[1]])
        except OSError:
            snippet = ""
        if snippet:
            fields = _extract_python_class_fields(snippet, seen_keys, max_fields)
            if fields:
                return fields
    # Fallback for non-Python languages: indexed child field/property symbols on this type.
    found: list[dict] = []
    seen = set(seen_keys)
    for sym in idx.symbols.values():
        if sym.get("parent") != type_target or sym.get("kind") not in ("field", "property", "attribute"):
            continue
        name = str(sym.get("name") or "").strip()
        if not name or name in seen or len(found) >= max_fields:
            continue
        sig = str(sym.get("sig") or "").strip()
        val = sig.split(":", 1)[1].strip() if ":" in sig else (sig or sym.get("kind", "field"))
        if _has_ellipsis(val):
            continue
        seen.add(name)
        found.append({"k": name[:40], "v": val[:160], "schema": True})
    return found


def _io_rows(fields: object, where: str, errors: list[str], *, max_rows: int = 8, allow_empty: bool = False) -> list[dict]:
    """`fields` mapping → rows. A value is a scalar, a list (shown as items), or `{v: summary, sub: ...}`."""
    if not isinstance(fields, dict) or (not fields and not allow_empty):
        errors.append(f"{where}: must be a mapping `field_name: example value` with 1–{max_rows} entries")
        return []
    if len(fields) > max_rows:
        errors.append(f"{where}: at most {max_rows} fields — put extra untouched fields under `more:`")
    rows: list[dict] = []
    for k, v in list(fields.items())[:max_rows]:
        k = str(k).strip()
        fw = f"{where}.{k}"
        if not k or len(k) > 40 or _CJK.search(k):
            errors.append(f"{fw}: field names are code identifiers (≤ 40 chars, no Chinese)")
            continue
        sub_raw = None
        if isinstance(v, dict) and set(v) <= {"v", "sub"} and "v" in v:
            summary, sub_raw = _io_scalar(v["v"]), v.get("sub")
        elif isinstance(v, (dict, list)):
            summary, sub_raw = "", v
        else:
            summary = _io_scalar(v)
        sub: list[list[str]] = []
        if isinstance(sub_raw, dict):
            sub = [[str(sk), _io_scalar(sv)] for sk, sv in list(sub_raw.items())[:12]]
        elif isinstance(sub_raw, list):
            sub = [[f"[{i}]", _io_scalar(sv)] for i, sv in enumerate(sub_raw[:12])]
        if not summary:
            inner = ", ".join(x[1] if isinstance(sub_raw, list) else x[0] for x in sub[:2])
            summary = f"[{inner}]" if isinstance(sub_raw, list) else f"{{{inner}}}"
        for text in [summary] + [x[1] for x in sub]:
            if _has_ellipsis(text):
                errors.append(
                    f"{fw}: value {text[:60]!r} contains `...` / `…` — never hide nested data behind ellipses; "
                    f"write concrete values inline or expand them with `{{v: 'Type(key=val)', sub: {{field: val}}}}`"
                )
                break
            if len(text) > 180:
                errors.append(
                    f"{fw}: value is {len(text)} chars (limit 180) — split nested fields into "
                    f"`{{v: 'Type(key=val)', sub: {{field: val}}}}` instead of using `...`"
                )
                break
            if not _code_only(text):
                errors.append(f"{fw}: value {text[:60]!r} mixes Chinese into code — values are code/literals only; "
                              f"move the explanation into `gist` or a `steps` text")
                break
        row: dict = {"k": k, "v": summary}
        if sub:
            row["sub"] = sub
        if isinstance(sub_raw, list) and len(sub_raw) > 2:
            row["n"] = len(sub_raw)
        rows.append(row)
    return rows


def _io_boxes(repo: Path, idx: Index, raw: object, where: str, errors: list[str], prefer_path: str = "") -> list[dict]:
    """`in:`/`out:` → `[{var, type?, type_target?, rows, more?}]`. One box per variable the function reads or produces."""
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, list) or not 1 <= len(raw) <= 3:
        errors.append(f"{where}: must be a list of 1–3 boxes `{{var, type, fields, more?}}`")
        return []
    boxes: list[dict] = []
    for bi, b in enumerate(raw):
        bw = f"{where}[{bi}]"
        if not isinstance(b, dict):
            errors.append(f"{bw}: must be `{{var, type, fields, more?}}`")
            continue
        var = str(b.get("var") or "").strip()
        typ = str(b.get("type") or "").strip()
        if not var or len(var) > 60 or not _code_only(var):
            errors.append(f"{bw}.var: the variable or argument name as written in code (e.g. `result`, `self`)")
            continue
        if len(typ) > 60 or not _code_only(typ):
            errors.append(f"{bw}.type: a code type name (e.g. `RunResult`), ≤ 60 chars, no Chinese")
            continue
        rows = _io_rows(b.get("fields"), f"{bw}.fields", errors, max_rows=8)
        more_rows: list[dict] = []
        if b.get("more") is not None:
            more_rows = _io_rows(b.get("more"), f"{bw}.more", errors, max_rows=24, allow_empty=True)
        box: dict = {"var": var, "rows": rows}
        if typ:
            box["type"] = typ
            type_target = _resolve_type_target(idx, typ, prefer_path)
            if type_target:
                box["type_target"] = type_target
                seen = {r["k"] for r in rows} | {r["k"] for r in more_rows}
                auto_more = _extract_type_fields(repo, idx, type_target, seen, max_fields=24 - len(more_rows))
                if auto_more:
                    more_rows.extend(auto_more)
        if more_rows:
            box["more"] = more_rows
        boxes.append(box)
    return boxes


def _compile_unit_steps(repo: Path, idx: Index, raw: object, canon: str, uwhere: str,
                        in_keys: set[str], out_keys: set[str], errors: list[str]) -> list[dict]:
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > 4:
        errors.append(f"{uwhere}.steps: must be a list of at most 4 steps")
        return []
    steps: list[dict] = []
    for si, s in enumerate(raw):
        sw = f"{uwhere}.steps[{si}]"
        if not isinstance(s, dict):
            errors.append(f"{sw}: must be `{{text, match, reads, writes}}`")
            continue
        text = str(s.get("text") or "").strip()
        if not text or len(text) > 40:
            errors.append(f"{sw}.text: one short plain-language sentence, ≤ 40 chars")
            continue
        at_raw = str(s.get("at") or "").strip().removeprefix("atlas://")
        at = idx.canonical(at_raw) if at_raw else canon
        if not idx.exists(at):
            errors.append(f"{sw}.at: symbol {at_raw!r} not found in index{_missing_target_hint(idx, at_raw)}")
            continue
        step: dict = {"text": text, "target": at}
        match = str(s.get("match") or "").strip()
        if match:
            rel_path, span = _symbol_span(idx, at)
            try:
                ftext = (repo / rel_path).read_text("utf-8", "replace")
            except OSError:
                ftext = ""
            sp = resolve_anchor(ftext, rel_path, (idx.mapped.get(rel_path) or {}).get("lang"), match, within_span=span)
            if sp is None:
                errors.append(f"{sw}.match: {match!r} not found in `{at}` — copy a fragment of the exact source line")
                continue
            step["lines"] = [sp[0], sp[1]]
        for key, allowed in (("reads", in_keys), ("writes", out_keys)):
            names = s.get(key) or []
            if isinstance(names, str):
                names = [names]
            bad = [n for n in names if str(n) not in allowed]
            if bad:
                side = "in" if key == "reads" else "out"
                errors.append(f"{sw}.{key}: {bad} are not fields of `{side}` (have: {sorted(allowed)})")
            elif names:
                step[key] = [str(n) for n in names]
        steps.append(step)
    return steps


def _compile_flow_unit(repo: Path, idx: Index, u: dict, canon: str, uwhere: str, errors: list[str]) -> dict | None:
    """Structured unit: `call` + `gist` + `in` boxes → `steps` → `out` boxes (B = f(A) with one concrete example)."""
    n_err = len(errors)
    kind = (idx.symbols.get(canon) or {}).get("kind")
    call = str(u.get("call") or "").strip()
    gist = str(u.get("gist") or u.get("role") or "").strip()
    if call and _has_ellipsis(call):
        errors.append(
            f"{uwhere}.call: do not use `...` / `…` in `call` ({call[:60]!r}) — "
            f"write the real argument names/variables from the running example"
        )
    if call and (len(call) > 180 or not _code_only(call)):
        errors.append(f"{uwhere}.call: the call as code, e.g. `state = result.to_state()` (≤ 180 chars, no Chinese)")
    if not gist or len(gist) > 60:
        errors.append(f"{uwhere}.gist: one plain-language sentence saying what it turns the input into (≤ 60 chars)")
    u_obj: dict = {"target": canon, "gist": gist}
    if call:
        u_obj["call"] = call
    if kind in _CALLABLE_KINDS:
        if not call:
            errors.append(f"{uwhere}.call: functions need the call line with real names, e.g. `state = result.to_state()`")
        if u.get("in") is None or u.get("out") is None:
            errors.append(f"{uwhere}: functions need both `in` and `out` boxes filled with the running example")
    prefer_path = file_of(canon)
    for side in ("in", "out"):
        if u.get(side) is not None:
            u_obj[side] = _io_boxes(repo, idx, u[side], f"{uwhere}.{side}", errors, prefer_path=prefer_path)
    in_keys = {r["k"] for b in u_obj.get("in", []) for r in (b["rows"] + b.get("more", []))}
    out_keys = {r["k"] for b in u_obj.get("out", []) for r in (b["rows"] + b.get("more", []))}
    mark = u.get("mark") or []
    if isinstance(mark, str):
        mark = [mark]
    bad = [m for m in mark if m not in out_keys]
    if bad:
        errors.append(f"{uwhere}.mark: {bad} are not `out` fields (have: {sorted(out_keys)})")
    for b in u_obj.get("out", []):
        for r in b["rows"]:
            if r["k"] in mark:
                r["mark"] = True
    steps = _compile_unit_steps(repo, idx, u.get("steps"), canon, uwhere, in_keys, out_keys, errors)
    if steps:
        u_obj["steps"] = steps
    return u_obj if len(errors) == n_err else None


def _compile_step_units(repo: Path, idx: Index, raw_units: list, where: str, errors: list[str]) -> dict | None:
    if not isinstance(raw_units, list) or not raw_units:
        errors.append(f"{where}.units: must be a non-empty list of 1–4 minimal symbol units")
        return None
    compiled_units: list[dict] = []
    for ui, u in enumerate(raw_units[:4]):
        uwhere = f"{where}.units[{ui}]"
        if not isinstance(u, dict):
            errors.append(f"{uwhere}: must be an object with `symbol` (or `target`), `in`, and `out`")
            continue
        raw_t = str(u.get("symbol") or u.get("target") or u.get("id") or "").strip()
        if raw_t.startswith("atlas://"):
            raw_t = raw_t[len("atlas://"):]
        if not raw_t:
            errors.append(f"{uwhere}: missing `symbol` (e.g. `src/foo.py#Bar.run`)")
            continue
        canon = raw_t if raw_t.startswith(REGION_PREFIX) else idx.canonical(raw_t)
        if canon.startswith(REGION_PREFIX):
            errors.append(f"{uwhere}: `{raw_t}` is a region — `units` must name minimal code/doc symbol units (`path#Symbol`)")
            continue
        if not idx.exists(canon):
            errors.append(f"{uwhere}: symbol {raw_t!r} not found in index{_missing_target_hint(idx, raw_t)}")
            continue
        rel_path, sym_span = _symbol_span(idx, canon)
        fmeta = idx.mapped.get(rel_path) or {}
        if "#" not in canon and fmeta.get("kind") in ("source", "test") and int(fmeta.get("lines") or 0) > 80:
            errors.append(
                f"{uwhere}: `{canon}` is a {fmeta.get('lines')}-line file — pick a minimal symbol unit "
                f"`{canon}#<Symbol>` (function, method, field, or class){_missing_target_hint(idx, canon)}"
            )
            continue
        if any(isinstance(u.get(k), str) for k in ("in", "out", "input", "output")):
            errors.append(
                f"{uwhere} (`{canon}`): `in`/`out` are boxes, not sentences — write "
                f"`in: [{{var: result, type: RunResult, fields: {{input: '\"...\"'}}}}]` (see builder.md §三)"
            )
            continue
        flow = _compile_flow_unit(repo, idx, u, canon, uwhere, errors)
        if flow:
            compiled_units.append(flow)
    if not compiled_units:
        return None
    return {
        "target": compiled_units[0]["target"],
        "units": compiled_units,
    }


def _compile_step_code(repo: Path, idx: Index, raw_code: object, where: str, errors: list[str]) -> dict | None:
    if not raw_code:
        return None
    if isinstance(raw_code, dict) and isinstance(raw_code.get("units"), list):
        return _compile_step_units(repo, idx, raw_code["units"], where, errors)
    if isinstance(raw_code, str):
        raw_code = {"target": raw_code}
    if not isinstance(raw_code, dict):
        errors.append(f"{where}.code: must be an object with `target` and `blocks`")
        return None
    raw_target = str(raw_code.get("target") or raw_code.get("file") or raw_code.get("at") or "").strip()
    if raw_target.startswith("atlas://"):
        raw_target = raw_target[len("atlas://"):]
    if not raw_target:
        errors.append(f"{where}.code: missing `target` (file path or `path#Symbol`)")
        return None
    canon = raw_target if raw_target.startswith(REGION_PREFIX) else idx.canonical(raw_target)
    if canon.startswith(REGION_PREFIX):
        return {"target": canon}
    if not idx.exists(canon):
        errors.append(f"{where}.code.target: {raw_target!r} not found in index (check `codeatlas show`)")
        return None

    rel_path, sym_span = _symbol_span(idx, canon)
    fmeta = idx.mapped.get(rel_path)
    if not fmeta:
        errors.append(f"{where}.code.target: `{rel_path}` is not a mapped file")
        return None
    try:
        file_text = (repo / rel_path).read_text("utf-8", "replace")
    except OSError as e:
        errors.append(f"{where}.code.target: cannot read `{rel_path}` ({e})")
        return None
    lang = fmeta.get("lang")
    total_lines = max(1, len(file_text.splitlines()))

    compiled_blocks: list[dict] = []
    raw_blocks = raw_code.get("blocks")
    if isinstance(raw_blocks, list) and raw_blocks:
        for bi, blk in enumerate(raw_blocks[:6], 1):
            bwhere = f"{where}.code.blocks[{bi - 1}]"
            if not isinstance(blk, dict):
                errors.append(f"{bwhere}: must be an object with `match` (or `lines`) and `body`")
                continue
            body = str(blk.get("body") or blk.get("note") or blk.get("text") or "").strip()
            if not body:
                errors.append(f"{bwhere}: `body` is required — explain what these lines do and how they align with the diagram")
                continue
            span: tuple[int, int] | None = None
            match_str = str(blk.get("match") or blk.get("anchor") or "").strip()
            if match_str:
                span = resolve_anchor(file_text, rel_path, lang, match_str, within_span=sym_span)
                if span is None:
                    span_hint = f" (lines {sym_span[0]}–{sym_span[1]})" if sym_span else ""
                    errors.append(
                        f"{bwhere}: match phrase {match_str!r} not found in `{canon}`{span_hint} — "
                        "copy an exact code/heading substring from `codeatlas show <target> --code`"
                    )
                    continue
            elif isinstance(blk.get("lines"), list) and len(blk["lines"]) == 2:
                a, b = int(blk["lines"][0]), int(blk["lines"][1])
                span = (max(1, min(a, b)), min(total_lines, max(a, b)))
            elif isinstance(blk.get("line"), int):
                a = int(blk["line"])
                b = int(blk.get("end") or a)
                span = (max(1, min(a, b)), min(total_lines, max(a, b)))
            else:
                errors.append(f"{bwhere}: provide `match: \"<exact code snippet>\"` so Tree-sitter can anchor the lines")
                continue
            b_obj: dict = {"line": span[0], "end": span[1], "body": body[:360]}
            lbl = str(blk.get("label") or blk.get("title") or "").strip()
            if lbl:
                b_obj["label"] = lbl[:120]
            compiled_blocks.append(b_obj)
    elif raw_code.get("match"):
        span = resolve_anchor(file_text, rel_path, lang, str(raw_code["match"]), within_span=sym_span)
        if span is None:
            errors.append(f"{where}.code: match {raw_code['match']!r} not found in `{canon}`")
            return None
        note_txt = str(raw_code.get("note") or raw_code.get("body") or "").strip()
        if note_txt:
            compiled_blocks.append({"line": span[0], "end": span[1], "body": note_txt[:360]})

    ranges: list[list[int]] = []
    if compiled_blocks:
        ranges = [[b["line"], b["end"]] for b in compiled_blocks]
    elif isinstance(raw_code.get("lines"), list) and len(raw_code["lines"]) == 2 and all(isinstance(x, int) for x in raw_code["lines"]):
        a, b = raw_code["lines"]
        ranges = [[max(1, min(a, b)), min(total_lines, max(a, b))]]
    elif sym_span:
        ranges = [[sym_span[0], min(sym_span[1], sym_span[0] + 25)]]

    keep_lines: set[int] = set()
    for a, b in ranges:
        keep_lines.update(range(a, b + 1))

    skips: list[dict] = []
    for sk in (raw_code.get("skip") or raw_code.get("skips") or []):
        if not isinstance(sk, dict):
            continue
        reason = str(sk.get("reason") or "外围校验与样板逻辑").strip()[:160]
        if sk.get("match"):
            sp = resolve_anchor(file_text, rel_path, lang, str(sk["match"]), within_span=sym_span)
            if sp and not any(ln in keep_lines for ln in range(sp[0], sp[1] + 1)):
                skips.append({"from": sp[0], "to": sp[1], "reason": reason})
        elif isinstance(sk.get("from"), int) and isinstance(sk.get("to"), int):
            skips.append({"from": int(sk["from"]), "to": int(sk["to"]), "reason": reason})

    if ranges:
        win_lo = max(1, min(r[0] for r in ranges) - 4)
        win_hi = min(total_lines, max(r[1] for r in ranges) + 6)
        auto_noise = detect_noise_folds(file_text, rel_path, lang, win_lo, win_hi, keep_lines=keep_lines)
        for nf in auto_noise:
            if not any(s["from"] <= nf["from"] and nf["to"] <= s["to"] for s in skips):
                skips.append(nf)
        skips.sort(key=lambda x: x["from"])

    out: dict = {"target": canon}
    if ranges:
        out["ranges"] = ranges[:8]
    if compiled_blocks:
        out["blocks"] = compiled_blocks
    if skips:
        out["skips"] = skips[:10]
    note = str(raw_code.get("note") or "").strip()
    if note:
        out["note"] = note[:240]
    return out


def _render_card_html(spec: dict, scene_name: str, nav_items: list[tuple[str, str]]) -> str:
    cid = spec["id"]
    title = _esc(spec["title"])
    parts = [
        "<!doctype html>",
        '<html lang="zh">',
        "<head>",
        '  <meta charset="utf-8">',
        f"  <title>{title}</title>",
        '  <link rel="stylesheet" href="atlas-kit:1.css">',
        "</head>",
        "<body>",
    ]
    if nav_items:
        spans = []
        for item_id, label in nav_items:
            cls = ' class="on"' if item_id == cid else ""
            prefix = "★ " if item_id == cid and not label.startswith(("0.", "★")) else ""
            spans.append(f"<span{cls}>{_esc(prefix + label)}</span>")
        parts.append("  <ex-map>" + "<i>→</i>".join(spans) + "</ex-map>")

    lead = str(spec.get("lead") or spec.get("summary") or "").strip()
    if lead:
        parts.append(f'  <p class="ex-lead">{_rich_inline(lead)}</p>')

    oq = spec.get("opening_quiz")
    if isinstance(oq, dict) and oq.get("q") and oq.get("a"):
        parts.extend([
            '  <details class="ex-quiz">',
            f'    <summary>{_rich_inline(oq["q"])}</summary>',
            f'    <p>{_rich_inline(oq["a"])}</p>',
            "  </details>",
        ])

    scene_spec = spec.get("scene") or {}
    caption = _esc(str(scene_spec.get("caption") or spec.get("summary") or spec["title"]).strip())
    source_attr = "real" if scene_spec.get("source") == "real" else "illustrative"
    origin_attr = f' origin="{_esc(scene_spec["origin"])}"' if source_attr == "real" and scene_spec.get("origin") else ""
    parts.append(f'  <ex-scene src="atlas-media:{scene_name}" source="{source_attr}"{origin_attr} caption="{caption}"></ex-scene>')

    tradeoff = spec.get("tradeoff")
    if isinstance(tradeoff, dict) and tradeoff.get("naive") and tradeoff.get("pick"):
        n_lbl = _esc(tradeoff.get("naive_label") or "平庸/直觉做法")
        p_lbl = _esc(tradeoff.get("pick_label") or "本仓破局巧思与真实代价")
        parts.extend([
            "  <ex-tradeoff>",
            f'    <ex-alt label="{n_lbl}">{_rich_inline(tradeoff["naive"])}</ex-alt>',
            f'    <ex-pick label="{p_lbl}">{_rich_inline(tradeoff["pick"])}</ex-pick>',
            "  </ex-tradeoff>",
        ])

    quizzes = spec.get("quizzes")
    if isinstance(quizzes, list) and quizzes:
        parts.append("  <h3>面试被追问也不卡壳</h3>")
        for qz in quizzes[:4]:
            if not isinstance(qz, dict) or not qz.get("q") or not qz.get("a"):
                continue
            parts.extend([
                '  <details class="ex-quiz">',
                f'    <summary>{_rich_inline(qz["q"])}</summary>',
                f'    <p>{_rich_inline(qz["a"])}</p>',
                "  </details>",
            ])

    brief = spec.get("brief")
    if isinstance(brief, dict) and (brief.get("where") or brief.get("pitfalls")):
        parts.append("  <ex-brief>")
        if brief.get("where"):
            parts.append(f'    <div><b>改代码找哪儿</b><span>{_rich_inline(brief["where"])}</span></div>')
        if brief.get("pitfalls"):
            parts.append(f'    <div><b>容易踩的坑</b><span>{_rich_inline(brief["pitfalls"])}</span></div>')
        parts.append("  </ex-brief>")

    parts.extend([
        '  <script src="atlas-kit:1.js"></script>',
        "</body>",
        "</html>",
        "",
    ])
    return "\n".join(parts)


def _nav_label_for(spec: dict, idx_pos: int) -> str:
    explicit = str(spec.get("nav_label") or "").strip()
    if explicit:
        return f"0. {explicit}" if spec.get("kind") == "blueprint" and not explicit.startswith("0") else (
            explicit if explicit[0].isdigit() or explicit.startswith("★") else f"{idx_pos}. {explicit}"
        )
    cleaned = re.sub(r"^(?:★\s*)?\d+\s*[.、:：｜|-]\s*", "", str(spec.get("title") or "")).strip()
    short = cleaned[:10] + ("…" if len(cleaned) > 10 else "")
    return f"0. {short or '全景主骨架'}" if spec.get("kind") == "blueprint" else f"{idx_pos}. {short}"


def compile_one_spec(
    repo: Path,
    idx: Index,
    spec_path: Path,
    out_card_dir: Path,
    nav_items: list[tuple[str, str]] | None = None,
    browser: bool = True,
) -> dict:
    try:
        spec = yaml.safe_load(spec_path.read_text("utf-8")) or {}
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as e:
        return {"ok": False, "id": spec_path.stem, "errors": [f"{spec_path.name}: invalid YAML ({e})"], "warnings": []}
    if not isinstance(spec, dict):
        return {"ok": False, "id": spec_path.stem, "errors": [f"{spec_path.name}: spec must be a YAML mapping"], "warnings": []}

    errors: list[str] = []
    cid = str(spec.get("id") or spec_path.stem.removesuffix(".spec")).strip()
    if not _ID_RE.match(cid):
        errors.append(f"{spec_path.name}: `id` {cid!r} must use lowercase letters, digits, `-` or `_`")
    kind = str(spec.get("kind") or ("blueprint" if cid == "repo-blueprint" else "decision")).strip()
    if kind not in ("blueprint", "decision", "drilldown"):
        errors.append(f"{spec_path.name}: `kind` must be `blueprint`, `decision`, or `drilldown`")
    title = str(spec.get("title") or "").strip()
    if not title:
        errors.append(f"{spec_path.name}: `title` is required")
    summary = str(spec.get("summary") or spec.get("lead") or title).strip()[:280]

    scene_raw = spec.get("scene")
    if not isinstance(scene_raw, dict) or not isinstance(scene_raw.get("steps"), list):
        errors.append(f"{spec_path.name}: `scene` with `nodes`, `edges`, and `steps` is required")
        return {"ok": False, "id": cid, "errors": errors, "warnings": []}

    compiled_steps: list[dict] = []
    auto_anchors: list[str] = []
    first_block_bodies: list[str] = []
    dynamic_step_count = 0
    _DYNAMIC_KEYS = ("patch", "append", "pop", "rows", "badge", "text", "sub", "value", "tone", "show", "hide", "move")
    for si, st in enumerate(scene_raw["steps"], 1):
        if not isinstance(st, dict):
            errors.append(f"{spec_path.name}: scene.steps[{si - 1}] must be an object")
            continue
        if any(st.get(dk) for dk in _DYNAMIC_KEYS):
            dynamic_step_count += 1
        st_copy = {k: v for k, v in st.items() if k not in ("code", "spotlight", "units")}
        if isinstance(st.get("units"), list):
            comp_c = _compile_step_units(repo, idx, st["units"], f"{spec_path.name}:steps[{si - 1}]", errors)
        else:
            raw_c = st.get("code") if "code" in st else st.get("spotlight")
            comp_c = _compile_step_code(repo, idx, raw_c, f"{spec_path.name}:steps[{si - 1}]", errors)
        if comp_c:
            st_copy["code"] = comp_c
            for u in (comp_c.get("units") or []):
                ut = u.get("target")
                if ut and ut not in auto_anchors:
                    auto_anchors.append(ut)
            t_node = comp_c["target"]
            if t_node not in auto_anchors:
                auto_anchors.append(t_node)
            if comp_c.get("blocks"):
                first_block_bodies.append(comp_c["blocks"][0]["body"])
        compiled_steps.append(st_copy)

    if len(compiled_steps) >= 4 and dynamic_step_count < 2 and spec.get("require_dynamic", True):
        # Enforce lively v6-style animations on newly authored unit-based specs!
        uses_units = any(isinstance(st, dict) and ("units" in st or (isinstance(st.get("code"), dict) and "units" in st["code"])) for st in scene_raw["steps"])
        if uses_units:
            errors.append(
                f"{spec_path.name}: animation has only {dynamic_step_count} dynamic state step(s) across {len(compiled_steps)} steps — "
                "add `patch:` (updating record/list rows), `append:`, or `badge:` on at least 2 steps so state evolves on screen!"
            )

    # Guard against lazy copy-pasted block commentary across 3+ frames.
    if len(first_block_bodies) >= 3:
        from collections import Counter
        most_body, cnt = Counter(first_block_bodies).most_common(1)[0]
        if cnt >= 3:
            errors.append(
                f"{spec_path.name}: identical code callout `{most_body[:36]}…` was copy-pasted across {cnt} steps — "
                "write frame-specific commentary matching what each step actually explains"
            )

    if errors:
        return {"ok": False, "id": cid, "errors": errors, "warnings": []}

    raw_anchors = spec.get("anchors") if isinstance(spec.get("anchors"), list) else []
    anchors: list[str] = []
    for a in [*raw_anchors, *auto_anchors]:
        if isinstance(a, str) and a.strip() and a.strip() not in anchors:
            anchors.append(a.strip())
    if not anchors:
        return {"ok": False, "id": cid, "errors": [f"{spec_path.name}: needs at least one anchor or step `code.target`"], "warnings": []}

    questions = spec.get("questions") if isinstance(spec.get("questions"), list) and spec.get("questions") else [
        str(spec.get("lead") or title).strip()
    ]
    questions = [str(q).strip() for q in questions if str(q).strip()][:5]

    manifest = {
        "kit": 1,
        "id": cid,
        "kind": kind,
        "title": title,
        "questions": questions,
        "summary": summary,
        "anchors": anchors[:12],
        "tags": [str(t) for t in (spec.get("tags") or [kind])][:8],
        "language": str(spec.get("language") or "zh"),
    }
    if isinstance(spec.get("context"), dict):
        manifest["context"] = spec["context"]

    scene_name = "blueprint" if kind == "blueprint" else "decision"
    scene_doc = {
        "layout": scene_raw.get("layout", "flow"),
        **({"columns": scene_raw["columns"]} if "columns" in scene_raw else {}),
        **({"size": scene_raw["size"]} if "size" in scene_raw else {}),
        "nodes": scene_raw.get("nodes") or [],
        "edges": scene_raw.get("edges") or [],
        "steps": compiled_steps,
    }

    out_card_dir.mkdir(parents=True, exist_ok=True)
    scenes_dir = out_card_dir / "media" / "scenes"
    scenes_dir.mkdir(parents=True, exist_ok=True)
    (out_card_dir / "card.yaml").write_text(
        yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False, width=110, default_flow_style=False),
        "utf-8",
    )
    (scenes_dir / f"{scene_name}.yaml").write_text(
        yaml.safe_dump(scene_doc, allow_unicode=True, sort_keys=False, width=110, default_flow_style=False),
        "utf-8",
    )
    effective_nav = nav_items or [(cid, _nav_label_for({**spec, "kind": kind}, 0 if kind == "blueprint" else 1))]
    (out_card_dir / "index.html").write_text(_render_card_html({**spec, "id": cid, "title": title}, scene_name, effective_nav), "utf-8")

    try:
        bake_card(out_card_dir)
    except BakeError as e:
        return {"ok": False, "id": cid, "errors": [str(e)], "warnings": []}

    val = validate_card(repo, out_card_dir, idx=idx, browser=browser)
    return {
        **val,
        "id": cid,
        "kind": kind,
        "order": int(spec.get("order", 0 if kind == "blueprint" else 99)),
        "compiled_dir": str(out_card_dir),
        "tour_at": str(spec.get("tour_at") or anchors[0]),
        "tour_text": str(spec.get("tour_text") or summary)[:200],
        "title": title,
    }


def compile_specs(
    repo: Path,
    source: Path,
    out_dir: Path | None = None,
    apply: bool = False,
    build_tour: bool = False,
    tour_id: str = "architecture-highlights",
    tour_title: str | None = None,
    browser: bool = True,
) -> dict:
    idx = load_index(repo)
    if not idx.mapped:
        return {"ok": False, "errors": ["structure index is empty — run `codeatlas scan` first"]}

    if source.is_file():
        spec_files = [source]
        base_out = out_dir or (source.parent / "_compiled")
    elif source.is_dir():
        spec_files = [
            p for p in (
                sorted(source.glob("*.yaml")) + sorted(source.glob("*.yml"))
            )
            if not p.name.startswith("_") and not p.name.lower().startswith("glossary.")
        ]
        if not spec_files:
            return {"ok": False, "errors": [f"{source}: no `*.yaml` card specs found"]}
        base_out = out_dir or (source / "_compiled")
    else:
        return {"ok": False, "errors": [f"{source}: path does not exist"]}

    # Pre-read metadata to order specs and generate a unified `<ex-map>` across all cards when compiling a directory.
    raw_metas = []
    for sp in spec_files:
        try:
            d = yaml.safe_load(sp.read_text("utf-8")) or {}
        except Exception:
            d = {}
        cid = str(d.get("id") or sp.stem.removesuffix(".spec")).strip() if isinstance(d, dict) else sp.stem
        kind = str((d.get("kind") if isinstance(d, dict) else None) or ("blueprint" if cid == "repo-blueprint" else "decision"))
        order = int(d.get("order", 0 if kind == "blueprint" else 50)) if isinstance(d, dict) and isinstance(d.get("order"), int) else (0 if kind == "blueprint" else 50)
        raw_metas.append((0 if kind == "blueprint" else 1, order, cid, sp, d if isinstance(d, dict) else {}))
    raw_metas.sort(key=lambda x: (x[0], x[1], x[2]))

    nav_items = [
        (cid, _nav_label_for({**d, "kind": "blueprint" if rank0 == 0 else d.get("kind", "decision")}, pos))
        for pos, (rank0, _, cid, _, d) in enumerate(raw_metas)
    ] if len(raw_metas) > 1 else None

    results = []
    all_errors: list[str] = []
    all_warnings: list[str] = []
    for _, _, cid, sp, _ in raw_metas:
        rep = compile_one_spec(repo, idx, sp, base_out / cid, nav_items=nav_items, browser=browser)
        results.append(rep)
        for e in rep.get("errors") or []:
            all_errors.append(f"[{cid}] {e}")
        for w in rep.get("warnings") or []:
            all_warnings.append(f"[{cid}] {w}")

    if all_errors:
        return {"ok": False, "errors": all_errors, "warnings": all_warnings, "cards": [r["id"] for r in results]}

    applied: list[str] = []
    if apply:
        for rep in results:
            ap = apply_card(repo, Path(rep["compiled_dir"]), idx=idx, browser=False)
            if not ap.get("ok"):
                return {"ok": False, "errors": ap.get("errors", []), "warnings": all_warnings}
            applied.append(rep["id"])

    tour_report = None
    if build_tour and len(results) >= 2:
        if not apply:
            return {"ok": False, "errors": ["`--tour` requires `--apply` so the referenced cards exist in `.codemap/explainers/`"]}
        cs = {
            "intent": "compile-architecture-tour",
            "tours": [{
                "op": "upsert",
                "id": tour_id,
                "mode": "architecture",
                "title": (tour_title or f"{repo.name} 主骨架与核心亮点带读")[:60],
                "summary": "先摸清全局主骨架，再逐个拆解核心技术亮点并对照真代码与生词卡认门。",
                "steps": [
                    {"at": r["tour_at"], "text": r["tour_text"], "card": r["id"]}
                    for r in results
                ],
            }],
        }
        tour_report = changeset.apply(repo, cs)
        if not tour_report.get("ok"):
            return {"ok": False, "errors": tour_report.get("errors", []), "warnings": all_warnings, "applied_cards": applied}

    return {
        "ok": True,
        "cards": [r["id"] for r in results],
        "compiled_dir": str(base_out),
        **({"applied": applied} if apply else {}),
        **({"tour": tour_id} if tour_report else {}),
        "warnings": all_warnings,
    }
