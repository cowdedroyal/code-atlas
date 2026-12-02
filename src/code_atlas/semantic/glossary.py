"""Repository-wide domain glossary (`.codemap/glossary.yaml`).

Written once per repository so every code panel and spotlight frame automatically gets
dashed-underline term explanations (`shape`, plain-spoken `what`, concrete `example`, and
auto-resolved definition jump `target`) without repeating term definitions on every card frame.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from ..graphdata import Index, load_index
from . import store

FILENAME = "glossary.yaml"
_IDENT_RE = re.compile(r"^[A-Za-z_$][A-Za-z0-9_$.-]{0,63}$")
_TYPE_TOKEN_RE = re.compile(r"[A-Z][A-Za-z0-9_]{2,}")


def glossary_path(repo: Path) -> Path:
    return store.root(repo) / FILENAME


def _auto_resolve_target(idx: Index, term: str, shape: str) -> str | None:
    """Deterministically link a glossary term to its best symbol definition in `idx` when `target` was omitted."""
    candidates = [term.split(".")[-1]]
    for m in _TYPE_TOKEN_RE.findall(shape or ""):
        if m not in candidates:
            candidates.append(m)
    best_id = None
    best_score = -1.0
    for cand in candidates:
        for sid, sym in idx.symbols.items():
            if sym["name"] != cand:
                continue
            f_rank = idx.rank.get(sym["path"], 0.0)
            kind_bonus = 2.0 if sym["kind"] in ("class", "interface", "type", "enum") else 1.0
            exact_bonus = 1.5 if sym["name"] == term else 0.5
            score = kind_bonus + exact_bonus + f_rank
            if score > best_score:
                best_score = score
                best_id = sid
        if best_id:
            return best_id
    return None


def parse_glossary_data(raw: object) -> tuple[dict[str, dict], list[str]]:
    if not isinstance(raw, dict):
        return {}, ["glossary must be a YAML mapping (either `terms: {...}` or `<identifier>: {...}`)"]
    table = raw.get("terms") if isinstance(raw.get("terms"), dict) else raw
    out: dict[str, dict] = {}
    errors: list[str] = []
    for k, v in table.items():
        if not isinstance(k, str) or not _IDENT_RE.match(k.strip()):
            errors.append(f"glossary key {k!r}: must be a valid code identifier (e.g. `input_guardrails`, `RunState`)")
            continue
        key = k.strip()
        if isinstance(v, str):
            v = {"what": v.strip()}
        if not isinstance(v, dict):
            errors.append(f"glossary.{key}: must map to `shape`, `what`, and `example`")
            continue
        what = str(v.get("what") or v.get("meaning") or v.get("desc") or "").strip()
        shape = str(v.get("shape") or v.get("type") or "").strip()
        example = str(v.get("example") or v.get("eg") or "").strip()
        target = str(v.get("target") or v.get("def") or "").strip()
        if len(what) < 8:
            errors.append(
                f"glossary.{key}.what: too short ({len(what)} chars) — explain what data/callable it actually holds in plain language, never a literal translation"
            )
            continue
        entry: dict = {"term": key, "what": what[:300]}
        if shape:
            entry["shape"] = shape[:140]
        if example:
            entry["example"] = example[:280]
        if target:
            if target.startswith("atlas://"):
                target = target[len("atlas://"):]
            entry["target"] = target
        out[key] = entry
    return out, errors


def load_glossary(repo: Path, idx: Index | None = None) -> dict[str, dict]:
    p = glossary_path(repo)
    if not p.is_file() or p.is_symlink():
        return {}
    try:
        raw = yaml.safe_load(p.read_text("utf-8")) or {}
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return {}
    entries, errs = parse_glossary_data(raw)
    if errs and not entries:
        return {}
    if idx is not None:
        for key, entry in entries.items():
            t = entry.get("target")
            if t:
                canon = idx.canonical(t)
                if idx.exists(canon):
                    entry["target"] = canon
                else:
                    entry.pop("target", None)
            if "target" not in entry:
                resolved = _auto_resolve_target(idx, key, entry.get("shape", ""))
                if resolved:
                    entry["target"] = resolved
    return entries


@store.locked_write
def apply_glossary(repo: Path, source: Path) -> dict:
    if not source.is_file():
        return {"ok": False, "errors": [f"{source}: file does not exist"]}
    try:
        raw = yaml.safe_load(source.read_text("utf-8")) or {}
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as e:
        return {"ok": False, "errors": [f"{source}: invalid UTF-8 YAML ({e})"]}
    idx = load_index(repo)
    entries, errors = parse_glossary_data(raw)
    for key, entry in entries.items():
        t = entry.get("target")
        if t:
            canon = idx.canonical(t)
            if not idx.exists(canon):
                errors.append(f"glossary.{key}.target: {t!r} not found in index (omit `target` to auto-resolve or pass a valid `path#Symbol`)")
            else:
                entry["target"] = canon
        else:
            resolved = _auto_resolve_target(idx, key, entry.get("shape", ""))
            if resolved:
                entry["target"] = resolved
    if errors:
        return {"ok": False, "errors": errors}
    dst = glossary_path(repo)
    dst.parent.mkdir(parents=True, exist_ok=True)
    payload = "# Repository domain glossary. Written via `codeatlas glossary apply`.\n" + yaml.safe_dump(
        {"terms": {k: {fk: fv for fk, fv in v.items() if fk != "term"} for k, v in entries.items()}},
        allow_unicode=True, sort_keys=False, width=110, default_flow_style=False,
    )
    store.write_atomic(dst, payload, newline="\n")
    return {"ok": True, "terms": len(entries), "path": str(dst)}
