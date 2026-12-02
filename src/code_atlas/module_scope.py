"""Symbol endpoints for execution outside named declarations in the L2 viewer.

The scanner's original ownership and L1 aggregation remain intact. A module
scope is a derived symbol including anonymous callbacks, not a declaration
enclosing the file's other symbols.
"""
from __future__ import annotations

EXECUTION_EDGES = {"calls", "instantiates", "references"}


def declaration_folds(text: str, lang: str, symbols: list[dict]) -> list[dict]:
    """Fold declaration bodies, preserving decorators, signatures and closing braces.

    Use the same grammar as the scanner. Only fold complete interior lines so
    default arguments, base classes, and executable code on a shared line remain
    visible. Anonymous callbacks absent from the symbol list remain visible too.
    """
    from .extract import node_span
    from .extract.ts import parser_for
    if lang in ("vue", "svelte"):
        import re
        from .extract.ecmascript import _SCRIPT
        result = []
        for match in _SCRIPT.finditer(text):
            attrs, source = match.group(1), match.group(2)
            offset = text.count("\n", 0, match.start(2))
            script_lang = (
                "tsx" if re.search(r'lang\s*=\s*["\']tsx\b', attrs, re.I)
                else "typescript" if re.search(r'lang\s*=\s*["\']ts\b', attrs, re.I)
                else "javascript"
            )
            shifted = [{**s, "start": s["start"] - offset, "end": s["end"] - offset} for s in symbols]
            for fold in declaration_folds(source, script_lang, shifted):
                result.append({**fold, "from": fold["from"] + offset, "to": fold["to"] + offset})
        return result
    lines = text.splitlines()
    declarations = [s for s in symbols if s["kind"] in
                    {"function", "method", "class", "interface", "namespace", "type", "enum"}]
    spans = {(s["start"], s["end"]): s for s in sorted(declarations, key=lambda s: s["id"], reverse=True)}
    tree = parser_for(lang).parse(text.encode("utf-8", "replace"))
    stack = [tree.root_node]
    folds = {}
    while stack:
        node = stack.pop()
        span = node_span(node, lines)
        symbol = spans.get(span)
        if symbol:
            target_node = node
            if target_node.type in ("decorated_definition", "export_statement"):
                target_node = target_node.child_by_field_name("definition") or target_node.child_by_field_name("declaration") or target_node
            body = target_node.child_by_field_name("body")
            if body is None:  # const renderer = (...) => { ... }
                candidates = list(target_node.named_children)
                while candidates:
                    child = candidates.pop()
                    if child.type in ("arrow_function", "function_expression", "function", "class"):
                        body = child.child_by_field_name("body")
                        break
                    if child.type in ("variable_declarator", "parenthesized_expression", "as_expression", "call_expression", "arguments"):
                        candidates.extend(child.named_children)
            if body is not None:
                def_start_line = target_node.start_point[0] + 1
                first = max(def_start_line + 1, body.start_point[0] + (1 if lang == "python" else 2))
                last = body.end_point[0] + (1 if lang == "python" else 0)
                if first <= last:
                    folds[(first, last)] = {"from": first, "to": last, "name": symbol["name"], "id": symbol["id"]}
        stack.extend(reversed(node.named_children))
    result = []
    for (first, last), fold in sorted(folds.items(), key=lambda x: (x[0][0], -x[0][1])):
        if not any(f["from"] <= first and last <= f["to"] for f in result):
            result.append(fold)
    return result


def symbol_ast_spans(text: str, lang: str | None, symbols: list[dict]) -> dict[str, dict]:
    """Compute exact AST `body_start` and `doc_span` for symbols in `text` with zero string heuristics."""
    if not lang or not symbols:
        return {}
    from .extract import node_span
    from .extract.ts import parser_for

    if lang in ("vue", "svelte"):
        import re
        from .extract.ecmascript import _SCRIPT
        merged: dict[str, dict] = {}
        for match in _SCRIPT.finditer(text):
            attrs, source = match.group(1), match.group(2)
            offset = text.count("\n", 0, match.start(2))
            script_lang = (
                "tsx" if re.search(r'lang\s*=\s*["\']tsx\b', attrs, re.I)
                else "typescript" if re.search(r'lang\s*=\s*["\']ts\b', attrs, re.I)
                else "javascript"
            )
            shifted = [{**s, "start": s["start"] - offset, "end": s["end"] - offset} for s in symbols]
            for sid, meta in symbol_ast_spans(source, script_lang, shifted).items():
                entry: dict = {}
                if "body_start" in meta:
                    entry["body_start"] = meta["body_start"] + offset
                if "doc_span" in meta:
                    entry["doc_span"] = [meta["doc_span"][0] + offset, meta["doc_span"][1] + offset]
                merged[sid] = entry
        return merged

    if lang in ("markdown", "yaml", "toml", "json", "sql", "dockerfile", "makefile"):
        return {}

    try:
        tree = parser_for(lang).parse(text.encode("utf-8", "replace"))
    except Exception:
        return {}

    lines = text.splitlines()
    decls = [s for s in symbols if s["kind"] in {"function", "method", "class", "interface", "namespace", "type", "enum"}]
    if not decls:
        return {}
    by_span: dict[tuple[int, int], list[dict]] = {}
    for s in decls:
        by_span.setdefault((s["start"], s["end"]), []).append(s)

    out: dict[str, dict] = {}
    stack = [tree.root_node]
    while stack:
        node = stack.pop()
        # Match either the node's own span or its span when preceded by attributes/decorators
        cands = by_span.get(node_span(node, lines))
        if cands:
            target = node
            while target.type in ("decorated_definition", "export_statement", "template_declaration"):
                nxt = target.child_by_field_name("definition") or target.child_by_field_name("declaration")
                if nxt is None:
                    nxt = next((c for c in target.named_children if c.type not in ("decorator", "type_parameters")), None)
                if nxt is None or nxt is target:
                    break
                target = nxt
            body = target.child_by_field_name("body")
            if body is None:
                for ch in target.named_children:
                    if ch.type in ("arrow_function", "function_expression", "function", "class", "declaration_list"):
                        body = ch.child_by_field_name("body") or (ch if ch.type == "declaration_list" else None)
                        break
                    if ch.type == "variable_declarator":
                        val = ch.child_by_field_name("value")
                        if val is not None:
                            body = val.child_by_field_name("body")
                            break
            if body is not None:
                def_start = target.start_point[0] + 1
                bs = max(def_start + 1, body.start_point[0] + (1 if lang == "python" else 2))
                doc_sp = None
                if lang == "python":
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
                        if de - ds >= 5:
                            first_txt = lines[ds - 1].strip().lstrip("rRbBuUfF").lstrip("\"'").strip() if ds - 1 < len(lines) else ""
                            summary_ln = ds if first_txt else min(de - 1, ds + 1)
                            if de >= summary_ln + 3:
                                doc_sp = [summary_ln + 1, de]
                for sym in cands:
                    meta: dict = {}
                    if bs <= sym["end"]:
                        meta["body_start"] = bs
                    if doc_sp:
                        meta["doc_span"] = doc_sp
                    if meta:
                        out[sym["id"]] = meta
        stack.extend(reversed(node.named_children))
    return out


def execution_symbols(files: dict, symbols: dict, edges: list[dict]) -> tuple[list[dict], list[dict], dict[str, str]]:
    def eligible(edge):
        return edge["type"] in EXECUTION_EDGES and edge.get("via") != "link"

    needed = {node for edge in edges if eligible(edge) for node in (edge["src"], edge["dst"])
              if node in files and files[node].get("tier") in ("1", "2")
              and files[node].get("kind") in ("source", "test")}
    ids = set(symbols)
    scopes = {}
    result = list(symbols.values())
    for path in sorted(needed):
        qual = "@module"
        n = 2
        while f"{path}#{qual}" in ids:
            qual = f"@module~{n}"
            n += 1
        sid = f"{path}#{qual}"
        scopes[path] = sid
        ids.add(sid)
        result.append({"id": sid, "path": path, "qual": qual, "name": "Module scope", "kind": "module_scope",
                       "parent": path, "start": 1, "end": max(1, files[path].get("lines") or 1),
                       "header_end": 1, "doc_start": None, "doc_end": None,
                       "sig": None, "doc": None, "hash": "", "exported": False})
    projected = [{**edge, "src": scopes.get(edge["src"], edge["src"]),
                  "dst": scopes.get(edge["dst"], edge["dst"])} if eligible(edge) else dict(edge) for edge in edges]
    return result, projected, scopes
