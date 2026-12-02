"""Tier-2 extractor for any grammar in tree-sitter-language-pack.

Definitions come from the pack's `process()` structure; calls come from the grammar's tags.scm
(`@reference.call` / `@reference.class`). Imports are recovered from the statement text.
"""

from __future__ import annotations

import re
from functools import lru_cache

from . import ast_header_and_doc, body_hash, collect_syntax_errors, empty_facts, finalize_symbols, node_span, one_line
from .ts import language_for, parser_for, text_of

_KIND = {"class": "class", "struct": "class", "trait": "interface", "interface": "interface", "enum": "enum",
         "impl": "class", "module": "namespace", "namespace": "namespace", "function": "function",
         "method": "method"}
_SYM_KIND = {"class": "class", "interface": "interface", "enum": "enum", "type": "type", "constant": "constant",
             "function": "function", "module": "namespace"}
_COMMENT = r"//[^\n]*|/\*.*?\*/|#[^\n]*"
_QUOTED = re.compile(r"""["'<]([^"'<>]+)["'>]""")
_PATHISH = re.compile(r"(?:import|use|from|include|require|using|load|open|extern\s+crate)\s+(?:static\s+)?([\w.:/\\*{}, ]+)")
_DOTTED = re.compile(r"^[A-Za-z_][\w.:]*$")


@lru_cache(maxsize=None)
def _tags_query(lang: str):
    import tree_sitter_language_pack as tslp
    from tree_sitter import Query
    q = tslp.get_tags_query(lang)
    if not q:
        return None
    try:
        return Query(language_for(lang), q)
    except Exception:
        return None


_CONTAINER_NODES = {
    "program", "source_file", "module", "compilation_unit", "translation_unit", "script",
    "body_statement", "statement_block", "block", "class_body", "declaration_list", "do_block",
    "statements", "compound_statement",
}


def extract_generic(text: str, lang: str) -> dict:
    import tree_sitter_language_pack as tslp
    from tree_sitter_language_pack.options import ProcessConfig

    facts = empty_facts()
    try:
        r = tslp.process(text, ProcessConfig(language=lang, structure=True, imports=True, symbols=True,
                                             parse_timeout_ms=5000))
    except Exception:
        return facts
    lines = text.splitlines()
    src = text.encode("utf-8", "surrogatepass")
    tree = None
    nodes_by_start: dict[int, list] = {}
    try:
        tree = parser_for(lang).parse(src)
        errs = collect_syntax_errors(tree)
        if errs:
            facts["syntax_errors"] = errs
        root = tree.root_node
        root_id = root.id
        stack = list(root.named_children)
        while stack:
            nd = stack.pop()
            if nd.id != root_id and nd.is_named and nd.type not in _CONTAINER_NODES:
                nodes_by_start.setdefault(nd.start_point[0], []).append(nd)
            stack.extend(nd.named_children)
    except Exception:
        tree = None

    quals: set[str] = set()

    def calibrate_span(sp_start_0: int, sp_end_0: int, max_end_0: int | None):
        s_ln = sp_start_0 + 1
        e_ln = sp_end_0 + 1
        cands = nodes_by_start.get(sp_start_0, [])
        best = None
        best_nd = None
        for nd in cands:
            ns, ne = node_span(nd, lines)
            if max_end_0 is not None and ne > max_end_0 + 1:
                continue
            if ne >= e_ln and (best is None or ne > best[1]):
                best = (ns, ne)
                best_nd = nd
        if best is not None:
            return best[0], best[1], best_nd
        if max_end_0 is not None:
            e_ln = min(e_ln, max_end_0 + 1)
        e_ln = min(max(1, len(lines)), e_ln)
        while e_ln > s_ln and not lines[e_ln - 1].strip():
            e_ln -= 1
        return s_ln, max(s_ln, e_ln), None

    def add_list(items, owner: str, parent_end_0: int | None = None):
        for idx_it, item in enumerate(items):
            nxt_start = items[idx_it + 1].span.start_line - 1 if idx_it + 1 < len(items) and items[idx_it + 1].span else None
            cap_end = min(nxt_start, parent_end_0) if (nxt_start is not None and parent_end_0 is not None) else (
                nxt_start if nxt_start is not None else parent_end_0
            )
            name = item.name or "anonymous"
            q = f"{owner}.{name}" if owner else name
            base, n = q, 2
            while q in quals:
                q, n = f"{base}~{n}", n + 1
            quals.add(q)
            kind = _KIND.get(str(item.kind).lower(), "function")
            if kind == "function" and owner:
                kind = "method"
            sp = item.span
            s_ln, e_ln, matched_nd = calibrate_span(sp.start_line, sp.end_line, cap_end)
            matched_body = matched_nd.child_by_field_name("body") if matched_nd is not None else None
            he, ds = ast_header_and_doc(matched_nd, matched_body, lines, lang, s_ln, e_ln) if matched_nd is not None else (
                s_ln if s_ln < e_ln else e_ln, None
            )
            body = "\n".join(lines[s_ln - 1: e_ln])
            entry = {
                "q": q, "n": name, "k": kind, "s": s_ln, "e": e_ln, "he": he,
                "sig": one_line(item.signature), "p": owner or None, "h": body_hash(body, _COMMENT),
                "doc": one_line((item.doc_comment or "").strip().splitlines()[0] if item.doc_comment else None),
                "x": (item.visibility or "public") not in ("private", "protected"),
                **({"ds": ds} if ds else {}),
            }
            if kind in ("function", "method") and s_ln == e_ln and body.rstrip().endswith(";"):
                entry["_stub"] = True
            facts["symbols"].append(entry)
            if item.children:
                add_list(item.children, q, parent_end_0=e_ln - 1)

    add_list(r.structure, "")
    have = {s["n"] for s in facts["symbols"]}
    for s in r.symbols:  # types/constants the structure pass may miss (e.g. Go structs)
        if s.name in have or s.span is None:
            continue
        kind = _SYM_KIND.get(str(s.kind).lower())
        if not kind:
            continue
        have.add(s.name)
        quals.add(s.name)
        s_ln, e_ln, _ = calibrate_span(s.span.start_line, s.span.end_line, None)
        body = "\n".join(lines[s_ln - 1: e_ln])
        facts["symbols"].append({"q": s.name, "n": s.name, "k": kind, "s": s_ln,
                                 "e": e_ln, "he": s_ln if s_ln < e_ln else e_ln,
                                 "sig": one_line(lines[s_ln - 1] if s_ln - 1 < len(lines) else None),
                                 "p": None, "h": body_hash(body, _COMMENT), "doc": None, "x": True})

    for imp in r.imports:
        spec = _import_spec(imp.source)
        if spec:
            facts["imports"].append({"m": spec, "names": [[i, i] for i in imp.items], "star": imp.is_wildcard,
                                     "alias": imp.alias, "line": (imp.span.start_line + 1) if imp.span else 0,
                                     "re": False})

    _attach_methods(facts["symbols"])
    facts["refs"] = _tag_refs(text, lang, facts["symbols"], src=src, tree=tree)
    if re.search(r"^\s*(func|fn)\s+main\s*\(|public\s+static\s+void\s+main\s*\(|^#!", text, re.M):
        facts["entry"] = True
    return finalize_symbols(facts, lang=lang)


_GO_RECV = re.compile(r"^func\s*\(\s*\w*\s*\*?\s*([A-Za-z_]\w*)")


def _attach_methods(symbols: list[dict]):
    """Put Go receiver methods and Rust/Swift `impl X` / `extension X` members under the type X itself."""
    types: dict[str, str] = {}
    for s in symbols:  # first declaration wins: the struct, not its impl block
        if s["p"] is None and s["k"] in ("class", "interface", "type", "enum"):
            types.setdefault(s["n"], s["q"])

    def move(s, parent, top: bool = True):
        old = s["q"]
        s["p"], s["q"] = parent, f"{parent}.{s['n']}"
        if top:
            s["ool"] = True
        if s["k"] == "function":
            s["k"] = "method"
        for c in symbols:
            if c["p"] == old:
                move(c, s["q"], top=False)

    drop = []
    for s in symbols:
        if s["p"] is None and s["k"] in ("function", "method") and s["sig"]:
            m = _GO_RECV.match(s["sig"])
            if m and m.group(1) in types:
                move(s, types[m.group(1)])
        elif s["p"] is None and s["q"] != types.get(s["n"], s["q"]) and s["n"] in types:
            target = types[s["n"]]
            for c in symbols:
                if c["p"] == s["q"]:
                    move(c, target)
            drop.append(s)
    for s in drop:
        symbols.remove(s)
    seen: set[str] = set()
    for s in symbols:  # moving may create duplicates
        base, n = s["q"], 2
        while s["q"] in seen:
            s["q"], n = f"{base}~{n}", n + 1
        seen.add(s["q"])


def _import_spec(stmt: str) -> str | None:
    stmt = stmt.strip()
    m = _QUOTED.search(stmt)
    if m:
        return m.group(1)
    m = _PATHISH.search(stmt)
    if m:
        spec = m.group(1).strip().rstrip(";").split(" as ")[0].strip()
        spec = re.sub(r"::\{.*$|\.\*$|::\*$", "", spec)
        return spec or None
    return None


def _tag_refs(text: str, lang: str, symbols: list[dict], src: bytes | None = None, tree=None) -> list[dict]:
    from tree_sitter import QueryCursor
    q = _tags_query(lang)
    if q is None:
        return []
    if src is None:
        src = text.encode("utf-8", "surrogatepass")
    if tree is None:
        tree = parser_for(lang).parse(src)
    spans = sorted(((s["s"], s["e"], s["q"]) for s in symbols), key=lambda x: (x[0], -x[1]))
    out = []
    for _, caps in QueryCursor(q).matches(tree.root_node):
        ref_kind = next((k for k in caps if k.startswith("reference.")), None)
        if ref_kind is None or "name" not in caps:
            continue
        ref_node = caps[ref_kind][0]
        name_node = caps["name"][0]
        head = text_of(ref_node, src).split("(")[0].replace(" ", "").replace("\n", "")
        name = head if _DOTTED.match(head) and head.endswith(text_of(name_node, src)) else text_of(name_node, src)
        line = ref_node.start_point[0] + 1
        owner = ""
        for s, e, qual in spans:  # innermost enclosing symbol
            if s <= line <= e:
                owner = qual
        kind = {"reference.call": "call", "reference.class": "new", "reference.implementation": "implements",
                "reference.type": "type"}.get(ref_kind, "ref")
        out.append({"f": owner, "n": name.replace("::", "."), "k": kind, "line": line})
    return out
