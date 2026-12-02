"""Explainer cards: visual answers to a reader's questions, hung on the nodes they explain.

    .codemap/explainers/<id>/card.yaml        manifest (format and rules: explainer_kit/card.schema.json)
    .codemap/explainers/<id>/index.html       the page, written with the component kit; packed at build time
    .codemap/explainers/<id>/media/<name>.json, <name>.webp
                                              baked animation/chart assets the page names with `atlas-media:<name>`

`apply` is the only writer: it validates the card against the current index, records a content hash for every
anchor (so later code edits make the card stale, like notes and relations), logs the run and keeps a snapshot
for `revert`. The page is stored as written, with the kit referenced by placeholder, so diffs stay small;
`build` inlines the kit, the media and the Content-Security-Policy. Only the baked media is copied: the authored
sources (frames, a Motion Canvas project, a Vega-Lite spec) stay where the author keeps them, which is why a
missing source is not treated as stale.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import time
from pathlib import Path

import yaml

from ..explainer_kit.pack import audit_card_browser, lint_card, load_manifest, load_media
from ..graphdata import Index, load_index
from ..index import cache_dir
from . import store
from .store import REGION_PREFIX

DIRNAME = "explainers"
MANIFEST_KEYS = ("kit", "id", "kind", "title", "questions", "summary", "anchors", "tags", "language", "context", "anchor_hashes", "run", "at")
CONTENT_KEYS = ("kit", "kind", "title", "questions", "summary", "anchors", "tags", "language", "context")


def cards_dir(repo: Path) -> Path:
    return store.root(repo) / DIRNAME


def _linked(p: Path) -> bool:
    """A symlink or a Windows junction (`is_symlink()` is false for junctions)."""
    return p.is_symlink() or p.is_junction()


def _inside(p: Path, base: Path) -> bool:
    return p.resolve().is_relative_to(base.resolve())


def _link_error(repo: Path, cid: str | None = None) -> str | None:
    """Why card storage must not be touched, or None: a link/junction in the way, or a target outside the repo.

    Cards arrive through git, so a committed symlink or junction must never let a card command read, write or delete
    outside `.codemap/explainers`.
    """
    d = cards_dir(repo)
    if _linked(d) or not _inside(d, repo):
        return f"{d}: cards must not be reached through a symlink or junction, or outside the repository"
    if cid is None:
        return None
    p = d / cid
    if _linked(p) or not _inside(p, d) or not _inside(p, repo):
        return f"{p}: cards must not be reached through a symlink or junction, or outside the repository"
    if p.is_dir():
        for root, dirs, files in os.walk(p, followlinks=False):
            for name in dirs + files:  # os.walk descends junctions even with followlinks=False
                q = Path(root) / name
                if _linked(q) or not _inside(q, repo):
                    return f"{q}: a card must not contain a symlink or junction, or a path outside the repository"
            dirs[:] = [n for n in dirs if not _linked(Path(root) / n)]
    return None


def _valid_card(m: object, dirname: str) -> bool:
    """Whether a stored manifest has the types card_status/search/_write_card rely on (cards are untrusted input)."""
    if not isinstance(m, dict) or m.get("id") != dirname:
        return False
    if not all(isinstance(m.get(k), str) for k in ("title", "summary")):
        return False
    for key in ("questions", "tags"):
        if key in m and not (isinstance(m[key], list) and all(isinstance(x, str) for x in m[key])):
            return False
    if not (isinstance(m.get("anchors"), list) and all(isinstance(x, str) for x in m["anchors"])):
        return False
    hashes = m.get("anchor_hashes")
    return hashes is None or isinstance(hashes, dict)


def load_cards(repo: Path) -> dict[str, dict]:
    out = {}
    d = cards_dir(repo)
    if not d.is_dir() or _linked(d):
        return out
    for f in sorted(d.glob("*/card.yaml")):
        if _linked(f.parent) or _linked(f):
            continue
        try:
            m = yaml.safe_load(f.read_text("utf-8")) or {}
        except (OSError, UnicodeDecodeError, yaml.YAMLError, RecursionError, MemoryError):
            continue  # deeply nested or alias-bomb YAML is just another damaged card
        if _valid_card(m, f.parent.name):
            out[m["id"]] = m
    return out


def _node_hash(idx: Index, node: str) -> str | None:
    return idx.anchor(node)


def _canonical(idx: Index, anchor: str) -> str:
    return anchor if anchor.startswith(REGION_PREFIX) else idx.canonical(anchor)


def _anchor_exists(idx: Index, sem: store.Semantic, node: str) -> bool:
    if node.startswith(REGION_PREFIX):
        return sem.region(node[len(REGION_PREFIX):]) is not None
    return idx.exists(node)


def card_status(idx: Index, sem: store.Semantic, cards: dict[str, dict]) -> dict[str, dict]:
    """card id → {"state": "stale"|"orphan", "nodes": [anchors that changed or vanished]}; clean cards are absent."""
    out = {}
    for cid, card in cards.items():
        gone, changed = [], []
        hashes = card.get("anchor_hashes") or {}
        for a in card.get("anchors", []):
            node = _canonical(idx, a)
            if not _anchor_exists(idx, sem, node):
                gone.append(a)
            elif not node.startswith(REGION_PREFIX) and hashes.get(a) and hashes[a] != _node_hash(idx, node):
                changed.append(a)
        if gone or changed:
            out[cid] = {"state": "orphan" if gone else "stale", "nodes": gone + changed}
    return out


_CONST_ASSIGN = re.compile(r"\b([A-Z][A-Z0-9_]{3,})\s*=\s*([0-9][0-9_.]*)")


def _check_numeric_grounding(repo: Path, src: Path, anchors: list[str]) -> list[str]:
    """Warn if uppercase constant=number thresholds in a scene do not appear in any anchored source file."""
    file_paths: set[Path] = set()
    for a in anchors:
        if not isinstance(a, str) or a.startswith(REGION_PREFIX):
            continue
        rel = a.split("#", 1)[0]
        p = repo / rel
        if p.is_file():
            file_paths.add(p)
    if not file_paths:
        return []
    corpus_parts: list[str] = []
    for p in sorted(file_paths):
        try:
            corpus_parts.append(p.read_text("utf-8", errors="ignore"))
        except OSError:
            pass
    corpus = "\n".join(corpus_parts)
    if not corpus:
        return []
    media, _ = load_media(src)
    warnings: list[str] = []
    seen: set[tuple[str, str]] = set()
    for name, m in media.items():
        if m.get("kind") != "scene":
            continue
        blob = json.dumps(m.get("scene") or {}, ensure_ascii=False)
        for const_name, num_val in _CONST_ASSIGN.findall(blob):
            key = (const_name, num_val)
            if key in seen:
                continue
            seen.add(key)
            num_plain = num_val.replace("_", "")
            if const_name not in corpus and num_val not in corpus and num_plain not in corpus:
                warnings.append(
                    f"media/{name}.json: constant `{const_name} = {num_val}` not found in anchored files — "
                    "verify against source or anchor the file that defines it"
                )
    return warnings


def validate_card(repo: Path, src: Path, idx: Index | None = None, browser: bool = True) -> dict:
    """Dry run: lint the files, check anchors, verify numeric grounding, and run Chrome geometry audit."""
    idx = idx or load_index(repo)
    if not idx.mapped:
        return {"ok": False, "errors": ["the structure index is empty — run `codeatlas scan` first"], "warnings": []}
    if not (src / "card.yaml").exists():
        return {"ok": False, "errors": [f"{src}: no card.yaml"], "warnings": []}
    warnings: list[str] = []
    try:
        manifest = load_manifest(src)
    except yaml.YAMLError as e:
        return {"ok": False, "errors": [f"card.yaml: not valid YAML ({e})"], "warnings": []}
    except (OSError, UnicodeDecodeError) as e:
        return {"ok": False, "errors": [f"card.yaml: unreadable ({e})"], "warnings": []}
    if not isinstance(manifest, dict):
        return {"ok": False, "errors": ["card.yaml: must be a mapping of kit, id, title, questions, summary and anchors"],
                "warnings": []}
    try:
        errors = lint_card(src)
    except (OSError, UnicodeDecodeError) as e:  # lint_card reads index.html and media as UTF-8 too
        return {"ok": False, "errors": [f"index.html: unreadable ({e})"], "warnings": []}
    sem = store.load(repo)
    anchors = manifest.get("anchors") if isinstance(manifest.get("anchors"), list) else []
    for a in anchors:
        if isinstance(a, str) and not _anchor_exists(idx, sem, _canonical(idx, a)):
            errors.append(f"card.yaml: anchor {a!r} does not exist in the index (run `codeatlas scan` if the code changed; "
                          "regions are written `region:<id>`)")
    media_for_code, _ = load_media(src)
    for mname, mobj in media_for_code.items():
        if mobj.get("kind") != "scene" or not isinstance(mobj.get("scene"), dict):
            continue
        for sidx, st in enumerate(mobj["scene"].get("steps") or [], 1):
            csp = st.get("code") if isinstance(st, dict) else None
            if not isinstance(csp, dict):
                continue
            ct = csp.get("target")
            if not isinstance(ct, str) or not ct.strip():
                continue
            cnode = _canonical(idx, ct)
            if not _anchor_exists(idx, sem, cnode):
                errors.append(
                    f"media/{mname}.json: step {sidx} code.target {ct!r} does not exist in the index "
                    "(use a mapped file path or `path#Symbol`)"
                )
            elif not cnode.startswith(REGION_PREFIX):
                rel_file = cnode.split("#", 1)[0]
                fmeta = idx.mapped.get(rel_file)
                max_lines = max(1, int(fmeta.get("lines") or 1)) if fmeta else None
                for pair in (csp.get("ranges") or []):
                    if (max_lines is not None and isinstance(pair, list) and len(pair) == 2
                            and (pair[0] > max_lines or pair[1] > max_lines)):
                        errors.append(
                            f"media/{mname}.json: step {sidx} code.ranges {pair} exceeds `{rel_file}` ({max_lines} lines)"
                        )
            for uidx, u in enumerate(csp.get("units") or [], 1):
                if not isinstance(u, dict) or not isinstance(u.get("target"), str):
                    continue
                unode = _canonical(idx, u["target"])
                if not _anchor_exists(idx, sem, unode):
                    errors.append(
                        f"media/{mname}.json: step {sidx} code.units[{uidx - 1}].target {u['target']!r} does not exist in the index"
                    )
    if not errors:
        warnings.extend(_check_numeric_grounding(repo, src, anchors))
        if browser:
            berrs, bwarns = audit_card_browser(src)
            errors.extend(berrs)
            warnings.extend(bwarns)
    cid = manifest.get("id")
    if isinstance(cid, str) and cid in load_cards(repo):
        warnings.append(f"a card `{cid}` already exists and will be replaced")
    return {"ok": not errors, "errors": errors, "warnings": warnings, "id": cid}


def _keep(m: dict, keys: tuple[str, ...]) -> dict:
    """The subset written to disk: empty values are dropped, so both sides of a comparison must be normalized."""
    return {k: m[k] for k in keys if m.get(k) not in (None, [], {})}


def _write_card(dst: Path, manifest: dict, html: str) -> None:
    dst.mkdir(parents=True, exist_ok=True)
    body = _keep(manifest, MANIFEST_KEYS)
    text = "# An explainer card. Written via `codeatlas card apply`.\n" + yaml.safe_dump(
        body, allow_unicode=True, sort_keys=False, width=110, default_flow_style=False)
    store.write_atomic(dst / "card.yaml", text, newline="\n")
    store.write_atomic(dst / "index.html", html, newline="\n")


def baked_media(card: Path) -> dict[str, bytes]:
    """The assets a card carries: baked manifests, sprite sheets, and the small authored scene files.

    A Vega-Lite spec (`*.vl.json`) and the frames a sheet was made from are inputs to `bake`, not part of the card:
    copying them would mean committing a Motion Canvas project (with `node_modules`) to the mapped repository. A scene
    is different — `media/scenes/<name>.yaml` *is* the explanation, a few kilobytes of text — so it travels with the
    card and can be edited and re-baked in place. Only the sources a baked scene names are copied, and never through
    a symlink: these files end up in a card that is committed and pushed.
    """
    from ..explainer_kit.pack import media_path, load_media, sheet_path
    manifests, errors = load_media(card)
    if errors:
        raise ValueError("; ".join(errors))
    files = {}
    for name, manifest in manifests.items():
        p = media_path(card, name + ".json")
        files[p.name] = p.read_bytes()
        if manifest["kind"] == "anim":
            p = sheet_path(card, manifest)
            files[p.name] = p.read_bytes()
    media_root = (card / "media").resolve()
    if media_root.is_relative_to(card.resolve()):
        for manifest in manifests.values():
            if manifest["kind"] != "scene":
                continue
            for rel in (manifest.get("sources") or {}):
                parts = Path(rel).parts
                if len(parts) != 3 or parts[:2] != ("media", "scenes"):
                    continue
                p = card / rel
                if p.is_symlink() or not p.is_file() or not p.resolve().is_relative_to(media_root):
                    continue
                files[f"scenes/{p.name}"] = p.read_bytes()
    return files


def _write_media(dst: Path, files: dict[str, bytes]) -> None:
    d = dst / "media"
    if not files:
        if d.is_dir():
            shutil.rmtree(d)
        return
    d.mkdir(parents=True, exist_ok=True)
    keep = set(files)
    for p in sorted(d.rglob("*")):             # a re-applied card must not keep a sheet or scene it no longer uses;
        if p.is_file() and p.relative_to(d).as_posix() not in keep:  # delete first so a case-only rename on a
            p.unlink()                                                # case-insensitive filesystem does not unlink
    for name, data in files.items():                                  # the file that was just written
        (d / name).parent.mkdir(parents=True, exist_ok=True)
        store.write_atomic(d / name, data)
    for p in sorted(d.rglob("*"), reverse=True):
        if p.is_dir() and not any(p.iterdir()):
            p.rmdir()


def _record(repo: Path, run: str, at: str, before: dict, change: dict, intent: str) -> None:
    runs = cache_dir(repo) / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    store.write_atomic(runs / f"{run}.json",
                       json.dumps({"before": before, "after": store.snapshot(repo)}, ensure_ascii=False))
    store.append_log(repo, {"run": run, "at": at, "intent": intent, "changes": change})


@store.locked_write
def apply_card(repo: Path, src: Path, run: str | None = None, idx: Index | None = None, browser: bool = True) -> dict:
    if err := _link_error(repo):
        return {"ok": False, "errors": [err], "warnings": []}
    idx = idx or load_index(repo)
    report = validate_card(repo, src, idx, browser=browser)
    if not report["ok"]:
        return report
    manifest = load_manifest(src)
    html = (src / "index.html").read_text("utf-8").replace("\r\n", "\n")
    cid = manifest["id"]
    if isinstance(cid, str) and (err := _link_error(repo, cid)):
        return {**report, "ok": False, "errors": [err]}
    old = load_cards(repo).get(cid)
    anchors = [_canonical(idx, a) for a in manifest["anchors"]]
    manifest["anchors"] = anchors
    hashes = {a: _node_hash(idx, a) for a in anchors if not a.startswith(REGION_PREFIX)}
    media = baked_media(src)
    if old:
        try:
            old_html = (cards_dir(repo) / cid / "index.html").read_text("utf-8")
            old_media = baked_media(cards_dir(repo) / cid)
        except (ValueError, OSError):
            old_html, old_media = None, None  # A valid re-apply can repair a damaged stored card.
        same = (_keep(old, CONTENT_KEYS) == _keep(manifest, CONTENT_KEYS) and old_html == html
                and old_media == media)
        if same:  # identical content keeps its original anchors and run, like notes
            return {**report, "unchanged": True, "run": old.get("run")}
    run = run or time.strftime("run-%Y%m%d-%H%M%S")
    at = time.strftime("%Y-%m-%dT%H:%M:%S")
    manifest.update({"anchor_hashes": hashes, "run": run, "at": at})
    before = store.snapshot(repo)
    _write_card(cards_dir(repo) / cid, manifest, html)
    _write_media(cards_dir(repo) / cid, media)
    _record(repo, run, at, before, {"cards": 1}, "card")
    return {**report, "run": run}


@store.locked_write
def confirm_card(repo: Path, cid: str, run: str | None = None) -> dict:
    """Refresh a card's anchor hashes after reviewing it against the current code; its text is untouched."""
    if err := _link_error(repo, cid):
        return {"ok": False, "errors": [err]}
    idx = load_index(repo)
    sem = store.load(repo)
    card = load_cards(repo).get(cid)
    if not card:
        return {"ok": False, "errors": [f"no card {cid!r}"]}
    if not idx.mapped and any(not a.startswith(REGION_PREFIX) for a in card.get("anchors", [])):
        return {"ok": False, "errors": ["the structure index is empty — run `codeatlas scan` first"]}
    gone = [a for a in card.get("anchors", []) if not _anchor_exists(idx, sem, _canonical(idx, a))]
    if gone:
        return {"ok": False, "errors": [f"anchor {a!r} no longer exists; repair the card with `card apply` first" for a in gone]}
    hashes = {a: _node_hash(idx, _canonical(idx, a)) for a in card["anchors"] if not a.startswith(REGION_PREFIX)}
    if hashes == (card.get("anchor_hashes") or {}):
        return {"ok": True, "unchanged": True}
    run = run or time.strftime("run-%Y%m%d-%H%M%S")
    at = time.strftime("%Y-%m-%dT%H:%M:%S")
    before = store.snapshot(repo)
    try:
        html = (cards_dir(repo) / cid / "index.html").read_text("utf-8")
    except (OSError, UnicodeDecodeError) as e:
        return {"ok": False, "errors": [f"card {cid}: index.html is unreadable ({e}); repair it with `card apply`"]}
    _write_card(cards_dir(repo) / cid, {**card, "anchor_hashes": hashes, "run": run, "at": at}, html)
    _record(repo, run, at, before, {"cards": 1}, "card-confirm")
    return {"ok": True, "run": run}


@store.locked_write
def delete_card(repo: Path, cid: str, run: str | None = None) -> dict:
    if err := _link_error(repo, cid):
        return {"ok": False, "errors": [err]}
    if cid not in load_cards(repo):
        return {"ok": False, "errors": [f"no card {cid!r}"]}
    run = run or time.strftime("run-%Y%m%d-%H%M%S")
    at = time.strftime("%Y-%m-%dT%H:%M:%S")
    before = store.snapshot(repo)
    shutil.rmtree(cards_dir(repo) / cid)
    _record(repo, run, at, before, {"cards": -1}, "card-delete")
    return {"ok": True, "run": run}


def _terms(text: str) -> list[str]:
    return [t for t in re.split(r"[\s,;，。；、？?!！:：/\\]+", text.casefold()) if t]


def search_cards(repo: Path, query: str = "", anchor: str | None = None, limit: int = 10) -> dict:
    """Find cards by words in the title, questions, summary and tags, or by an anchor they cover.
    An empty query lists every card, newest first."""
    idx = load_index(repo)
    sem = store.load(repo)
    cards = load_cards(repo)
    status = card_status(idx, sem, cards)
    terms = _terms(query)
    want = _canonical(idx, anchor) if anchor else None
    rows = []
    for cid, c in cards.items():
        anchors = [_canonical(idx, a) for a in c.get("anchors", [])]
        if want and not any(a == want or a.startswith(want + "#") or want.startswith(a + "#") for a in anchors):
            continue
        fields = {"title": c.get("title", ""), "questions": " ".join(c.get("questions", [])),
                  "summary": c.get("summary", ""), "tags": " ".join(c.get("tags", []))}
        score = 0
        for t in terms:
            score += sum(w for k, w in (("title", 5), ("questions", 4), ("tags", 3), ("summary", 2)) if t in fields[k].casefold())
        if terms and not score:
            continue
        rows.append((score, c.get("at") or "", {"id": cid, "title": c.get("title"), "summary": c.get("summary"),
                                                "questions": c.get("questions"), "anchors": anchors,
                                                **({"kind": c["kind"]} if c.get("kind") else {}),
                                                **({"context": c["context"]} if c.get("context") else {}),
                                                **({"state": status[cid]["state"]} if cid in status else {})}))
    rows.sort(key=lambda r: (r[0], r[1]), reverse=True)
    return {"ok": True, "total": len(rows), "cards": [r[2] for r in rows[:limit]]}
