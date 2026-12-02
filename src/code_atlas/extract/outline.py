"""Outlines for documents and config: headings, top-level keys, tables, build stages and targets.

These files have no calls, but putting their structure on the map lets a reader see that, say,
`docker-compose.yml` defines four services, and that a README section links to the code it describes.
"""

from __future__ import annotations

import json
import re

from . import body_hash, check_span_invariants, collect_syntax_errors, empty_facts, node_span, one_line

_MD_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_MD_FENCE_OPEN = re.compile(r"^\s*(`{3,}|~{3,})")
_MD_LINK = re.compile(r"\]\(([^)\s#]+)(?:#[^)]*)?\)")
_YAML_KEY = re.compile(r"^([A-Za-z_][\w.\-/]*|\"[^\"]+\"|'[^']+')\s*:(\s|$)")
_TOML_TABLE = re.compile(r"^\s*\[\[?([^\]]+)\]\]?\s*$")
_TOML_KEY = re.compile(r"^([A-Za-z_][\w\-]*)\s*=")
_SQL = re.compile(r"create\s+(?:or\s+replace\s+)?(?:temp(?:orary)?\s+)?(table|view|materialized\s+view|function|procedure|index|type|trigger)\s+(?:if\s+not\s+exists\s+)?([\w.\"`\[\]]+)", re.I)
_DOCKER_FROM = re.compile(r"^\s*FROM\s+(\S+)(?:\s+AS\s+(\S+))?", re.I)
_MAKE_TARGET = re.compile(r"^([A-Za-z0-9_.\-/]+)\s*:(?!=)")
# Second-level keys worth showing for well-known files (compose services, CI jobs, npm scripts…).
_EXPAND = {"services", "jobs", "scripts", "workflows", "stages", "paths", "components", "definitions", "volumes"}


def extract_outline(path: str, fmt: str | None, text: str) -> dict:
    facts = empty_facts()
    lines = text.splitlines()
    fn = {"markdown": _markdown, "yaml": _yaml, "toml": _toml, "json": _json, "sql": _sql,
          "dockerfile": _dockerfile, "makefile": _makefile}.get(fmt or "")
    if fn:
        fn(lines, facts)
    _finish(lines, facts, fmt)
    return facts


def _sym(facts, name, kind, line, parent=None, sig=None, end_line: int | None = None):
    q = f"{parent}/{name}" if parent else name
    base, n = q, 2
    existing = {s["q"] for s in facts["symbols"]}
    while q in existing:
        q, n = f"{base}~{n}", n + 1
    entry = {"q": q, "n": name, "k": kind, "s": line, "e": end_line or line, "sig": one_line(sig, 120),
             "p": parent, "h": "", "doc": None, "x": True}
    if end_line is not None:
        entry["_fixed_e"] = True
    facts["symbols"].append(entry)
    return q


def _finish(lines, facts, fmt: str | None = None):
    """End line of each symbol = line before the next sibling-or-ancestor starts; hash that span."""
    syms = facts["symbols"]
    depth = {}
    for s in syms:
        depth[s["q"]] = depth.get(s["p"], -1) + 1 if s["p"] else 0
    for i, s in enumerate(syms):
        if s.pop("_fixed_e", False):
            s["e"] = max(s["s"], min(len(lines), s["e"]))
        else:
            end = len(lines)
            for t in syms[i + 1:]:
                if depth[t["q"]] <= depth[s["q"]]:
                    end = t["s"] - 1
                    break
            s["e"] = max(s["s"], end)
        while s["e"] > s["s"] and not lines[s["e"] - 1].strip():
            s["e"] -= 1
        s["he"] = s["s"] if s["s"] < s["e"] else s["e"]
        s["h"] = body_hash("\n".join(lines[s["s"] - 1: s["e"]]))
    if not facts.get("syntax_errors"):
        viol = check_span_invariants(facts, len(lines) if lines else None, lang=fmt)
        if viol:
            facts["span_violations"] = viol


def _markdown(lines, facts):
    stack: list[tuple[int, str]] = []
    fence_char: str | None = None
    fence_len = 0
    for i, line in enumerate(lines, 1):
        if fence_char is not None:
            stripped = line.strip()
            if len(stripped) >= fence_len and all(c == fence_char for c in stripped):
                fence_char = None
                fence_len = 0
            continue
        m_fence = _MD_FENCE_OPEN.match(line)
        if m_fence:
            marker = m_fence.group(1)
            fence_char = marker[0]
            fence_len = len(marker)
            continue
        m = _MD_HEADING.match(line)
        if m:
            level, title = len(m.group(1)), m.group(2).strip()
            while stack and stack[-1][0] >= level:
                stack.pop()
            q = _sym(facts, title.replace("/", "∕"), "section", i, stack[-1][1] if stack else None, line)
            stack.append((level, q))
        for link in _MD_LINK.findall(line):
            if not re.match(r"^[a-z]+:", link):
                facts["links"].append({"m": link, "line": i})


def _yaml(lines, facts):
    top = None
    child_indent = None
    for i, line in enumerate(lines, 1):
        if not line.strip() or line.lstrip().startswith("#") or line.startswith("---"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        m = _YAML_KEY.match(line.strip())
        if indent == 0:
            if m:
                name = m.group(1).strip("\"'")
                top = _sym(facts, name, "key", i, None, line)
                top_name = name
                child_indent = None
            else:
                top = None
            continue
        if top and m and top_name in _EXPAND:
            if child_indent is None:
                child_indent = indent
            if indent == child_indent:
                _sym(facts, m.group(1).strip("\"'"), "key", i, top, line)


def _toml(lines, facts):
    table = None
    for i, line in enumerate(lines, 1):
        m = _TOML_TABLE.match(line)
        if m:
            table = _sym(facts, m.group(1).strip(), "table", i, None, line)
            continue
        if table is None:
            m = _TOML_KEY.match(line)
            if m:
                _sym(facts, m.group(1), "key", i, None, line)


def _json(lines, facts):
    from .ts import parser_for, text_of
    text = "\n".join(lines)
    src = text.encode("utf-8", "surrogatepass")
    try:
        tree = parser_for("json").parse(src)
    except Exception:
        return
    errs = collect_syntax_errors(tree)
    if errs:
        facts["syntax_errors"] = errs
    root_obj = next((c for c in tree.root_node.named_children if c.type == "object"), None)
    if root_obj is None:
        return

    def str_val(knode) -> str:
        frag = next((c for c in knode.named_children if c.type == "string_content"), None)
        return text_of(frag, src) if frag is not None else text_of(knode, src).strip('"')

    for pair in root_obj.named_children:
        if pair.type != "pair":
            continue
        knode, vnode = pair.child_by_field_name("key"), pair.child_by_field_name("value")
        if knode is None:
            continue
        key = str_val(knode)
        s_ln, e_ln = node_span(pair, lines)
        q = _sym(facts, key, "key", s_ln, None, lines[s_ln - 1] if s_ln - 1 < len(lines) else key, end_line=e_ln)
        if key in _EXPAND and vnode is not None and vnode.type == "object" and len(vnode.named_children) <= 60:
            for spair in vnode.named_children:
                if spair.type != "pair":
                    continue
                sk = spair.child_by_field_name("key")
                if sk is None:
                    continue
                s2_ln, e2_ln = node_span(spair, lines)
                _sym(facts, str_val(sk), "key", s2_ln, q, lines[s2_ln - 1] if s2_ln - 1 < len(lines) else "", end_line=e2_ln)


_SQL_DOLLAR = re.compile(r"\$([A-Za-z_]\w*)?\$")


def _sql(lines, facts):
    dollar_tag: str | None = None
    in_routine_block = 0
    for i, line in enumerate(lines, 1):
        # Track PostgreSQL `$$ ... $$` / `$body$ ... $body$` blocks so inner `CREATE TEMP TABLE` never splits outer functions!
        tags = [m.group(0) for m in _SQL_DOLLAR.finditer(line)]
        was_in_dollar = dollar_tag is not None
        for tg in tags:
            if dollar_tag is None:
                dollar_tag = tg
            elif dollar_tag == tg:
                dollar_tag = None
        if was_in_dollar or dollar_tag is not None:
            if not was_in_dollar:
                # Opening line of `CREATE FUNCTION ... AS $$`: still check `_SQL` on this header line!
                for m in _SQL.finditer(line):
                    kind = m.group(1).lower().split()[-1]
                    _sym(facts, m.group(2).strip('"`[]'), {"view": "view", "table": "table"}.get(kind, kind), i, None, line)
            continue
        upper = line.upper()
        if in_routine_block > 0:
            if re.search(r"\bBEGIN\b", upper):
                in_routine_block += 1
            if re.search(r"\bEND\s*;", upper):
                in_routine_block = max(0, in_routine_block - 1)
            continue
        for m in _SQL.finditer(line):
            kind = m.group(1).lower().split()[-1]
            _sym(facts, m.group(2).strip('"`[]'), {"view": "view", "table": "table"}.get(kind, kind), i, None, line)
            if kind in ("function", "procedure", "trigger") and re.search(r"\bBEGIN\b", upper) and not re.search(r"\bEND\s*;", upper):
                in_routine_block = 1


def _dockerfile(lines, facts):
    for i, line in enumerate(lines, 1):
        m = _DOCKER_FROM.match(line)
        if m:
            _sym(facts, m.group(2) or m.group(1), "stage", i, None, line)
        if re.match(r"^\s*(ENTRYPOINT|CMD)\b", line, re.I):
            facts["entry"] = True


def _makefile(lines, facts):
    for i, line in enumerate(lines, 1):
        m = _MAKE_TARGET.match(line)
        if m and not m.group(1).startswith("."):
            _sym(facts, m.group(1), "target", i, None, line)
