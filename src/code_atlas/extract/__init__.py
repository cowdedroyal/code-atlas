"""Per-file extraction: source text in, JSON-serialisable facts out.

Facts are cached by content hash, so this layer must be a pure function of (path, text).

    {"symbols": [{"q": qualified name, "n": name, "k": kind, "s": start line, "e": end line,
                  "sig": signature, "p": parent qual | None, "h": body hash, "doc": first doc line,
                  "x": exported}],
     "imports": [{"m": module spec, "names": [[imported, local]], "star": bool, "alias": local | None,
                  "line": n, "re": re-export}],
     "refs":    [{"f": enclosing qual ("" = module level), "n": callee/name text, "k": kind, "line": n}],
     "links":   [{"m": relative path, "line": n}],      # docs → files
     "entry":   bool,                                    # runnable entry point (main guard, bin script…)
     "doc":     first line of the module docstring / file header comment, or None,
     "syspath": [dir relative to this file's directory]}   # Python sys.path.insert/append we could evaluate

Lines are 1-based. Ref kinds: call | new | inherit | implements | decorator | jsx | type | ref.
"""

from __future__ import annotations

import hashlib
import re

EXTRACTOR_VERSION = 10

_WS = re.compile(r"\s+")
_SINGLE_IMPL_LANGS = {"python", "javascript", "typescript", "tsx", "vue", "svelte"}
_UNIT_KINDS = {"class", "interface", "enum", "namespace", "type", "function", "method", "section", "table", "stage", "target"}
_LINE_SCOPED_LANGS = {"python", "markdown", "yaml", "toml", "dockerfile", "makefile"}


def collect_syntax_errors(tree, line_offset: int = 0, limit: int = 8) -> list[dict]:
    """O(1) fast-path check on `tree.root_node.has_error`; when True, prune valid subtrees and return
    exact 1-based `(line, col, kind, token)` diagnostics for innermost ERROR / MISSING AST nodes.
    """
    if tree is None or not getattr(tree.root_node, "has_error", False):
        return []
    out: list[dict] = []
    seen_pos: set[tuple[int, int]] = set()
    stack = [tree.root_node]
    while stack and len(out) < limit:
        nd = stack.pop()
        if not getattr(nd, "has_error", False) and not getattr(nd, "is_missing", False) and nd.type != "ERROR":
            continue
        is_err = nd.type == "ERROR" or getattr(nd, "is_missing", False)
        err_children = [
            c for c in nd.children
            if getattr(c, "has_error", False) or getattr(c, "is_missing", False) or c.type == "ERROR"
        ]
        if is_err and not err_children:
            pos = (nd.start_point[0] + 1 + line_offset, nd.start_point[1] + 1)
            if pos not in seen_pos:
                seen_pos.add(pos)
                out.append({
                    "line": pos[0],
                    "col": pos[1],
                    "kind": "missing" if getattr(nd, "is_missing", False) else "error",
                    "token": nd.type,
                })
            continue
        for c in reversed(err_children):
            stack.append(c)
    out.sort(key=lambda d: (d["line"], d["col"]))
    return out[:limit]


def ast_header_and_doc(
    node,
    body,
    lines: list[str] | None,
    lang: str | None,
    s_ln: int,
    e_ln: int,
) -> tuple[int, list[int] | None]:
    """Compute exact 1-based `(header_end, doc_span)` purely from Tree-sitter AST nodes (zero text guessing).

    - `header_end` (`s_ln <= header_end <= e_ln`): inclusive end line of the declaration header/signature
      (including leading decorators/attributes). Folding a child unit folds `[header_end + 1, e_ln]`.
    - `doc_span`: `[fold_from, fold_to]` for a multi-line inner docstring/doc-block (`fold_from > header_end`), or `None`.
    """
    if node is None or body is None or s_ln >= e_ln:
        return e_ln, None

    header_end = e_ln
    doc_span: list[int] | None = None

    if lang == "python":
        colon_ln = None
        for ch in reversed(node.children):
            if ch.type == ":" and ch.end_byte <= body.start_byte:
                colon_ln = ch.end_point[0] + 1
                break
        if colon_ln is not None:
            header_end = colon_ln if colon_ln < e_ln else e_ln
        else:
            b_ln = body.start_point[0] + 1
            header_end = max(s_ln, b_ln - 1) if b_ln > s_ln else e_ln

        first_stmt = next((c for c in body.named_children if c.type != "comment"), None)
        str_nd = (
            first_stmt if (first_stmt is not None and first_stmt.type == "string")
            else first_stmt.named_children[0]
            if (first_stmt is not None and first_stmt.type == "expression_statement"
                and len(first_stmt.named_children) == 1 and first_stmt.named_children[0].type == "string")
            else None
        )
        if str_nd is not None:
            ds, de = node_span(str_nd, lines)
            if de - ds >= 5 and ds > header_end:
                # Check if the opening quote token has text on line `ds`
                first_txt = ""
                if lines and ds - 1 < len(lines):
                    raw_open = lines[ds - 1].strip().lstrip("rRbBuUfF")
                    delim = '"""' if raw_open.startswith('"""') else ("'''" if raw_open.startswith("'''") else raw_open[:1])
                    first_txt = raw_open[len(delim):].strip()
                summary_ln = ds if first_txt else min(de - 1, ds + 1)
                if de >= summary_ln + 3 and summary_ln + 1 > header_end and de <= e_ln:
                    doc_span = [summary_ln + 1, de]
    else:
        b_ln = body.start_point[0] + 1
        block_types = {
            "statement_block", "class_body", "declaration_list", "compound_statement",
            "block", "interface_body", "enum_body", "object", "field_declaration_list",
            "body_statement", "do_block",
        }
        if body.type not in block_types:
            sep_ln = None
            for ch in reversed(node.children):
                if ch.type in ("=>", "=") and ch.end_byte <= body.start_byte:
                    sep_ln = ch.end_point[0] + 1
                    break
            header_end = sep_ln if (sep_ln is not None and s_ln <= sep_ln < e_ln) else max(s_ln, min(e_ln, b_ln - 1))
        else:
            # Allman style (`{\n` alone on `b_ln` after signature on `b_ln - 1`): keep signature on `b_ln - 1`, fold `{ ... }`
            def_start = node.start_point[0] + 1
            if lines and b_ln > max(s_ln, def_start) and b_ln - 1 < len(lines) and lines[b_ln - 1].strip() == "{":
                header_end = b_ln - 1
            else:
                header_end = min(e_ln, max(s_ln, b_ln))

        first_ch = body.named_children[0] if body.named_children else None
        if first_ch is not None and first_ch.type in ("comment", "block_comment"):
            ds, de = node_span(first_ch, lines)
            if de - ds >= 5 and ds + 1 > header_end and de <= e_ln:
                doc_span = [ds + 1, de]

    header_end = max(s_ln, min(e_ln, header_end))
    return header_end, doc_span


def check_span_invariants(
    facts: dict,
    total_lines: int | None = None,
    lang: str | None = None,
) -> list[str]:
    """Mathematical Span Invariant verifier across all extracted minimal symbol units:
    1. Bounds & AST coordinate monotonicity: `1 <= s <= he <= e (<= total_lines)`, `he < ds[0] <= ds[1] <= e`.
    2. Containment Law: every lexically nested child `[c.s, c.e]` lies strictly inside `[p.s, p.e]`;
       every out-of-line member (`ool`) is disjoint from its struct/type declaration.
    3. Sibling Mutual Exclusion & Laminar Law: sibling callable/container/section units under the same
       lexical parent never overlap interior lines, and in syntax-error-free files no two symbols partially cross.
    """
    syms: list[dict] = facts.get("symbols") or []
    if not syms:
        return []

    violations: list[str] = []
    by_q = {s["q"]: s for s in syms}

    for s in syms:
        q, st, ed = s["q"], s["s"], s["e"]
        if st < 1 or ed < st:
            violations.append(f"{q}: invalid span [{st}, {ed}]")
            continue
        if total_lines is not None and total_lines > 0 and ed > total_lines:
            violations.append(f"{q}: end line {ed} exceeds file total_lines {total_lines}")
        he = s.get("he")
        if he is not None and not (st <= he <= ed):
            violations.append(f"{q}: header_end {he} outside [{st}, {ed}]")
        ds = s.get("ds")
        if ds is not None:
            if len(ds) != 2 or not (st <= ds[0] <= ds[1] <= ed):
                violations.append(f"{q}: doc_span {ds} outside [{st}, {ed}]")
            elif he is not None and he < ed and ds[0] <= he:
                violations.append(f"{q}: doc_span {ds} overlaps header_end {he}")

        p_q = s.get("p")
        if p_q and p_q in by_q:
            p = by_q[p_q]
            if s.get("ool"):
                if not (ed < p["s"] or st > p["e"]):
                    violations.append(f"{q} [{st}, {ed}]: out-of-line member overlaps target type {p_q} [{p['s']}, {p['e']}]")
            else:
                if st < p["s"] or ed > p["e"]:
                    violations.append(f"{q} [{st}, {ed}]: escapes lexical parent {p_q} [{p['s']}, {p['e']}]")

    # Sibling Mutual Exclusion among structural/callable units in the same lexical scope
    by_lex_parent: dict[str | None, list[dict]] = {}
    for s in syms:
        if s["k"] in _UNIT_KINDS:
            lex_p = None if s.get("ool") else s.get("p")
            by_lex_parent.setdefault(lex_p, []).append(s)

    line_scoped = (lang or "") in _LINE_SCOPED_LANGS
    for lex_p, grp in by_lex_parent.items():
        ordered = sorted(grp, key=lambda x: (x["s"], x["e"], x["q"]))
        for a, b in zip(ordered, ordered[1:]):
            if (a["s"], a["e"]) == (b["s"], b["e"]):
                continue
            if line_scoped:
                if b["s"] <= a["e"]:
                    violations.append(
                        f"sibling overlap under {lex_p or '<root>'}: {a['q']} [{a['s']}, {a['e']}] vs {b['q']} [{b['s']}, {b['e']}]"
                    )
            else:
                # Brace languages allow at most `} fn next() {` sharing the single boundary line `b.s == a.e`
                if b["s"] < a["e"]:
                    violations.append(
                        f"sibling overlap under {lex_p or '<root>'}: {a['q']} [{a['s']}, {a['e']}] vs {b['q']} [{b['s']}, {b['e']}]"
                    )

    # Laminar Tree Law across all symbols when file has no syntax errors: no partial crossing `a.s < b.s < a.e < b.e`
    if not facts.get("syntax_errors"):
        all_ordered = sorted(syms, key=lambda x: (x["s"], -x["e"], x["q"]))
        for i, a in enumerate(all_ordered):
            for b in all_ordered[i + 1:]:
                if b["s"] >= a["e"]:
                    break
                if a["s"] < b["s"] < a["e"] < b["e"]:
                    violations.append(
                        f"partial crossing intervals: {a['q']} [{a['s']}, {a['e']}] crosses {b['q']} [{b['s']}, {b['e']}]"
                    )

    return violations


def _param_arity_key(sig: str | None) -> str:
    """Normalized parameter-list skeleton so static-overload languages (Java/C#/C++/Rust)
    only merge forward declarations with matching arity, never distinct multi-arg overloads.
    """
    if not sig or "(" not in sig:
        return ""
    inner = sig.split("(", 1)[1].rsplit(")", 1)[0].strip()
    if not inner or inner == "void":
        return "0"
    depth = 0
    commas = 0
    for ch in inner:
        if ch in "<([":
            depth += 1
        elif ch in ">)]":
            depth = max(0, depth - 1)
        elif ch == "," and depth == 0:
            commas += 1
    return str(commas + 1)


def node_span(node, lines: list[str] | None = None, start_node=None) -> tuple[int, int]:
    """Exact 1-based inclusive (start_line, end_line) for a Tree-sitter node.

    Handles grammars that include a trailing newline in the node (`end_point.column == 0`)
    and trims trailing blank lines so minimal symbol units end cleanly on their closing token/return.
    """
    s_node = start_node if start_node is not None else node
    s = s_node.start_point[0] + 1
    er, ec = node.end_point
    e = er if (ec == 0 and er > s_node.start_point[0]) else (er + 1)
    if lines is not None:
        e = min(e, max(1, len(lines)))
        while e > s and not lines[e - 1].strip():
            e -= 1
    return s, max(s, e)


def finalize_symbols(facts: dict, lang: str | None = None) -> dict:
    """Resolve overload/forward-declaration stubs and @property / get-set accessors so canonical symbol IDs
    always bind to the real implementation body (with `return`), without deleting distinct static overloads.
    """
    raw_syms: list[dict] = facts.get("symbols") or []
    if not raw_syms:
        return facts

    q_remap: dict[str, str] = {}
    single_impl = (lang or "") in _SINGLE_IMPL_LANGS

    # 1. Merge Python @prop.setter / JS `set x(v)` into the preceding @property / `get x()` when no other symbol sits between them.
    by_q: dict[str, dict] = {}
    after_setters: list[dict] = []
    for s in raw_syms:
        setter_target = s.pop("_setter_for", None)
        if setter_target and setter_target in by_q:
            prop_sym = by_q[setter_target]
            intervening = any(
                other is not prop_sym and other is not s and other.get("p") == prop_sym.get("p")
                and prop_sym["e"] < other["s"] < s["s"]
                for other in raw_syms
            )
            if s["s"] >= prop_sym["s"] and not intervening:
                prop_sym["e"] = max(prop_sym["e"], s["e"])
                q_remap[s["q"]] = prop_sym["q"]
                continue
        by_q[s["q"]] = s
        after_setters.append(s)

    # 2. Group symbols to drop signature/TYPE_CHECKING stubs when a real implementation exists.
    #    - Dynamic single-dispatch languages (Python/JS/TS/SFC): group by `(parent, name)` across all stubs (including `if TYPE_CHECKING:` fields vs `else: def`).
    #    - Static multi-overload languages (Java/C#/C++/C/Rust/Go): group by `(parent, name, arity)` so distinct arity overloads are BOTH preserved!
    groups: dict[tuple, list[dict]] = {}
    for s in after_setters:
        if single_impl:
            if s["k"] in ("function", "method") or s.get("_stub"):
                groups.setdefault((s["p"], s["n"]), []).append(s)
            else:
                # Also allow a non-stub to pair with an earlier `if TYPE_CHECKING:` stub of the same `(p, n)`
                groups.setdefault((s["p"], s["n"]), []).append(s)
        elif s["k"] in ("function", "method"):
            groups.setdefault((s["p"], s["n"], _param_arity_key(s.get("sig"))), []).append(s)

    drop_qs: set[str] = set()
    desired_base: dict[str, str] = {}
    for gkey, grp in groups.items():
        if len(grp) < 2:
            continue
        parent, name = gkey[0], gkey[1]
        base_q = f"{parent}.{name}" if parent else name
        impls = [s for s in grp if not s.get("_stub")]
        stubs = [s for s in grp if s.get("_stub")]
        if impls and stubs:
            winner = impls[0]
            if single_impl or grp[0] in stubs:
                desired_base[winner["q"]] = base_q
            for st in stubs:
                drop_qs.add(st["q"])
                q_remap[st["q"]] = desired_base.get(winner["q"], winner["q"])
        elif single_impl and not impls and len(stubs) > 1:
            # Pure Protocol / TS interface with multiple @overload signatures: merge contiguous spans onto the first.
            winner = stubs[0]
            desired_base[winner["q"]] = base_q
            for st in stubs[1:]:
                intervening = any(
                    other is not winner and other is not st and other not in stubs
                    and winner["e"] < other["s"] < st["s"]
                    for other in after_setters
                )
                if not intervening and st["s"] - winner["e"] <= 8:
                    winner["e"] = max(winner["e"], st["e"])
                drop_qs.add(st["q"])
                q_remap[st["q"]] = base_q

    kept = [s for s in after_setters if s["q"] not in drop_qs]

    # 3. Re-assign clean qualified names without `~2/~3` where stubs were removed.
    used_qs: set[str] = set()
    for s in kept:
        s.pop("_stub", None)
        old_q = s["q"]
        # Update parent if parent itself was remapped earlier
        if s["p"] in q_remap:
            s["p"] = q_remap[s["p"]]
        target_base = desired_base.get(old_q)
        if target_base is None and "~" in old_q:
            # Check if its natural base name is now free (e.g. second non-stub after stubs were dropped)
            cand = f"{s['p']}.{s['n']}" if s["p"] else s["n"]
            if cand not in used_qs:
                target_base = cand
        elif target_base is not None and s["p"] and not target_base.startswith(s["p"] + "."):
            target_base = f"{s['p']}.{s['n']}"

        if target_base:
            q = target_base
            n = 2
            while q in used_qs:
                q = f"{target_base}~{n}"
                n += 1
            if q != old_q:
                q_remap[old_q] = q
                s["q"] = q
        used_qs.add(s["q"])

    # Transitively flatten q_remap and apply to child `p` / `q` prefixes and `refs`.
    if q_remap:
        def resolve_q(q: str) -> str:
            seen = set()
            while q in q_remap and q not in seen:
                seen.add(q)
                q = q_remap[q]
            return q

        for s in kept:
            if s["p"]:
                new_p = resolve_q(s["p"])
                if new_p != s["p"]:
                    old_sq = s["q"]
                    if old_sq.startswith(s["p"] + "."):
                        s["q"] = new_p + old_sq[len(s["p"]):]
                        q_remap[old_sq] = s["q"]
                    s["p"] = new_p
        for r in facts.get("refs") or []:
            if r.get("f") in q_remap:
                r["f"] = resolve_q(r["f"])
    else:
        for s in kept:
            s.pop("_stub", None)

    for s in kept:
        s.pop("_stub", None)
        if "he" not in s or s["he"] is None:
            s["he"] = s["e"]
        else:
            s["he"] = max(s["s"], min(s["e"], s["he"]))

    facts["symbols"] = kept
    if not facts.get("syntax_errors"):
        viol = check_span_invariants(facts, lang=lang)
        if viol:
            facts["span_violations"] = viol
    return facts


def body_hash(text: str, comment: str | None = None) -> str:
    if comment:
        text = re.sub(comment, "", text)
    return hashlib.sha1(_WS.sub(" ", text).strip().encode("utf-8", "surrogatepass")).hexdigest()[:16]


def one_line(text: str | None, limit: int = 160) -> str | None:
    if not text:
        return None
    text = _WS.sub(" ", text).strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def empty_facts() -> dict:
    return {"symbols": [], "imports": [], "refs": [], "links": [], "entry": False, "doc": None}


def extract(path: str, lang: str | None, tier: str, text: str) -> dict:
    if tier == "1":
        if lang == "python":
            from .python import extract_python
            return extract_python(text)
        if lang in ("vue", "svelte"):
            from .ecmascript import extract_sfc
            return extract_sfc(text)
        if lang in ("go", "java", "rust", "csharp", "c", "cpp"):
            from .spec import extract_spec
            return extract_spec(text, lang)
        from .ecmascript import extract_ecmascript
        return extract_ecmascript(text, lang)
    if tier == "2":
        from .generic import extract_generic
        return extract_generic(text, lang)
    if tier == "outline":
        from .outline import extract_outline
        return extract_outline(path, lang, text)
    return empty_facts()
