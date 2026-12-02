"""Tier-1 Python extractor: classes, functions, methods, module/class fields, imports and calls."""

from __future__ import annotations

import re

from . import ast_header_and_doc, body_hash, collect_syntax_errors, empty_facts, finalize_symbols, node_span, one_line
from .ts import parser_for, text_of

_DOTTED = re.compile(r"^[A-Za-z_][\w.]*$")
_COMMENT = r"#[^\n]*"
_SKIP = {"string", "comment", "concatenated_string"}
# Bare names inside these are values being passed around (callbacks, registries), worth a "ref".
_VALUE_HOLDERS = {"argument_list", "keyword_argument", "list", "tuple", "dictionary", "pair", "return_statement",
                  "default_parameter", "typed_default_parameter", "set"}
_KEYED = {"keyword_argument", "default_parameter", "typed_default_parameter", "pair"}


def _is_docstring_stmt(ch) -> bool:
    if ch.type == "string":
        return True
    return ch.type == "expression_statement" and len(ch.named_children) == 1 and ch.named_children[0].type == "string"


def _is_ellipsis_body(body, src: bytes) -> bool:
    if body is None:
        return True
    stmts = [ch for ch in body.named_children if ch.type != "comment" and not _is_docstring_stmt(ch)]
    if not stmts:
        return True
    if len(stmts) == 1:
        s_txt = text_of(stmts[0], src).split("#", 1)[0].strip()
        if s_txt == "..." or stmts[0].type == "ellipsis":
            return True
    return False


def _is_type_checking_cond(cond_text: str) -> bool:
    t = cond_text.strip()
    return t in ("TYPE_CHECKING", "typing.TYPE_CHECKING", "t.TYPE_CHECKING") or (
        t.endswith(".TYPE_CHECKING") and "not " not in t and "or " not in t
    )


def extract_python(text: str) -> dict:
    src = text.encode("utf-8", "surrogatepass")
    lines = text.splitlines()
    tree = parser_for("python").parse(src)
    w = _Walker(src, lines)
    errs = collect_syntax_errors(tree)
    if errs:
        w.facts["syntax_errors"] = errs
    w.block(tree.root_node, "", None)
    w.facts["doc"] = w.docstring(tree.root_node)
    if w.syspath:
        w.facts["syspath"] = sorted(set(w.syspath))
    return finalize_symbols(w.facts, lang="python")


class _Walker:
    def __init__(self, src: bytes, lines: list[str] | None = None):
        self.src = src
        self.lines = lines
        self.facts = empty_facts()
        self.quals: set[str] = set()
        self.values: dict[str, str] = {}   # module-level NAME = <expression text>, for sys.path evaluation
        self.syspath: list[str] = []
        self.symbol_node: dict = {}
        self.init_fields: dict[str, list[tuple[str, object]]] = {}
        self.overload_names: set[str] = {"overload"}

    # --- definitions -------------------------------------------------------------------------
    def block(self, node, owner: str, cls: str | None, in_tc: bool = False):
        """Statements of a module, class body or a module/class-level if/try/with block."""
        for ch in node.named_children:
            t = ch.type
            if t == "decorated_definition":
                inner = ch.child_by_field_name("definition")
                decs = [
                    text_of(d, self.src).split("#", 1)[0].lstrip("@").strip().split("(", 1)[0].strip()
                    for d in ch.named_children if d.type == "decorator"
                ]
                is_overload = in_tc or any(dt in self.overload_names or dt.endswith(".overload") for dt in decs)
                setter_prop = None
                if cls:
                    for dt in decs:
                        m = re.match(r"^([A-Za-z_]\w*)\.(?:setter|deleter)$", dt)
                        if m:
                            setter_prop = f"{owner}.{m.group(1)}" if owner else m.group(1)
                            break
                q = self.define(inner, owner, cls, outer=ch, is_overload=is_overload, setter_prop=setter_prop) if inner is not None else owner
                for d in ch.named_children:
                    if d.type == "decorator":
                        self.refs(d, q, decorator=True)
            elif t in ("class_definition", "function_definition"):
                self.define(ch, owner, cls, is_overload=in_tc)
            elif t == "type_alias_statement":
                self.type_alias(ch, owner, in_tc=in_tc)
            elif t in ("import_statement", "import_from_statement", "future_import_statement"):
                self.imports(ch)
            elif t in ("expression_statement", "assignment"):
                self.assignment(ch, owner, cls, in_tc=in_tc)
            elif t == "if_statement":
                cond = ch.child_by_field_name("condition")
                ctext = text_of(cond, self.src) if cond is not None else ""
                if not cls and "__name__" in ctext and "__main__" in ctext:
                    self.facts["entry"] = True
                    self.refs(ch, owner)
                elif _is_type_checking_cond(ctext):
                    for sub in ch.named_children:
                        if sub.type == "block":
                            self.block(sub, owner, cls, in_tc=True)
                        elif sub.type in ("elif_clause", "else_clause"):
                            self.compound(sub, owner, cls, in_tc=in_tc)
                        else:
                            self.refs(sub, owner)
                else:
                    self.compound(ch, owner, cls, in_tc=in_tc)
            elif t in ("try_statement", "with_statement"):
                self.compound(ch, owner, cls, in_tc=in_tc)
            else:
                self.refs(ch, owner)

    def compound(self, node, owner: str, cls: str | None, in_tc: bool = False):
        """Module- or class-level if/try/with: definitions inside still belong to the enclosing scope."""
        for sub in node.named_children:
            if sub.type == "block":
                self.block(sub, owner, cls, in_tc=in_tc)
            elif sub.type in ("elif_clause", "else_clause", "except_clause", "finally_clause"):
                self.compound(sub, owner, cls, in_tc=in_tc)
            else:
                self.refs(sub, owner)

    def type_alias(self, node, owner: str, in_tc: bool = False):
        """PEP 695 `type Name[T] = ...`."""
        name_node = node.child_by_field_name("name") or next((c for c in node.named_children if c.type in ("type", "identifier")), None)
        if name_node is not None and name_node.type == "type":
            idn = next((c for c in name_node.named_children if c.type in ("identifier", "generic_type")), None)
            if idn is not None and idn.type == "generic_type":
                idn = next((c for c in idn.named_children if c.type == "identifier"), idn)
            name_node = idn or name_node
        name = text_of(name_node, self.src).split("[", 1)[0].strip() if name_node is not None else None
        if not name:
            self.refs(node, owner)
            return
        q = self.unique(f"{owner}.{name}" if owner else name)
        s_ln, e_ln = node_span(node, self.lines)
        entry = {
            "q": q, "n": name, "k": "type", "s": s_ln, "e": e_ln,
            "sig": one_line(text_of(node, self.src), 120), "p": owner or None,
            "h": body_hash(text_of(node, self.src), _COMMENT), "doc": None, "x": not name.startswith("_"),
        }
        if in_tc:
            entry["_stub"] = True
        self.facts["symbols"].append(entry)
        self.refs(node, q)

    def _collect_self_fields(self, body, cls_q: str):
        """Extract `self.x = ...` / `self.x: T = ...` inside `__init__` for classic Python classes."""
        seen = {name for name, _ in self.init_fields.get(cls_q, [])}
        bucket = self.init_fields.setdefault(cls_q, [])

        def scan_stmts(container):
            for st in container.named_children:
                if st.type in ("function_definition", "class_definition", "decorated_definition"):
                    continue
                a = st if st.type == "assignment" else (
                    st.named_children[0] if st.type == "expression_statement" and st.named_children else None
                )
                if a is not None and a.type == "assignment":
                    left = a.child_by_field_name("left")
                    if left is not None and left.type == "attribute":
                        obj = left.child_by_field_name("object")
                        attr = left.child_by_field_name("attribute")
                        if obj is not None and attr is not None and text_of(obj, self.src) == "self":
                            fname = text_of(attr, self.src)
                            if fname and fname not in seen:
                                seen.add(fname)
                                bucket.append((fname, st))
                elif st.type in ("if_statement", "elif_clause", "else_clause", "try_statement", "except_clause", "finally_clause", "with_statement", "block"):
                    scan_stmts(st)

        scan_stmts(body)

    def define(self, node, owner: str, cls: str | None, outer=None, is_overload: bool = False, setter_prop: str | None = None) -> str:
        name_node = node.child_by_field_name("name")
        name = text_of(name_node, self.src) if name_node is not None else "?"
        q = self.unique(f"{owner}.{name}" if owner else name)
        self.symbol_node[q] = node
        body = node.child_by_field_name("body")
        start = node.start_byte
        sig = self.src[start: body.start_byte if body is not None else node.end_byte].decode("utf-8", "replace")
        sig = one_line(sig.rstrip().rstrip(":"))
        is_class = node.type == "class_definition"
        kind = "class" if is_class else ("method" if cls else "function")
        s_ln, e_ln = node_span(outer or node, self.lines)
        he, ds = ast_header_and_doc(node, body, self.lines, "python", s_ln, e_ln)
        is_stub = bool(is_overload or (not is_class and _is_ellipsis_body(body, self.src)))
        sym_entry = {
            "q": q, "n": name, "k": kind, "s": s_ln, "e": e_ln, "he": he,
            "sig": sig, "p": owner or None, "h": body_hash(text_of(outer or node, self.src), _COMMENT),
            "doc": self.docstring(body), "x": not name.startswith("_"),
            **({"ds": ds} if ds else {}),
        }
        if is_stub:
            sym_entry["_stub"] = True
        if setter_prop:
            sym_entry["_setter_for"] = setter_prop
        self.facts["symbols"].append(sym_entry)
        if is_class:
            sup = node.child_by_field_name("superclasses")
            if sup is not None:
                for a in sup.named_children:
                    if a.type in ("identifier", "attribute"):
                        self.add_ref(q, self.callee(a), "inherit", a)
                    elif a.type == "keyword_argument":
                        self.refs(a, q)
            if body is not None:
                self.block(body, q, q)
            declared = {s["n"] for s in self.facts["symbols"] if s["p"] == q}
            for fname, fstmt in self.init_fields.get(q, []):
                if fname not in declared:
                    declared.add(fname)
                    fs, fe = node_span(fstmt, self.lines)
                    fq = self.unique(f"{q}.{fname}")
                    self.facts["symbols"].append({
                        "q": fq, "n": fname, "k": "field", "s": fs, "e": fe,
                        "sig": one_line(text_of(fstmt, self.src), 120), "p": q,
                        "h": body_hash(text_of(fstmt, self.src), _COMMENT), "doc": None, "x": not fname.startswith("_"),
                    })
        else:
            if cls and name == "__init__" and body is not None:
                self._collect_self_fields(body, cls)
            for f in ("parameters", "return_type"):
                part = node.child_by_field_name(f)
                if part is not None:
                    self.refs(part, q)
            if body is not None:
                if (e_ln - s_ln + 1) >= 45:
                    self._walk_large_fn_body(body, q)
                else:
                    self.refs(body, q)
        return q

    def _walk_large_fn_body(self, container, owner_q: str):
        for ch in container.named_children:
            inner_fn = None
            outer_ch = None
            if ch.type == "function_definition":
                inner_fn = ch
            elif ch.type == "decorated_definition":
                dfn = ch.child_by_field_name("definition")
                if dfn is not None and dfn.type == "function_definition":
                    inner_fn = dfn
                    outer_ch = ch
            if inner_fn is not None:
                is_s, is_e = node_span(outer_ch or inner_fn, self.lines)
                if (is_e - is_s + 1) >= 12:
                    iq = self.define(inner_fn, owner_q, None, outer=outer_ch)
                    if outer_ch is not None:
                        for d in outer_ch.named_children:
                            if d.type == "decorator":
                                self.refs(d, iq, decorator=True)
                    continue
            if ch.type in ("if_statement", "elif_clause", "else_clause", "try_statement", "except_clause", "finally_clause", "with_statement", "block"):
                self._walk_large_fn_body(ch, owner_q)
            else:
                self.refs(ch, owner_q)

    def assignment(self, stmt, owner: str, cls: str | None, in_tc: bool = False):
        a = stmt if stmt.type == "assignment" else (stmt.named_children[0] if stmt.named_children else None)
        if a is None or a.type != "assignment":
            self.refs(stmt, owner)
            return
        left = a.child_by_field_name("left")
        id_nodes = []
        if left is not None and left.type == "identifier":
            id_nodes = [left]
        elif left is not None and left.type in ("pattern_list", "tuple_pattern"):
            id_nodes = [c for c in left.named_children if c.type == "identifier"]
        if id_nodes:
            right = a.child_by_field_name("right")
            s_ln, e_ln = node_span(stmt, self.lines)
            first_q = None
            for idn in id_nodes:
                name = text_of(idn, self.src)
                if name == "__all__":
                    continue
                if right is not None and owner == "" and len(id_nodes) == 1:
                    self.values[name] = text_of(right, self.src)
                kind = "field" if cls else ("constant" if name.isupper() else "variable")
                q = self.unique(f"{owner}.{name}" if owner else name)
                if first_q is None:
                    first_q = q
                entry = {
                    "q": q, "n": name, "k": kind, "s": s_ln, "e": e_ln,
                    "sig": one_line(text_of(stmt, self.src), 120), "p": owner or None,
                    "h": body_hash(text_of(stmt, self.src), _COMMENT), "doc": None, "x": not name.startswith("_"),
                }
                if in_tc:
                    entry["_stub"] = True
                self.facts["symbols"].append(entry)
            if first_q:
                for f in ("type", "right"):
                    part = a.child_by_field_name(f)
                    if part is not None:
                        self.refs(part, first_q)
        else:
            self.refs(stmt, owner)

    def docstring(self, body) -> str | None:
        if body is None or not body.named_children:
            return None
        first = next((c for c in body.named_children if c.type != "comment"), None)
        if first is None:
            return None
        if first.type == "expression_statement" and first.named_children:
            first = first.named_children[0]
        if first.type == "string":
            raw = text_of(first, self.src).lstrip("rRbBuUfF").strip("'\"").strip()
            return one_line(raw.splitlines()[0] if raw else None)
        return None

    def eval_path(self, expr: str) -> str | None:
        """Best-effort static value of a sys.path entry built from __file__, as a path relative to this file's dir.

        Handles Path(__file__).resolve().parent / "a" / "b", os.path.join(os.path.dirname(__file__), "..", "x"),
        and one level of module-level names (PROJECT_ROOT = Path(__file__).parent)."""
        for _ in range(3):
            names = re.findall(r"\b([A-Za-z_]\w*)\b", expr)
            subs = [n for n in names if n in self.values and n not in ("Path", "os", "sys", "str")]
            if not subs:
                break
            for n in subs:
                # a function replacement keeps backslashes in the source text literal (r"..\lib")
                expr = re.sub(rf"\b{re.escape(n)}\b", lambda _m, v=self.values[n]: "(" + v + ")", expr)
        if "__file__" not in expr:
            return None
        ups = expr.count(".parent") + expr.count("dirname(")
        parts = [p for p in re.findall(r"[\"']([^\"']+)[\"']", expr) if p not in ("__file__",)]
        segs = [".."] * max(0, ups - 1) + [seg for p in parts for seg in p.replace("\\", "/").split("/") if seg and seg != "."]
        return "/".join(segs) or "."

    def unique(self, q: str) -> str:
        base, n = q, 2
        while q in self.quals:
            q, n = f"{base}~{n}", n + 1
        self.quals.add(q)
        return q

    # --- imports -------------------------------------------------------------------------------
    def imports(self, node):
        line = node.start_point[0] + 1
        if node.type == "import_statement":
            for n in node.children_by_field_name("name"):
                if n.type == "aliased_import":
                    mod = text_of(n.child_by_field_name("name"), self.src)
                    self.facts["imports"].append({"m": mod, "names": [], "star": False,
                                                  "alias": text_of(n.child_by_field_name("alias"), self.src),
                                                  "line": line, "re": False})
                else:
                    mod = text_of(n, self.src)
                    self.facts["imports"].append({"m": mod, "names": [], "star": False, "alias": mod,
                                                  "line": line, "re": False})
            return
        if node.type == "future_import_statement":
            return
        mod_node = node.child_by_field_name("module_name")
        mod = text_of(mod_node, self.src).replace(" ", "") if mod_node is not None else ""
        names, star = [], False
        for ch in node.named_children:
            if ch.type == "wildcard_import":
                star = True
        for n in node.children_by_field_name("name"):
            if n.type == "aliased_import":
                orig = text_of(n.child_by_field_name("name"), self.src)
                al = text_of(n.child_by_field_name("alias"), self.src)
                names.append([orig, al])
                if orig == "overload" and mod in ("typing", "typing_extensions"):
                    self.overload_names.add(al)
            else:
                t = text_of(n, self.src)
                names.append([t, t])
        self.facts["imports"].append({"m": mod, "names": names, "star": star, "alias": None, "line": line, "re": False})

    # --- references ----------------------------------------------------------------------------
    def callee(self, fn) -> str:
        t = text_of(fn, self.src).replace(" ", "").replace("\n", "")
        if _DOTTED.match(t):
            return t
        if fn.type == "attribute":
            attr = fn.child_by_field_name("attribute")
            obj = fn.child_by_field_name("object")
            a = text_of(attr, self.src) if attr is not None else "?"
            if obj is not None and obj.type == "call" and text_of(obj, self.src).startswith("super("):
                return "super." + a
            return "?." + a
        return "?"

    def add_ref(self, owner: str, name: str, kind: str, node):
        if name and name != "?":
            self.facts["refs"].append({"f": owner, "n": name, "k": kind, "line": node.start_point[0] + 1})

    def refs(self, node, owner: str, decorator: bool = False):
        if node is None:
            return
        stack = [node]
        while stack:
            n = stack.pop()
            t = n.type
            if t in _SKIP:
                continue
            if t == "call":
                fn = n.child_by_field_name("function")
                if fn is not None and text_of(fn, self.src) in ("sys.path.insert", "sys.path.append"):
                    args = n.child_by_field_name("arguments")
                    if args is not None and args.named_children:
                        if owner:  # local names (pkg_root = ROOT / "x") used inside a function
                            for a in _descend(self.symbol_node.get(owner, node), ("assignment",)):
                                left, right = a.child_by_field_name("left"), a.child_by_field_name("right")
                                if left is not None and left.type == "identifier" and right is not None:
                                    self.values.setdefault(text_of(left, self.src), text_of(right, self.src))
                        try:  # a heuristic must never cost the file its facts
                            rel = self.eval_path(text_of(args.named_children[-1], self.src))
                        except Exception:
                            rel = None
                        if rel is not None:
                            self.syspath.append(rel)
                if fn is not None:
                    self.add_ref(owner, self.callee(fn), "decorator" if decorator else "call", n)
                    if fn.type not in ("identifier", "attribute") or not _DOTTED.match(text_of(fn, self.src).replace(" ", "")):
                        stack.append(fn)
                args = n.child_by_field_name("arguments")
                if args is not None:
                    stack.append(args)
                continue
            if t in ("import_statement", "import_from_statement"):
                self.imports(n)
                continue
            if t == "decorator" or (decorator and t in ("identifier", "attribute") and n.parent is not None and n.parent.type == "decorator"):
                inner = n.named_children[0] if t == "decorator" and n.named_children else n
                if inner.type in ("identifier", "attribute"):
                    self.add_ref(owner, self.callee(inner), "decorator", inner)
                    continue
                stack.append(inner)
                continue
            if t == "type":
                for idn in _descend(n, ("identifier", "attribute")):
                    self.add_ref(owner, self.callee(idn), "type", idn)
                continue
            if t in _VALUE_HOLDERS:
                for ch in n.named_children:
                    if ch.type in ("identifier", "attribute") and (t not in _KEYED or ch == n.child_by_field_name("value")):
                        self.add_ref(owner, self.callee(ch), "ref", ch)
                    else:
                        stack.append(ch)
                continue
            stack.extend(n.named_children)


def _descend(node, types):
    out, stack = [], [node]
    while stack:
        n = stack.pop()
        if n.type in types:
            out.append(n)
        else:
            stack.extend(n.named_children)
    return out
