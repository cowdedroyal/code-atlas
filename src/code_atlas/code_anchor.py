"""Multi-language Tree-sitter statement/block anchor resolution and boilerplate noise detection.

Supports every language category in Code Atlas:
- Tier 1 & Tier 2 programming languages (Python, JS/TS/TSX, Go, Java, Rust, C/C++, C#, Ruby, PHP, Kotlin, Swift, Bash, …)
- Single-File Components (Vue, Svelte `<script>`, `<template>`, `<style>`)
- Document & config formats (Markdown headings/sections/lists/tables/fences, YAML, TOML, JSON/JSONC, SQL, Dockerfile, Makefile)
"""

from __future__ import annotations

import re
from pathlib import Path

from .extract.ts import parser_for
from .languages import detect

_SCRIPT_TAG = re.compile(r"<script\b([^>]*)>(.*?)</script>", re.S | re.I)
_STYLE_TAG = re.compile(r"<style\b([^>]*)>(.*?)</style>", re.S | re.I)
_MD_FENCE_OPEN = re.compile(r"^\s*(```+|~~~+)\s*([A-Za-z0-9_+#.-]*)")

_GRAMMAR_ALIASES = {
    "makefile": "make",
    "jsonc": "json",
    "mdx": "markdown",
    "jsx": "javascript",
    "cjs": "javascript",
    "mjs": "javascript",
    "mts": "typescript",
    "cts": "typescript",
    "pyi": "python",
}

# AST nodes whose children are sequential statements/declarations.
_BODY_CONTAINERS = {
    "module", "program", "source_file", "translation_unit", "compilation_unit",
    "script", "chunk", "document", "stream",
    "block", "statement_block", "compound_statement", "body", "body_statement",
    "suite", "do_block", "begin", "then", "consequence", "alternative",
    "class_body", "interface_body", "enum_body", "declaration_list", "field_declaration_list",
    "namespace_body", "impl_item", "switch_body", "match_block", "match_body",
    "case_statement_list", "statement_list", "top_level_object",
}

# Explicit branch/handler clauses that stand on their own when matched on their header.
_CLAUSE_NODES = {
    "elif_clause", "else_clause", "except_clause", "catch_clause", "finally_clause",
    "case_clause", "switch_case", "switch_default", "match_arm", "when", "rescue", "ensure",
    "if_let_expression", "guard_statement",
}

# Large structural containers we should not expand a single inner statement into.
_TYPE_CONTAINERS = {
    "class_definition", "class_declaration", "class", "abstract_class_declaration",
    "interface_declaration", "struct_item", "struct_specifier", "impl_item",
    "namespace_definition", "module", "internal_module", "enum_declaration", "enum_item",
}

_BODY_FIELD_NAMES = ("body", "consequence", "block")


def node_line_span(node) -> tuple[int, int]:
    """1-based inclusive `[start_line, end_line]`, trimming trailing newline-at-col-0 overhang."""
    start = node.start_point[0] + 1
    end_row, end_col = node.end_point
    end = end_row if (end_col == 0 and end_row >= start) else end_row + 1
    return start, max(start, end)


def grammar_for_file(path: str, lang: str | None = None) -> str | None:
    raw = lang or detect(path).lang
    if not raw:
        ext = Path(path).suffix.lower().lstrip(".")
        raw = _GRAMMAR_ALIASES.get(ext, ext or None)
    if not raw:
        return None
    return _GRAMMAR_ALIASES.get(raw, raw)


def _norm_ws(s: str) -> str:
    return re.sub(r"\s+", " ", s.strip())


def find_match_lines(lines: list[str], match: str, lo: int = 1, hi: int | None = None) -> tuple[int, int] | None:
    """Locate 1-based `[start, end]` lines matching `match` within `lines[lo-1:hi]`."""
    if not lines or not match or not match.strip():
        return None
    n = len(lines)
    lo = max(1, min(n, lo))
    hi = n if hi is None else max(lo, min(n, hi))
    needle_lines = [ln.strip() for ln in match.strip().splitlines() if ln.strip()]
    if not needle_lines:
        return None

    # 1. Exact substring match on a single line (or contiguous multi-line sequence)
    if len(needle_lines) == 1:
        needle = needle_lines[0]
        for idx in range(lo - 1, hi):
            if needle in lines[idx]:
                return idx + 1, idx + 1
        norm_needle = _norm_ws(needle)
        for idx in range(lo - 1, hi):
            if norm_needle and norm_needle in _norm_ws(lines[idx]):
                return idx + 1, idx + 1
        # Case-insensitive fallback
        low_needle = norm_needle.lower()
        for idx in range(lo - 1, hi):
            if low_needle and low_needle in _norm_ws(lines[idx]).lower():
                return idx + 1, idx + 1
        # Multi-line collapsed window fallback (e.g. match spans a wrapped call signature)
        for idx in range(lo - 1, hi):
            joined = _norm_ws(" ".join(lines[idx: min(hi, idx + 5)]))
            if norm_needle and norm_needle in joined:
                end_idx = idx
                acc = _norm_ws(lines[idx])
                while norm_needle not in acc and end_idx + 1 < min(hi, idx + 5):
                    end_idx += 1
                    acc = _norm_ws(acc + " " + lines[end_idx])
                return idx + 1, end_idx + 1
    else:
        k = len(needle_lines)
        for idx in range(lo - 1, hi - k + 1):
            if all(needle_lines[j] in lines[idx + j] for j in range(k)):
                return idx + 1, idx + k
        for idx in range(lo - 1, hi - k + 1):
            if all(_norm_ws(needle_lines[j]) in _norm_ws(lines[idx + j]) for j in range(k)):
                return idx + 1, idx + k
    return None


def _smallest_covering(node, start_line: int, end_line: int):
    best = node
    stack = [node]
    while stack:
        cur = stack.pop()
        s, e = node_line_span(cur)
        if s <= start_line and e >= end_line:
            if (e - s) <= (node_line_span(best)[1] - node_line_span(best)[0]):
                best = cur
            for ch in reversed(cur.named_children):
                stack.append(ch)
    return best


def _body_child(node):
    for fname in _BODY_FIELD_NAMES:
        ch = node.child_by_field_name(fname)
        if ch is not None:
            return ch
    for ch in node.named_children:
        if ch.type in _BODY_CONTAINERS and node_line_span(ch)[0] >= node_line_span(node)[0]:
            return ch
    return None


def _expand_code_ast(root, l1: int, l2: int, compact_limit: int = 14, max_span: int = 28) -> tuple[int, int]:
    cur = _smallest_covering(root, l1, l2)
    if cur is None or cur == root:
        return l1, l2

    # Walk upward until we hit the innermost statement / declaration / branch clause.
    chosen = None
    node = cur
    while node is not None and node != root:
        parent = node.parent
        ntype = node.type
        if ntype in _CLAUSE_NODES:
            chosen = node
            break
        if (ntype.endswith(("_statement", "_declaration", "_definition", "_item", "_directive", "_instruction", "_rule"))
                and ntype not in _BODY_CONTAINERS):
            chosen = node
            break
        if parent is not None and (parent == root or parent.type in _BODY_CONTAINERS) and ntype not in _BODY_CONTAINERS:
            chosen = node
            break
        node = parent

    if chosen is None:
        s, e = node_line_span(cur)
        return s, min(e, s + max_span - 1)

    # Include attached decorators (`decorated_definition` / preceding attributes) when compact.
    if chosen.parent is not None and chosen.parent.type in ("decorated_definition", "export_statement"):
        chosen = chosen.parent

    s, e = node_line_span(chosen)
    body = _body_child(chosen)
    if body is not None:
        bs, _ = node_line_span(body)
        # If matched on the header of a compound construct:
        if l1 <= bs:
            is_type_box = chosen.type in _TYPE_CONTAINERS
            is_loop_or_fn = any(k in chosen.type for k in ("while", "for", "function", "method", "fn_item", "func_"))
            limit = 4 if is_loop_or_fn else compact_limit
            if not is_type_box and (e - s + 1) <= limit:
                return s, e
            # Compound loop/function/large branch: highlight just the header/condition!
            header_end = bs - 1 if bs > s else max(l2, s)
            return s, min(e, max(s, header_end))

    if e - s + 1 > max_span:
        return l1, min(e, l1 + max_span - 1)
    return s, e


def _expand_markdown_ast(text: str, lines: list[str], l1: int, l2: int, max_span: int = 24) -> tuple[int, int]:
    # Check if l1..l2 is inside a fenced code block first.
    fence_open_line = None
    fence_marker = ""
    fence_lang = ""
    for i, ln in enumerate(lines, 1):
        m = _MD_FENCE_OPEN.match(ln)
        if fence_open_line is None:
            if m:
                fence_open_line = i
                fence_marker = m.group(1)[:3]
                fence_lang = m.group(2).lower()
        else:
            if ln.lstrip().startswith(fence_marker):
                fence_close_line = i
                if fence_open_line <= l1 <= fence_close_line:
                    if fence_close_line - fence_open_line + 1 <= 6:
                        return fence_open_line, fence_close_line
                    if fence_lang and fence_open_line < l1 < fence_close_line:
                        inner_lines = lines[fence_open_line: fence_close_line - 1]
                        inner_text = "\n".join(inner_lines)
                        g = _GRAMMAR_ALIASES.get(fence_lang, fence_lang)
                        try:
                            tree = parser_for(g).parse(inner_text.encode("utf-8", "replace"))
                            rel1 = l1 - fence_open_line
                            rel2 = min(len(inner_lines), max(rel1, l2 - fence_open_line))
                            is_lo, is_hi = _expand_code_ast(tree.root_node, rel1, rel2, max_span=max_span)
                            return fence_open_line + is_lo, fence_open_line + is_hi
                        except Exception:
                            pass
                    if fence_close_line - fence_open_line + 1 <= max_span:
                        return fence_open_line, fence_close_line
                    return l1, min(fence_close_line, l1 + max_span - 1)
                fence_open_line = None

    try:
        tree = parser_for("markdown").parse(text.encode("utf-8", "replace"))
    except Exception:
        return l1, l2

    cur = _smallest_covering(tree.root_node, l1, l2)
    node = cur
    while node is not None and node != tree.root_node:
        t = node.type
        s, e = node_line_span(node)
        if t in ("atx_heading", "setext_heading"):
            sec = node.parent
            if sec is not None and sec.type == "section":
                ss, se = node_line_span(sec)
                if se - ss + 1 <= 18:
                    return ss, se
                # Long section: include heading + its first content block (paragraph/list/table/fence).
                kids = [c for c in sec.named_children if node_line_span(c)[0] > e and c.type != "section"]
                if kids:
                    _, ke = node_line_span(kids[0])
                    return s, min(se, s + max_span - 1, ke)
            return s, e
        if t in ("fenced_code_block", "pipe_table", "block_quote", "list_item", "paragraph", "indented_code_block"):
            return (s, e) if (e - s + 1) <= max_span else (l1, min(e, l1 + max_span - 1))
        node = node.parent
    return l1, l2


def _expand_data_ast(text: str, grammar: str, l1: int, l2: int, max_span: int = 22) -> tuple[int, int]:
    try:
        tree = parser_for(grammar).parse(text.encode("utf-8", "replace"))
    except Exception:
        return l1, l2
    cur = _smallest_covering(tree.root_node, l1, l2)
    target_types = {
        "yaml": {"block_mapping_pair", "flow_pair", "block_sequence_item"},
        "json": {"pair", "object"},
        "toml": {"pair", "table", "table_array_element"},
        "sql": {"statement", "create_table", "create_view", "create_function", "create_index", "select", "insert", "update", "delete"},
        "dockerfile": {"from_instruction", "run_instruction", "cmd_instruction", "entrypoint_instruction",
                       "copy_instruction", "add_instruction", "env_instruction", "arg_instruction", "expose_instruction",
                       "workdir_instruction", "label_instruction"},
        "make": {"rule", "variable_assignment", "define_directive", "conditional"},
    }.get(grammar, set())

    node = cur
    while node is not None and node != tree.root_node:
        if node.type in target_types or (node.parent == tree.root_node and node.type not in _BODY_CONTAINERS):
            s, e = node_line_span(node)
            if e - s + 1 <= max_span:
                return s, e
            return s, min(e, max(l2, s + 5))
        node = node.parent
    s, e = node_line_span(cur)
    return (s, e) if (e - s + 1) <= max_span else (l1, min(e, l1 + max_span - 1))


def _expand_sfc(text: str, l1: int, l2: int, max_span: int = 26) -> tuple[int, int]:
    for tag_re, default_g in ((_SCRIPT_TAG, "javascript"), (_STYLE_TAG, "css")):
        for m in tag_re.finditer(text):
            attrs, body = m.group(1), m.group(2)
            offset = text.count("\n", 0, m.start(2))
            body_lines = body.count("\n") + 1
            if offset + 1 <= l1 <= offset + body_lines:
                g = "typescript" if (default_g == "javascript" and re.search(r'lang\s*=\s*["\']ts', attrs)) else default_g
                try:
                    tree = parser_for(g).parse(body.encode("utf-8", "replace"))
                    rel1 = max(1, l1 - offset)
                    rel2 = max(rel1, min(body_lines, l2 - offset))
                    s, e = _expand_code_ast(tree.root_node, rel1, rel2, max_span=max_span)
                    return offset + s, offset + e
                except Exception:
                    return l1, l2
    # Template section: parse with HTML grammar
    try:
        tree = parser_for("html").parse(text.encode("utf-8", "replace"))
        cur = _smallest_covering(tree.root_node, l1, l2)
        node = cur
        while node is not None and node != tree.root_node:
            if node.type in ("element", "self_closing_tag", "script_element", "style_element"):
                s, e = node_line_span(node)
                return (s, e) if (e - s + 1) <= 16 else (s, min(e, max(l2, s + 3)))
            node = node.parent
    except Exception:
        pass
    return l1, l2


def resolve_anchor(
    text: str,
    path: str,
    lang: str | None = None,
    match: str = "",
    within_span: tuple[int, int] | None = None,
    max_span: int = 28,
) -> tuple[int, int] | None:
    """Resolve `match` text inside `path` to exact AST-aligned 1-based `[start_line, end_line]`."""
    lines = text.splitlines()
    if not lines:
        return None
    lo, hi = within_span if within_span else (1, len(lines))
    hit = find_match_lines(lines, match, lo, hi)
    if hit is None and within_span is not None:
        # Fallback to whole file if the symbol span shifted slightly or matched a decorator/header line above.
        hit = find_match_lines(lines, match, 1, len(lines))
    if hit is None:
        return None
    l1, l2 = hit
    grammar = grammar_for_file(path, lang)
    if grammar in ("vue", "svelte"):
        res = _expand_sfc(text, l1, l2, max_span=max_span)
    elif grammar == "markdown":
        res = _expand_markdown_ast(text, lines, l1, l2, max_span=max_span)
    elif grammar in ("yaml", "json", "toml", "sql", "dockerfile", "make"):
        res = _expand_data_ast(text, grammar, l1, l2, max_span=max_span)
    elif grammar:
        try:
            tree = parser_for(grammar).parse(text.encode("utf-8", "replace"))
            res = _expand_code_ast(tree.root_node, l1, l2, max_span=max_span)
        except Exception:
            res = (l1, l2)
    else:
        res = (l1, l2)
    r_lo, r_hi = res
    while r_hi > r_lo and r_hi <= len(lines) and not lines[r_hi - 1].strip():
        r_hi -= 1
    return r_lo, r_hi


_NOISE_CALL_RE = re.compile(
    r"^\s*(?:await\s+)?"
    r"(?:logger|logging|log|_logger|console|slog|tracing|warnings)\s*(?:\.|::)\s*"
    r"(?:debug|info|warn|warning|trace|log|dir)\b"
    r"|^\s*attach_usage_to_span\s*\(",
)


def detect_noise_folds(
    text: str,
    path: str,
    lang: str | None,
    window_lo: int,
    window_hi: int,
    keep_lines: set[int] | None = None,
) -> list[dict]:
    """Deterministically find inline boilerplate blocks (`TYPE_CHECKING`, logger/telemetry calls) inside `[window_lo, window_hi]`."""
    lines = text.splitlines()
    if not lines or window_lo >= window_hi:
        return []
    keep = keep_lines or set()
    grammar = grammar_for_file(path, lang)
    if grammar in ("markdown", "yaml", "json", "toml", "sql", "dockerfile", "make", None):
        return []

    raw_spans: list[tuple[int, int, str]] = []
    try:
        parse_g = "typescript" if grammar in ("vue", "svelte") else grammar
        if grammar not in ("vue", "svelte"):
            tree = parser_for(parse_g).parse(text.encode("utf-8", "replace"))
            stack = [tree.root_node]
            while stack:
                node = stack.pop()
                s, e = node_line_span(node)
                if e < window_lo or s > window_hi:
                    continue
                if s >= window_lo and e <= window_hi and not any(ln in keep for ln in range(s, e + 1)):
                    first_line = lines[s - 1].strip() if 1 <= s <= len(lines) else ""
                    if node.type == "if_statement" and re.match(r"^if\s+(?:typing\.)?TYPE_CHECKING\b", first_line):
                        raw_spans.append((s, e, "Python 静态类型检查标注，运行时不执行"))
                        continue
                    if node.type in ("type_alias_declaration", "interface_declaration") and e - s + 1 >= 2:
                        raw_spans.append((s, e, "局部静态类型声明，不影响运行逻辑"))
                        continue
                    if ((node.type in ("call", "call_expression") or node.type.endswith("_statement"))
                            and not _body_child(node)
                            and _NOISE_CALL_RE.match(first_line) and e - s + 1 >= 2):
                        reason = "链路追踪埋点统计，不影响业务走向" if "span" in first_line else "日志与调试打印，不影响主流程"
                        raw_spans.append((s, e, reason))
                        continue
                for ch in reversed(node.named_children):
                    stack.append(ch)
    except Exception:
        return []

    raw_spans.sort(key=lambda x: (x[0], -x[1]))
    merged: list[dict] = []
    for s, e, reason in raw_spans:
        if merged and s <= merged[-1]["to"] + 1 and merged[-1]["reason"] == reason:
            merged[-1]["to"] = max(merged[-1]["to"], e)
        elif not any(m["from"] <= s and e <= m["to"] for m in merged):
            merged.append({"from": s, "to": e, "reason": reason})
    return merged
