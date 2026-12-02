"""Comprehensive multi-language tests for minimal symbol unit boundaries (`extract/`):
- `@overload` / TS overload signatures / Rust & C/C++ forward declarations never steal canonical IDs from implementations
- `@decorator` / `#[attribute]` / `export` headers are included in `start`, and `return` / closing tokens are included in `end`
- `@property` + `@x.setter` merge cleanly into a single property unit
- Classic OOP `__init__` (`self.x = ...`) and `constructor` (`this.x = ...`) instance fields are extracted
- Large functions (>45 lines) split substantial named inner functions (>=12 lines) into child minimal units
"""

from __future__ import annotations

import textwrap

import pytest

from code_atlas.extract import extract
from code_atlas.languages import detect


def _extract(path: str, src: str) -> dict:
    clean = textwrap.dedent(src).lstrip("\n")
    info = detect(path)
    return extract(path, info.lang, info.tier, clean)


def _syms_by_q(path: str, src: str) -> dict[str, dict]:
    clean = textwrap.dedent(src).lstrip("\n")
    info = detect(path)
    fx = extract(path, info.lang, info.tier, clean)
    lines = clean.splitlines()
    out = {}
    for s in fx["symbols"]:
        out[s["q"]] = {**s, "_text": "\n".join(lines[s["s"] - 1: s["e"]])}
    return out


def test_python_overloads_decorators_properties_and_init_fields():
    src = """
    from typing import overload

    @overload
    def handoff(agent: str) -> dict:
        ...

    @overload
    def handoff(agent: object, *, strict: bool = True) -> dict:
        \"\"\"Overload doc.\"\"\"
        ...

    @custom_wrap(
        mode="fast"
    )
    def handoff(agent, *, strict: bool = False) -> dict:
        res = {"agent": agent, "strict": strict}
        return res

    class Engine:
        MAX_SLOTS = 8

        def __init__(self, settings):
            self.slot = None
            self.paused: bool = False
            if settings:
                self.scraper = object()

        @property
        def running(self) -> bool:
            return not self.paused

        @running.setter
        def running(self, val: bool) -> None:
            self.paused = not val
    """
    syms = _syms_by_q("src/engine.py", src)
    # 1. Canonical `handoff` points to the real implementation (including @custom_wrap AND `return res`), zero `~2/~3`!
    assert "handoff" in syms
    assert not any(k.startswith("handoff~") for k in syms)
    assert syms["handoff"]["_text"].startswith("@custom_wrap(")
    assert syms["handoff"]["_text"].rstrip().endswith("return res")

    # 2. Classic `self.*` instance fields extracted under `Engine`
    for fname in ("MAX_SLOTS", "slot", "paused", "scraper"):
        assert f"Engine.{fname}" in syms, f"missing Engine.{fname} in {list(syms)}"
        assert syms[f"Engine.{fname}"]["k"] == "field"

    # 3. `@property` + `@running.setter` merged cleanly without `running~2`
    assert "Engine.running" in syms
    assert "Engine.running~2" not in syms
    assert "return not self.paused" in syms["Engine.running"]["_text"]
    assert "self.paused = not val" in syms["Engine.running"]["_text"]


def test_python_large_function_splits_named_inner_function():
    pad = "\n".join(f"    step_{i} = {i}" for i in range(32))
    inner_body = "\n".join(f"        work_{j} = {j}" for j in range(12))
    src = (
        "def as_tool(agent):\n"
        f"{pad}\n"
        "    async def run_agent_tool(ctx, raw_input):\n"
        f"{inner_body}\n"
        "        return raw_input\n"
        "    return Tool(run_agent_tool)\n"
    )
    syms = _syms_by_q("src/agent.py", src)
    assert "as_tool" in syms
    assert "as_tool.run_agent_tool" in syms
    assert syms["as_tool.run_agent_tool"]["p"] == "as_tool"
    assert syms["as_tool"]["_text"].rstrip().endswith("return Tool(run_agent_tool)")
    assert syms["as_tool.run_agent_tool"]["_text"].rstrip().endswith("return raw_input")


def test_typescript_overloads_decorators_and_constructor_fields():
    src = """
    export function parseItem(raw: string): object;
    export function parseItem(raw: Buffer, encoding: string): object;
    export function parseItem(raw: string | Buffer, encoding = "utf8"): object {
      const text = typeof raw === "string" ? raw : raw.toString(encoding);
      return { text };
    }

    @Injectable()
    export class Runner {
      constructor(client: any) {
        this.client = client;
        this.maxTurns = 10;
      }

      run(input: string): string;
      run(input: string[]): string;
      @Trace()
      run(input: string | string[]): string {
        const joined = Array.isArray(input) ? input.join(",") : input;
        return joined;
      }
    }
    """
    syms = _syms_by_q("src/runner.ts", src)
    assert "parseItem" in syms and not any(k.startswith("parseItem~") for k in syms)
    assert "return { text };" in syms["parseItem"]["_text"]

    assert syms["Runner"]["_text"].startswith("@Injectable()")
    assert "Runner.client" in syms and syms["Runner.client"]["k"] == "field"
    assert "Runner.maxTurns" in syms and syms["Runner.maxTurns"]["k"] == "field"

    assert "Runner.run" in syms and not any(k.startswith("Runner.run~") for k in syms)
    assert syms["Runner.run"]["_text"].lstrip().startswith("@Trace()")
    assert "return joined;" in syms["Runner.run"]["_text"]


@pytest.mark.parametrize(
    "path,src,qual,must_start,must_contain_end",
    [
        (
            "src/svc.go",
            """
            package svc

            func Compute(a int, b int) int {
                sum := a + b
                return sum
            }
            """,
            "Compute",
            "func Compute",
            "return sum",
        ),
        (
            "src/lib.rs",
            """
            #[inline]
            pub fn execute(x: i32) -> i32 {
                let y = x + 1;
                return y;
            }
            """,
            "execute",
            "#[inline]",
            "return y;",
        ),
        (
            "src/calc.c",
            """
            static int helper(int x);

            static int helper(int x) {
                int y = x * 2;
                return y;
            }
            """,
            "helper",
            "static int helper(int x) {",
            "return y;",
        ),
        (
            "App.java",
            """
            public class App {
                @Override
                public String format(int v) {
                    String s = Integer.toString(v);
                    return s;
                }
            }
            """,
            "App.format",
            "@Override",
            "return s;",
        ),
        (
            "Program.cs",
            """
            class Service {
                [Obsolete]
                public int Run(int v) {
                    var outVal = v + 1;
                    return outVal;
                }
            }
            """,
            "Service.Run",
            "[Obsolete]",
            "return outVal;",
        ),
        (
            "app/worker.rb",
            """
            class Worker
              def perform(job)
                out = job.to_s
                return out
              end
            end
            """,
            "Worker.perform",
            "def perform",
            "return out",
        ),
        (
            "README.md",
            """
            # Intro

            First line.


            ## Quickstart

            Run `demo`.
            """,
            "Intro",
            "# Intro",
            "Run `demo`.",
        ),
    ],
)
def test_all_tier_languages_include_full_body_and_return(path, src, qual, must_start, must_contain_end):
    syms = _syms_by_q(path, src)
    assert qual in syms, f"{path}: {qual} missing from {list(syms)}"
    assert not any(k.startswith(qual + "~") for k in syms), f"{path}: unexpected ~ duplicate in {list(syms)}"
    txt = syms[qual]["_text"]
    assert txt.lstrip().startswith(must_start), f"{path}: bad start:\n{txt}"
    assert must_contain_end in txt, f"{path}: missing return/end in:\n{txt}"


def test_p0_p1_python_class_if_type_checking_aliased_overload_and_pep695():
    src = """
    from typing import TYPE_CHECKING, overload as ovl

    type Point[T] = tuple[T, T]
    ALPHA, BETA = 1, 2

    class Spider:
        if TYPE_CHECKING:
            parse: object
        else:
            def parse(self, response):
                return [response]

        @ovl  # type: ignore[misc]
        def fetch(self, url: str) -> bytes:
            r\"\"\"Raw docstring inside overload stub.\"\"\"
            ...

        @ovl
        def fetch(self, url: bytes) -> bytes:
            ...

        def fetch(self, url: str | bytes) -> bytes:
            return b"ok"

        @property
        def status(self) -> int:
            return 1

        def between_helper(self) -> int:
            return 99

        @status.setter
        def status(self, v: int) -> None:
            self._s = v
    """
    syms = _syms_by_q("scrapy/spiders/__init__.py", src)
    assert "Point" in syms and syms["Point"]["k"] == "type"
    assert "ALPHA" in syms and "BETA" in syms
    # Scrapy Spider.parse inside `if TYPE_CHECKING: ... else:` is extracted as `method` with `return [response]`!
    assert "Spider.parse" in syms and syms["Spider.parse"]["k"] == "method"
    assert "Spider.parse~2" not in syms
    assert "return [response]" in syms["Spider.parse"]["_text"]
    # Aliased `@ovl # type: ignore` with raw docstring still yields canonical ID to implementation!
    assert "Spider.fetch" in syms and "Spider.fetch~2" not in syms
    assert 'return b"ok"' in syms["Spider.fetch"]["_text"]
    # Non-adjacent setter must NOT swallow `between_helper`!
    assert "Spider.between_helper" in syms
    assert syms["Spider.status"]["e"] < syms["Spider.between_helper"]["s"]


def test_p0_tier2_first_line_function_never_swallows_to_eof():
    rb_src = """
    def greet(name)
      msg = "hi #{name}"
      return msg
    end

    puts greet("world")
    TRAILING = 42
    """
    syms = _syms_by_q("script.rb", rb_src)
    assert "greet" in syms
    assert "TRAILING = 42" not in syms["greet"]["_text"]
    assert syms["greet"]["_text"].rstrip().endswith("end")


def test_p0_static_multi_arg_overloads_go_generics_rust_macros_and_cpp_templates():
    # 1. Java interface: 1-arg abstract + 2-arg default method are BOTH kept!
    java_syms = _syms_by_q(
        "Repo.java",
        """
        public interface Repo {
            String find(String id);
            default String find(String id, boolean lock) {
                return id;
            }
        }
        """,
    )
    assert "Repo.find" in java_syms and "Repo.find~2" in java_syms

    # 2. Go 1.18+ generics: `func (s *Service[T]) Run()` attaches to `Service`!
    go_syms = _syms_by_q(
        "service.go",
        """
        package app

        type Service[T any] struct {
            item T
        }

        func (s *Service[T]) Run() T {
            return s.item
        }
        """,
    )
    assert "Service.Run" in go_syms
    assert go_syms["Service.Run"]["p"] == "Service"
    assert "return s.item" in go_syms["Service.Run"]["_text"]

    # 3. Rust: `#[derive]\n/// Doc\npub struct` includes `#[derive]`, and `macro_rules!` is kept!
    rs_syms = _syms_by_q(
        "src/lib.rs",
        """
        #[derive(Debug, Clone)]
        /// Documented struct.
        pub struct Config {
            pub port: u16,
        }

        macro_rules! make_err {
            ($x:expr) => { Err($x) };
        }
        """,
    )
    assert rs_syms["Config"]["_text"].startswith("#[derive(Debug, Clone)]")
    assert "make_err" in rs_syms and "Err($x)" in rs_syms["make_err"]["_text"]

    # 4. C++: `= default`, multi-arg overload in class, `Map<std::pair<K, V>>::put`, nested `template`, tagged `typedef struct`!
    cpp_syms = _syms_by_q(
        "include/map.hpp",
        """
        typedef struct Node {
            int val;
        } Node_t;

        class OrderSvc {
        public:
            OrderSvc() = default;
            void place(int id);
            void place(int id, bool urgent) {
                return;
            }
        };

        template <typename K, typename V>
        template <typename U>
        int Map<std::pair<K, V>>::put(U item) {
            return 1;
        }
        """,
    )
    assert "Node_t.val" in cpp_syms
    assert "OrderSvc.OrderSvc" in cpp_syms
    assert "OrderSvc.place" in cpp_syms and "OrderSvc.place~2" in cpp_syms
    assert "Map.put" in cpp_syms
    assert cpp_syms["Map.put"]["_text"].startswith("template <typename K, typename V>")
    assert "return 1;" in cpp_syms["Map.put"]["_text"]


def test_p0_vue_tsx_options_api_nested_hoc_and_js_accessors():
    vue_tsx = """
    <script lang="tsx">
    import { memo, forwardRef } from "react";

    export const FancyBtn = memo(forwardRef((props: any, ref: any) => {
      return <button ref={ref}>{props.label}</button>;
    }));

    export class Box {
      get size(): number { return this._s; }
      set size(v: number) { this._s = v; }
    }
    </script>
    """
    v_syms = _syms_by_q("src/Btn.vue", vue_tsx)
    assert "FancyBtn" in v_syms and v_syms["FancyBtn"]["k"] == "function"
    assert "return <button" in v_syms["FancyBtn"]["_text"]
    assert "Box.size" in v_syms and "Box.size~2" not in v_syms

    vue_opt = """
    <script>
    export default defineComponent({
      name: "CartPanel",
      computed: {
        total() {
          return this.items.length;
        }
      },
      methods: {
        checkout() {
          return true;
        }
      }
    });
    </script>
    """
    opt_syms = _syms_by_q("src/CartPanel.vue", vue_opt)
    assert "CartPanel" in opt_syms
    assert "CartPanel.total" in opt_syms and "return this.items.length;" in opt_syms["CartPanel.total"]["_text"]
    assert "CartPanel.checkout" in opt_syms and "return true;" in opt_syms["CartPanel.checkout"]["_text"]


def test_p1_outline_nested_markdown_json_ast_sql_dollar_and_file_names():
    assert detect("Dockerfile.prod").lang == "dockerfile"
    assert detect("GNUmakefile").lang == "makefile"
    assert detect("build/rules.mk").lang == "makefile"

    md_syms = _syms_by_q(
        "GUIDE.md",
        """
        # Real Title

        ````markdown
        ```bash
        # Not A Heading
        ```
        ````

        ## Real Section
        Body line.
        """,
    )
    assert "Real Title" in md_syms
    assert "Real Title/Real Section" in md_syms
    assert not any("Not A Heading" in k for k in md_syms)

    json_syms = _syms_by_q(
        "package.json",
        """
        {
          "meta": {
            "scripts": { "fake": "nope" }
          },
          "scripts": {
            "build": "vite build"
          }
        }
        """,
    )
    assert "scripts/build" in json_syms
    assert "scripts/fake" not in json_syms
    # Last key `scripts` must NOT swallow the root closing `}`!
    assert json_syms["scripts"]["_text"].rstrip().endswith("}")
    assert not json_syms["scripts"]["_text"].rstrip().endswith("}\n}")

    sql_syms = _syms_by_q(
        "migrations.sql",
        """
        CREATE OR REPLACE FUNCTION calc_total(uid INT) RETURNS INT AS $$
        BEGIN
            CREATE TEMP TABLE tmp_calc (v INT);
            RETURN 42;
        END;
        $$ LANGUAGE plpgsql;
        """,
    )
    assert "calc_total" in sql_syms
    assert "tmp_calc" not in sql_syms
    assert "RETURN 42;" in sql_syms["calc_total"]["_text"]


def test_p0_symbol_ast_spans_body_start_and_raw_docstring():
    from code_atlas.extract.python import extract_python
    from code_atlas.module_scope import symbol_ast_spans

    py_src = textwrap.dedent("""
    class Service:
        @property
        def status(
            self,
        ) -> int:  # type: ignore
            r\"\"\"Summary line.

            Details 1
            Details 2
            Details 3
            Details 4
            Details 5
            \"\"\"
            return 200
    """).lstrip("\n")
    fx = extract_python(py_src)
    by_q = {s["q"]: s for s in fx["symbols"]}
    assert by_q["Service.status"]["he"] == 5
    assert by_q["Service.status"]["ds"] == [7, 13]
    syms = [{"id": f"svc.py#{s['q']}", "name": s["n"], "kind": s["k"], "start": s["s"], "end": s["e"]} for s in fx["symbols"]]
    meta = symbol_ast_spans(py_src, "python", syms)
    st_meta = meta["svc.py#Service.status"]
    assert st_meta["body_start"] == 6
    assert st_meta["doc_span"] == [7, 13]


def test_iron_law_1_syntax_error_precheck_across_languages(tmp_path):
    from code_atlas.scan import scan

    bad_py = _extract("broken.py", "def broken(a, b\n    return a + b\n")
    assert bad_py.get("syntax_errors"), f"expected syntax_errors on broken.py, got {bad_py}"
    assert bad_py["syntax_errors"][0]["line"] >= 1

    bad_vue = _extract(
        "Comp.vue",
        "<template><div/></template>\n<script lang=\"ts\">\nexport function broken( {\n  return 1;\n}\n</script>\n",
    )
    assert bad_vue.get("syntax_errors")
    assert bad_vue["syntax_errors"][0]["line"] >= 3

    bad_rs = _extract("lib.rs", "pub fn broken(x: i32 {\n    x + 1\n}\n")
    assert bad_rs.get("syntax_errors")

    bad_json = _extract("cfg.json", '{\n  "name": "demo",\n  "items": [1, 2\n}\n')
    assert bad_json.get("syntax_errors")

    # End-to-end `codeatlas scan` surfaces syntax_errors on both initial and incremental scans!
    (tmp_path / "good.py").write_text("def ok():\n    return 1\n", encoding="utf-8")
    (tmp_path / "bad.py").write_text("def oops(x:\n    return x\n", encoding="utf-8")
    rep1 = scan(tmp_path, full=True)
    assert len(rep1.syntax_errors) == 1
    assert rep1.syntax_errors[0]["path"] == "bad.py"
    rep2 = scan(tmp_path, full=False)
    assert len(rep2.syntax_errors) == 1
    assert rep2.syntax_errors[0]["path"] == "bad.py"
    assert rep2.span_violations == []


def test_iron_law_2_ast_header_end_across_rust_csharp_sfc_and_tier2():
    # Rust `#[attr]` + doc comment + multi-line signature: `s = 1`, `he = 5`, `e = 7`!
    rs = _syms_by_q(
        "handler.rs",
        """
        #[tracing::instrument]
        /// Handles request.
        pub fn handle(
            req: Request,
        ) -> Response {
            Response::new()
        }
        """,
    )
    assert rs["handle"]["s"] == 1
    assert rs["handle"]["he"] == 5
    assert rs["handle"]["e"] == 7

    # C# Allman style (`{` alone on next line): `he` keeps `[HttpGet]` + `public User Get(int id)` and folds `{ ... }`!
    cs = _syms_by_q(
        "UsersController.cs",
        """
        public class UsersController
        {
            [HttpGet]
            public User Get(int id)
            {
                return Find(id);
            }
        }
        """,
    )
    assert cs["UsersController.Get"]["s"] == 3
    assert cs["UsersController.Get"]["he"] == 4
    assert cs["UsersController.Get"]["e"] == 7

    # Vue TSX with `memo(forwardRef(...))`: shifted `he` points right to `) => {` line!
    vue = _syms_by_q(
        "Card.vue",
        """
        <template><slot/></template>
        <script lang="tsx">
        export const Card = memo(forwardRef((
          props: Props,
          ref: Ref,
        ) => {
          return <section ref={ref}>{props.title}</section>;
        }));
        </script>
        """,
    )
    assert vue["Card"]["s"] == 3
    assert vue["Card"]["he"] == 6
    assert vue["Card"]["e"] == 8


def test_iron_law_3_span_invariants_detect_bad_spans_and_pass_real_repo():
    from pathlib import Path
    from code_atlas.discover import discover
    from code_atlas.extract import check_span_invariants

    # 1. Containment violation caught immediately
    v_contain = check_span_invariants(
        {"symbols": [
            {"q": "Cls", "n": "Cls", "k": "class", "s": 1, "e": 5, "he": 1, "p": None},
            {"q": "Cls.m", "n": "m", "k": "method", "s": 3, "e": 7, "he": 3, "p": "Cls"},
        ]},
        total_lines=10,
        lang="python",
    )
    assert any("escapes lexical parent" in x for x in v_contain)

    # 2. Sibling overlap caught immediately
    v_sib = check_span_invariants(
        {"symbols": [
            {"q": "a", "n": "a", "k": "function", "s": 1, "e": 6, "he": 1, "p": None},
            {"q": "b", "n": "b", "k": "function", "s": 5, "e": 10, "he": 5, "p": None},
        ]},
        total_lines=12,
        lang="python",
    )
    assert any("sibling overlap" in x for x in v_sib)

    # 3. Partial crossing caught immediately
    v_cross = check_span_invariants(
        {"symbols": [
            {"q": "A", "n": "A", "k": "class", "s": 2, "e": 8, "he": 2, "p": None},
            {"q": "B", "n": "B", "k": "function", "s": 6, "e": 12, "he": 6, "p": None},
        ]},
        total_lines=15,
        lang="typescript",
    )
    assert any("partial crossing" in x for x in v_cross)

    # 4. Run full extraction + Span Invariant verification across the entire code-atlas codebase itself!
    repo_root = Path(__file__).resolve().parents[1]
    checked_files = 0
    for entry in discover(repo_root, {}):
        if not entry.parse:
            continue
        raw = (repo_root / entry.path).read_bytes()
        text = raw.decode("utf-8", "replace")
        fx = extract(entry.path, entry.lang, entry.tier, text)
        if fx.get("syntax_errors"):
            continue
        viol = check_span_invariants(fx, len(text.splitlines()), lang=entry.lang)
        assert not viol, f"Span invariant violation in {entry.path}: {viol}"
        checked_files += 1
    assert checked_files >= 40
