"""Tier-1 JavaScript / TypeScript / TSX extractor (also the <script> block of Vue and Svelte files).

Symbols are module-level declarations and class members; functions nested inside function bodies
(event handlers, closures) are not separate symbols — their calls are attributed to the enclosing one.
"""

from __future__ import annotations

import re

from . import ast_header_and_doc, body_hash, collect_syntax_errors, empty_facts, finalize_symbols, node_span, one_line
from .ts import parser_for, text_of

_DOTTED = re.compile(r"^[A-Za-z_$][\w$.]*$")
_COMMENT = r"//[^\n]*|/\*.*?\*/"
_FUNC_VALUES = {"arrow_function", "function_expression", "function", "generator_function"}
_DECL_KIND = {
    "function_declaration": "function", "generator_function_declaration": "function",
    "function_signature": "function",
    "class_declaration": "class", "abstract_class_declaration": "class", "class": "class",
    "interface_declaration": "interface", "type_alias_declaration": "type", "enum_declaration": "enum",
    "module": "namespace", "internal_module": "namespace",
}
_SKIP = {"string", "template_string", "comment", "regex", "number"}
_SCRIPT = re.compile(r"<script\b([^>]*)>(.*?)</script>", re.S | re.I)


def extract_ecmascript(text: str, lang: str, quals: set[str] | None = None) -> dict:
    src = text.encode("utf-8", "surrogatepass")
    lines = text.splitlines()
    tree = parser_for(lang).parse(src)
    w = _Walker(src, lines, quals, lang=lang)
    errs = collect_syntax_errors(tree)
    if errs:
        w.facts["syntax_errors"] = errs
    w.module(tree.root_node)
    w.facts["doc"] = _header_comment(text)
    if text.startswith("#!"):
        w.facts["entry"] = True
    return finalize_symbols(w.facts, lang=lang) if quals is None else w.facts


def extract_sfc(text: str) -> dict:
    """Vue/Svelte: parse every <script> block with the JS/TS/TSX walker and shift line numbers."""
    facts = empty_facts()
    comments = [(c.start(), c.end()) for c in re.finditer(r"<!--.*?-->", text, re.S)]
    quals: set[str] = set()  # shared across blocks so a name declared twice gets the usual ~n suffix
    sfc_errs: list[dict] = []
    for m in _SCRIPT.finditer(text):
        if any(a <= m.start() < b for a, b in comments):
            continue  # a commented-out <script> block is not code
        attrs, body = m.group(1), m.group(2)
        if re.search(r'lang\s*=\s*["\']tsx\b', attrs, re.I):
            lang = "tsx"
        elif re.search(r'lang\s*=\s*["\']ts\b', attrs, re.I):
            lang = "typescript"
        else:
            lang = "javascript"
        offset = text.count("\n", 0, m.start(2))
        part = extract_ecmascript(body, lang, quals)
        for s in part["symbols"]:
            s["s"] += offset
            s["e"] += offset
            if "he" in s and s["he"] is not None:
                s["he"] += offset
            if s.get("ds"):
                s["ds"] = [d + offset for d in s["ds"]]
        for err in part.get("syntax_errors") or []:
            sfc_errs.append({**err, "line": err["line"] + offset})
        for key in ("imports", "refs"):
            for r in part[key]:
                r["line"] += offset
        for key in ("symbols", "imports", "refs"):
            facts[key].extend(part[key])
    if sfc_errs:
        facts["syntax_errors"] = sfc_errs[:8]
    return finalize_symbols(facts, lang="vue")


class _Walker:
    def __init__(self, src: bytes, lines: list[str] | None = None, quals: set[str] | None = None, lang: str = "javascript"):
        self.src = src
        self.lines = lines
        self.lang = lang
        self.facts = empty_facts()
        self.quals: set[str] = quals if quals is not None else set()
        self.exported_names: set[str] = set()

    def t(self, node) -> str:
        return text_of(node, self.src)

    # --- module level --------------------------------------------------------------------------
    def module(self, root):
        for ch in root.named_children:
            self.statement(ch, exported=False)
        for s in self.facts["symbols"]:
            if s["p"] is None and s["n"] in self.exported_names:
                s["x"] = True

    def statement(self, node, exported: bool):
        t = node.type
        if t == "import_statement":
            self.import_stmt(node)
        elif t == "export_statement":
            self.export_stmt(node)
        elif t in _DECL_KIND:
            self.declaration(node, "", exported)
        elif t in ("lexical_declaration", "variable_declaration"):
            self.variables(node, exported)
        elif t == "ambient_declaration":
            for ch in node.named_children:
                self.statement(ch, exported)
        elif t == "expression_statement":
            self.module_expression(node)
        else:
            self.refs(node, "")

    def import_stmt(self, node):
        src_node = node.child_by_field_name("source")
        spec = self.string(src_node)
        imp = {"m": spec, "names": [], "star": False, "alias": None, "line": node.start_point[0] + 1, "re": False}
        for clause in node.named_children:
            if clause.type != "import_clause":
                continue
            for c in clause.named_children:
                if c.type == "identifier":
                    imp["names"].append(["default", self.t(c)])
                elif c.type == "namespace_import":
                    ids = [x for x in c.named_children if x.type == "identifier"]
                    if ids:
                        imp["alias"] = self.t(ids[0])
                elif c.type == "named_imports":
                    for s in c.named_children:
                        if s.type == "import_specifier":
                            name = self.t(s.child_by_field_name("name"))
                            alias = s.child_by_field_name("alias")
                            imp["names"].append([name, self.t(alias) if alias is not None else name])
        self.facts["imports"].append(imp)

    def export_stmt(self, node):
        decl = node.child_by_field_name("declaration")
        src_node = node.child_by_field_name("source")
        line = node.start_point[0] + 1
        is_default = any(c.type == "default" for c in node.children)
        if decl is not None:
            if decl.type in ("lexical_declaration", "variable_declaration"):
                self.variables(decl, True)
            elif decl.type in _DECL_KIND:
                q = self.declaration(decl, "", True)
                if is_default:  # `export default function MapView` — what `import MapView from` binds to
                    self.facts["default"] = q
            else:
                self.statement(decl, True)
            return
        clause = next((c for c in node.named_children if c.type == "export_clause"), None)
        if src_node is not None:  # re-export
            names = []
            if clause is not None:
                for s in clause.named_children:
                    if s.type == "export_specifier":
                        name = self.t(s.child_by_field_name("name"))
                        alias = s.child_by_field_name("alias")
                        names.append([name, self.t(alias) if alias is not None else name])
            ns = next((c for c in node.named_children if c.type == "namespace_export"), None)
            self.facts["imports"].append({"m": self.string(src_node), "names": names,
                                          "star": clause is None and ns is None,
                                          "alias": self.t(ns.named_children[0]) if ns is not None and ns.named_children else None,
                                          "line": line, "re": True})
            return
        if clause is not None:
            for s in clause.named_children:
                if s.type == "export_specifier":
                    self.exported_names.add(self.t(s.child_by_field_name("name")))
            return
        # export default <expression>
        for ch in node.named_children:
            if ch.type == "identifier":
                self.exported_names.add(self.t(ch))
                self.facts["default"] = self.t(ch)
            elif ch.type in _FUNC_VALUES or ch.type == "class":
                self.facts["default"] = self.declaration(ch, "", True, fallback_name="default")
            elif self._try_options_component(ch, node):
                pass
            else:
                self.refs(ch, "")

    def _try_options_component(self, expr, export_node) -> bool:
        """Vue/Options API: `export default defineComponent({ name, methods: { ... }, computed: { ... } })` or object."""
        obj = None
        if expr.type == "object":
            obj = expr
        elif expr.type == "call_expression":
            fn = expr.child_by_field_name("function")
            if fn is not None and self.t(fn).split(".")[-1] in ("defineComponent", "extend", "component"):
                args = expr.child_by_field_name("arguments")
                if args is not None:
                    obj = next((a for a in args.named_children if a.type == "object"), None)
        if obj is None:
            return False
        comp_name = "default"
        has_options_shape = False
        option_sections = {"methods", "computed", "watch"}
        lifecycle_hooks = {
            "setup", "data", "created", "beforeCreate", "mounted", "beforeMount",
            "updated", "beforeUpdate", "unmounted", "beforeUnmount", "destroyed",
        }
        for prop in obj.named_children:
            if prop.type == "pair":
                k_node, v_node = prop.child_by_field_name("key"), prop.child_by_field_name("value")
                k_txt = self.string(k_node) if k_node is not None else ""
                if k_txt == "name" and v_node is not None and v_node.type == "string":
                    comp_name = self.string(v_node) or "default"
                if k_txt in option_sections or k_txt in lifecycle_hooks or k_txt in ("props", "emits", "components"):
                    has_options_shape = True
            elif prop.type == "method_definition":
                nn = prop.child_by_field_name("name")
                if nn is not None and self.t(nn) in lifecycle_hooks:
                    has_options_shape = True
        if not has_options_shape:
            return False
        comp_q = self.add_symbol(obj, comp_name, "class", "", True, span=export_node)
        self.facts["default"] = comp_q
        for prop in obj.named_children:
            if prop.type == "method_definition":
                nn = prop.child_by_field_name("name")
                mname = self.t(nn) if nn is not None else "?"
                mq = self.add_symbol(prop, mname, "method", comp_q, True)
                self.refs(prop.child_by_field_name("body"), mq)
            elif prop.type == "pair":
                k_node, v_node = prop.child_by_field_name("key"), prop.child_by_field_name("value")
                k_txt = self.string(k_node) if k_node is not None else ""
                if k_txt in option_sections and v_node is not None and v_node.type == "object":
                    for sub in v_node.named_children:
                        if sub.type == "method_definition":
                            sn = sub.child_by_field_name("name")
                            sname = self.t(sn) if sn is not None else "?"
                            sq = self.add_symbol(sub, sname, "method", comp_q, True)
                            self.refs(sub.child_by_field_name("body"), sq)
                        elif sub.type == "pair":
                            sk, sv = sub.child_by_field_name("key"), sub.child_by_field_name("value")
                            sname = self.string(sk) if sk is not None else ""
                            if sname and sv is not None:
                                sq = self.add_symbol(sub, sname, "method", comp_q, True)
                                self.refs(sv, sq)
                elif k_txt in lifecycle_hooks and v_node is not None and _is_function_like(v_node):
                    mq = self.add_symbol(prop, k_txt, "method", comp_q, True)
                    self.refs(v_node, mq)
                elif v_node is not None:
                    self.refs(v_node, comp_q)
        return True

    def module_expression(self, node):
        expr = node.named_children[0] if node.named_children else None
        if expr is not None and expr.type == "assignment_expression":
            left = self.t(expr.child_by_field_name("left"))
            if left.startswith("module.exports") or left.startswith("exports."):
                right = expr.child_by_field_name("right")
                if right is not None and right.type in _FUNC_VALUES | {"class"}:
                    name = left.split(".")[-1] if left.startswith("exports.") else "default"
                    self.declaration(right, "", True, fallback_name=name)
                    return
                if right is not None and right.type == "object":
                    for p in right.named_children:
                        if p.type == "shorthand_property_identifier":
                            self.exported_names.add(self.t(p))
        self.refs(node, "")

    # --- declarations --------------------------------------------------------------------------
    def _leading_decorator(self, node):
        cur = node
        if cur.parent is not None and cur.parent.type == "export_statement":
            cur = cur.parent
        first_dec = None
        for ch in cur.children:
            if ch.type == "decorator":
                first_dec = ch
                break
            break
        prev = cur.prev_named_sibling
        while prev is not None and prev.type == "decorator" and prev.end_point[0] >= (first_dec or cur).start_point[0] - 1:
            first_dec = prev
            prev = prev.prev_named_sibling
        return first_dec or (cur if cur is not node else None)

    def _walk_fn_body_with_inners(self, body, owner_q: str, total_lines: int):
        if body is None:
            return
        if body.type != "statement_block" or total_lines < 45:
            self.refs(body, owner_q)
            return
        for ch in body.named_children:
            if ch.type in ("function_declaration", "generator_function_declaration"):
                s_ln, e_ln = node_span(ch, self.lines)
                if (e_ln - s_ln + 1) >= 12:
                    self.declaration(ch, owner_q, False)
                    continue
            elif ch.type in ("lexical_declaration", "variable_declaration") and len(ch.named_children) == 1:
                d = ch.named_children[0]
                if d.type == "variable_declarator":
                    nn, val = d.child_by_field_name("name"), d.child_by_field_name("value")
                    if nn is not None and nn.type == "identifier" and val is not None and _is_function_like(val):
                        s_ln, e_ln = node_span(ch, self.lines)
                        if (e_ln - s_ln + 1) >= 12:
                            iq = self.add_symbol(d, self.t(nn), "function", owner_q, False, span=ch)
                            for f in ("type", "value"):
                                part = d.child_by_field_name(f)
                                if part is not None:
                                    self.refs(part, iq)
                            continue
            self.refs(ch, owner_q)

    def declaration(self, node, owner: str, exported: bool, fallback_name: str | None = None, name: str | None = None):
        kind = _DECL_KIND.get(node.type, "function")
        if name is None:
            nn = node.child_by_field_name("name")
            name = self.t(nn) if nn is not None else (fallback_name or "anonymous")
        is_stub = kind == "function" and node.child_by_field_name("body") is None
        start_node = self._leading_decorator(node)
        q = self.add_symbol(node, name, kind, owner, exported, start_node=start_node, is_stub=is_stub)
        if kind == "class":
            for h in node.named_children:
                if h.type == "class_heritage":
                    for c in h.named_children:
                        if c.type == "extends_clause":
                            for v in c.named_children:
                                if v.type in ("identifier", "member_expression"):
                                    self.ref(q, self.callee(v), "inherit", v)
                                else:
                                    self.refs(v, q)
                        elif c.type == "implements_clause":
                            for v in c.named_children:
                                self.ref(q, self.t(v).split("<")[0], "implements", v)
                elif h.type in ("identifier", "member_expression") and node.child_by_field_name("name") != h:
                    pass
            body = node.child_by_field_name("body")
            if body is not None:
                self.class_body(body, q)
        elif kind == "interface":
            for c in node.named_children:
                if c.type == "extends_type_clause":
                    for v in c.named_children:
                        self.ref(q, self.t(v).split("<")[0], "inherit", v)
            self.refs(node.child_by_field_name("body"), q)
        else:
            s_ln, e_ln = node_span(node, self.lines, start_node=start_node)
            for f in ("parameters", "return_type", "value", "type_parameters"):
                part = node.child_by_field_name(f)
                if part is not None:
                    self.refs(part, q)
            self._walk_fn_body_with_inners(node.child_by_field_name("body"), q, e_ln - s_ln + 1)
        return q

    def class_body(self, body, cls: str):
        ctor_fields: list[tuple[str, object]] = []
        seen_ctor: set[str] = set()
        pending_dec_start = None
        for m in body.named_children:
            t = m.type
            if t == "decorator":
                if pending_dec_start is None:
                    pending_dec_start = m
                self.refs(m, cls)
                continue
            dec_start = pending_dec_start
            pending_dec_start = None
            if t in ("method_definition", "method_signature", "abstract_method_signature"):
                nn = m.child_by_field_name("name")
                name = self.t(nn) if nn is not None else "?"
                mbody = m.child_by_field_name("body")
                is_stub = t in ("method_signature", "abstract_method_signature") or mbody is None
                is_setter = any(c.type == "set" for c in m.children)
                setter_for = (f"{cls}.{name}" if cls else name) if is_setter else None
                q = self.add_symbol(m, name, "method", cls, True, start_node=dec_start, is_stub=is_stub, setter_for=setter_for)
                if name == "constructor" and mbody is not None:
                    for st in mbody.named_children:
                        expr = st.named_children[0] if st.type == "expression_statement" and st.named_children else None
                        if expr is not None and expr.type == "assignment_expression":
                            left = expr.child_by_field_name("left")
                            if left is not None and left.type == "member_expression":
                                obj, prop = left.child_by_field_name("object"), left.child_by_field_name("property")
                                if obj is not None and prop is not None and obj.type == "this":
                                    fname = self.t(prop)
                                    if fname and fname not in seen_ctor:
                                        seen_ctor.add(fname)
                                        ctor_fields.append((fname, st))
                s_ln, e_ln = node_span(m, self.lines, start_node=dec_start)
                for f in ("parameters", "return_type"):
                    part = m.child_by_field_name(f)
                    if part is not None:
                        self.refs(part, q)
                self._walk_fn_body_with_inners(mbody, q, e_ln - s_ln + 1)
            elif t in ("public_field_definition", "field_definition", "property_signature"):
                nn = m.child_by_field_name("name") or m.child_by_field_name("property")
                name = self.t(nn) if nn is not None else "?"
                value = m.child_by_field_name("value")
                kind = "method" if value is not None and value.type in _FUNC_VALUES else "field"
                q = self.add_symbol(m, name, kind, cls, True, start_node=dec_start)
                for f in ("type", "value"):
                    part = m.child_by_field_name(f)
                    if part is not None:
                        self.refs(part, q)
            else:
                self.refs(m, cls)
        if ctor_fields:
            declared = {s["n"] for s in self.facts["symbols"] if s["p"] == cls}
            for fname, fstmt in ctor_fields:
                if fname not in declared:
                    declared.add(fname)
                    self.add_symbol(fstmt, fname, "field", cls, not fname.startswith(("_", "#")))

    def variables(self, node, exported: bool):
        const = self.t(node).lstrip().startswith("const")
        outer_span = node.parent if (node.parent is not None and node.parent.type == "export_statement" and len(node.named_children) == 1) else node
        for d in node.named_children:
            if d.type != "variable_declarator":
                continue
            nn = d.child_by_field_name("name")
            value = d.child_by_field_name("value")
            if nn is None or nn.type != "identifier":
                self.refs(d, "")
                continue
            name = self.t(nn)
            if value is not None and value.type == "call_expression" and self.t(value.child_by_field_name("function")) == "require":
                self.require(value, name)
                continue
            if value is not None and _is_function_like(value):
                kind = "class" if value.type == "class" else "function"
            else:
                kind = "constant" if const else "variable"
            sp = outer_span if len(node.named_children) == 1 else d
            q = self.add_symbol(d, name, kind, "", exported, span=sp)
            s_ln, e_ln = node_span(sp, self.lines)
            ty_part = d.child_by_field_name("type")
            if ty_part is not None:
                self.refs(ty_part, q)
            if value is not None and kind == "function" and value.type in _FUNC_VALUES:
                for f in ("parameters", "return_type"):
                    part = value.child_by_field_name(f)
                    if part is not None:
                        self.refs(part, q)
                self._walk_fn_body_with_inners(value.child_by_field_name("body"), q, e_ln - s_ln + 1)
            elif value is not None:
                self.refs(value, q)

    def require(self, call, local: str):
        args = call.child_by_field_name("arguments")
        s = next((a for a in args.named_children if a.type == "string"), None) if args is not None else None
        if s is not None:
            self.facts["imports"].append({"m": self.string(s), "names": [], "star": False, "alias": local,
                                          "line": call.start_point[0] + 1, "re": False})

    def add_symbol(self, node, name: str, kind: str, owner: str, exported: bool, span=None, start_node=None, is_stub: bool = False, setter_for: str | None = None) -> str:
        span = span or node
        q = f"{owner}.{name}" if owner else name
        base, n = q, 2
        while q in self.quals:
            q, n = f"{base}~{n}", n + 1
        self.quals.add(q)
        body = node.child_by_field_name("body")
        value = node.child_by_field_name("value")
        fn_node = node
        if body is None and value is not None:  # const f = (…) => { … } or React.memo(forwardRef((…) => { … }))
            fn_node = _unwrap_function_like(value) or value
            body = fn_node.child_by_field_name("body") if fn_node is not None else None
        elif body is None and node.type == "object":
            body = node
        head_end = body.start_byte if body is not None and body.start_byte > node.start_byte else min(node.end_byte, node.start_byte + 200)
        sig = one_line(self.src[span.start_byte: head_end].decode("utf-8", "replace").rstrip(" {=>"))
        s_ln, e_ln = node_span(span, self.lines, start_node=start_node)
        he, ds = ast_header_and_doc(fn_node, body, self.lines, self.lang, s_ln, e_ln)
        entry = {
            "q": q, "n": name, "k": kind, "s": s_ln, "e": e_ln, "he": he,
            "sig": sig, "p": owner or None, "h": body_hash(self.t(span), _COMMENT),
            "doc": self.jsdoc(start_node or span), "x": exported or (owner != "" and not name.startswith("#")),
            **({"ds": ds} if ds else {}),
        }
        if is_stub:
            entry["_stub"] = True
        if setter_for:
            entry["_setter_for"] = setter_for
        self.facts["symbols"].append(entry)
        return q

    def jsdoc(self, node) -> str | None:
        prev = node.prev_named_sibling
        if prev is None and node.parent is not None and node.parent.type == "export_statement":
            prev = node.parent.prev_named_sibling
        if prev is not None and prev.type == "comment" and prev.end_point[0] >= node.start_point[0] - 1:
            raw = self.t(prev)
            if raw.startswith("/**"):
                lines = [l.strip().lstrip("*").strip() for l in raw[3:-2].splitlines()]
                lines = [l for l in lines if l and not l.startswith("@")]
                return one_line(lines[0]) if lines else None
        return None

    # --- references ----------------------------------------------------------------------------
    def string(self, node) -> str:
        if node is None:
            return ""
        frag = next((c for c in node.named_children if c.type == "string_fragment"), None)
        return self.t(frag) if frag is not None else self.t(node).strip("'\"`")

    def callee(self, fn) -> str:
        t = re.sub(r"\s+|\?", "", self.t(fn))
        if _DOTTED.match(t):
            return t
        if fn.type == "member_expression":
            prop = fn.child_by_field_name("property")
            return "?." + (self.t(prop) if prop is not None else "?")
        return "?"

    def ref(self, owner: str, name: str, kind: str, node):
        if name and name != "?":
            self.facts["refs"].append({"f": owner, "n": name, "k": kind, "line": node.start_point[0] + 1})

    def refs(self, node, owner: str):
        if node is None:
            return
        stack = [node]
        while stack:
            n = stack.pop()
            t = n.type
            if t in _SKIP:
                continue
            if t == "call_expression":
                fn = n.child_by_field_name("function")
                args = n.child_by_field_name("arguments")
                if fn is not None and fn.type == "import":  # dynamic import()
                    s = next((a for a in args.named_children if a.type == "string"), None) if args is not None else None
                    if s is not None:
                        self.facts["imports"].append({"m": self.string(s), "names": [], "star": False, "alias": None,
                                                      "line": n.start_point[0] + 1, "re": False})
                    continue
                if fn is not None:
                    name = self.callee(fn)
                    if name == "require" and args is not None:
                        self.require(n, None)
                        continue
                    self.ref(owner, name, "call", n)
                    if not _DOTTED.match(re.sub(r"\s+|\?", "", self.t(fn))):
                        stack.append(fn)
                if args is not None:
                    stack.append(args)
                continue
            if t == "new_expression":
                c = n.child_by_field_name("constructor")
                if c is not None:
                    self.ref(owner, self.callee(c), "new", n)
                a = n.child_by_field_name("arguments")
                if a is not None:
                    stack.append(a)
                continue
            if t in ("jsx_opening_element", "jsx_self_closing_element"):
                nm = n.child_by_field_name("name")
                if nm is not None:
                    tag = self.t(nm)
                    if tag[:1].isupper() or "." in tag:
                        self.ref(owner, tag, "jsx", n)
                for a in n.named_children:
                    if a.type == "jsx_attribute":
                        stack.append(a)
                continue
            if t == "jsx_expression":
                for ch in n.named_children:
                    if ch.type in ("identifier", "member_expression"):
                        self.ref(owner, self.callee(ch), "ref", ch)
                    else:
                        stack.append(ch)
                continue
            if t in ("type_identifier",):
                self.ref(owner, self.t(n), "type", n)
                continue
            if t == "nested_type_identifier":
                self.ref(owner, self.t(n), "type", n)
                continue
            if t in ("arguments", "array", "pair", "return_statement", "shorthand_property_identifier"):
                if t == "shorthand_property_identifier":
                    self.ref(owner, self.t(n), "ref", n)
                    continue
                for ch in n.named_children:
                    if ch.type in ("identifier", "member_expression") and (t != "pair" or ch == n.child_by_field_name("value")):
                        self.ref(owner, self.callee(ch), "ref", ch)
                    else:
                        stack.append(ch)
                continue
            if t == "import_statement":
                self.import_stmt(n)
                continue
            stack.extend(n.named_children)


_HEADER = re.compile(r"\A(?:#![^\n]*\n)?\s*(?:/\*\*?(?P<block>.*?)\*/|(?P<lines>(?://[^\n]*\n\s*)+))", re.S)


def _header_comment(text: str) -> str | None:
    m = _HEADER.match(text)
    if not m:
        return None
    raw = m.group("block") if m.group("block") is not None else m.group("lines")
    for line in raw.splitlines():
        line = line.strip().lstrip("/*").strip()
        if line and not line.startswith(("@", "eslint", "prettier", "Copyright", "SPDX")):
            return one_line(line)
    return None


def _unwrap_function_like(value, depth: int = 0):
    if value is None or depth > 4:
        return None
    if value.type in _FUNC_VALUES or value.type == "class":
        return value
    if value.type in ("parenthesized_expression", "as_expression", "satisfies_expression", "non_null_expression", "type_assertion"):
        for c in value.named_children:
            found = _unwrap_function_like(c, depth + 1)
            if found is not None:
                return found
    if value.type == "call_expression":
        args = value.child_by_field_name("arguments")
        if args is not None:
            for a in args.named_children:
                found = _unwrap_function_like(a, depth + 1)
                if found is not None:
                    return found
    return None


def _is_function_like(value, depth: int = 0) -> bool:
    return _unwrap_function_like(value, depth) is not None
