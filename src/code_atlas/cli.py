"""Command line: every command prints JSON so agents can parse it; humans can pipe through `jq`."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import typer

app = typer.Typer(add_completion=False, no_args_is_help=True,
                  help="Code Atlas — a zoomable map of a code repository.")

RepoOpt = typer.Option(Path("."), "--repo", "-r", help="Repository root (default: current directory).")


def emit(obj) -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(obj, ensure_ascii=False, indent=2, default=str))


def _check_run(run: str | None) -> None:
    """Refuse a run id that cannot be a snapshot file name before any command writes one."""
    if run is not None:
        from .semantic.changeset import run_id_error
        if err := run_id_error(run):
            emit({"ok": False, "errors": [err]})
            raise typer.Exit(1)


@app.command()
def scan(repo: Path = RepoOpt,
         full: bool = typer.Option(False, help="Ignore the parse cache and re-parse every file."),
         workers: int = typer.Option(None, help="Parser processes (default: CPU count)."),
         scip: list[Path] = typer.Option(None, "--scip", help="SCIP index file(s) with precise references; "
                                         "remembered for later scans.")):
    """Scan the repository and (re)build the structure index."""
    from .scan import scan as run_scan
    rep = run_scan(repo, full=full, workers=workers, scip=scip or None)
    emit({
        "ok": True,
        **rep.__dict__,
        "failed": rep.failed[:20],
        "failed_count": len(rep.failed),
        "syntax_errors": rep.syntax_errors[:30],
        "syntax_error_count": len(rep.syntax_errors),
        "span_violations": rep.span_violations[:30],
        "span_violation_count": len(rep.span_violations),
    })


@app.command()
def status(repo: Path = RepoOpt):
    """Size of the map, language coverage and how much of the code resolved into edges."""
    from .query import status as q
    from .semantic.context import semantic_status
    out = q(repo.resolve())
    out["semantic"] = semantic_status(repo.resolve())
    emit(out)


@app.command()
def show(target: str, repo: Path = RepoOpt,
         code: bool = typer.Option(False, help="Include the source text."),
         limit: int = typer.Option(40, help="Max neighbours per direction.")):
    """Details of a file or symbol (id `path` or `path#Qual.name`, or a bare name to search)."""
    from .query import show as q
    emit(q(repo.resolve(), target, code=code, limit=limit))


@app.command()
def path(src: str, dst: str, repo: Path = RepoOpt,
         hops: int = typer.Option(6, help="Maximum number of hops.")):
    """The shortest call path from one file/symbol to another (what a tour step needs)."""
    from .graphdata import load_index
    from .semantic.tours import PathFinder
    idx = load_index(repo.resolve())
    a, b = idx.canonical(src), idx.canonical(dst)
    missing = [x for x in (a, b) if not idx.exists(x)]
    if missing:
        emit({"ok": False, "error": f"not in the index: {', '.join(missing)}"})
        raise typer.Exit(1)
    chain = PathFinder(idx).path(a, b, hops)
    emit({"ok": chain is not None, "path": chain,
          **({} if chain else {"hint": "no structural path; if they are linked over HTTP, a queue, files…, record a "
                                        "relation and use it as the step's via_relation"})})


@app.command()
def tours(repo: Path = RepoOpt):
    """The guided tours: each step's text, the explainer card hung on it, and whether a link is broken."""
    from .graphdata import load_index
    from .semantic import store
    from .semantic.explainers import load_cards
    from .semantic.tours import tour_status
    from .site import linted_cards
    idx = load_index(repo.resolve())
    sem = store.load(repo.resolve())
    all_cards = load_cards(repo.resolve())
    cards = linted_cards(repo.resolve(), all_cards)
    status = tour_status(idx, sem, cards)
    per_file: dict[str, int] = {}
    for s in idx.symbols.values():
        per_file[s["path"]] = per_file.get(s["path"], 0) + 1
    out = []
    for tid in sorted(sem.tours):
        t = sem.tours[tid]
        st = status.get(tid, {})
        states = st.get("steps") or []
        out.append({"id": tid, **({"mode": t["mode"]} if t.get("mode") else {}),
                    "title": t.get("title"), "summary": t.get("summary"),
                    **({"state": st["state"]} if st.get("state") else {}),
                    "steps": [{"at": s.get("at"), "text": s.get("text"),
                               **({"kind": "region"} if (s.get("at") or "").startswith("region:")
                                  else {"kind": "symbol"} if "#" in (s.get("at") or "")
                                  else {"kind": "file", "symbols": per_file.get(s.get("at"), 0)}),
                               **({"card": s["card"], "card_ok": s["card"] in cards} if s.get("card") else {}),
                               **({"state": states[i]} if i < len(states) and states[i] else {})}
                              for i, s in enumerate(t.get("steps") or [])]})
    emit({"ok": True, "tours": out, "cards": sorted(all_cards)})


def _read_changeset(file: Path | None) -> dict:
    text = file.read_text("utf-8") if file and str(file) != "-" else sys.stdin.read()
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        emit({"ok": False, "errors": [f"changeset is not valid JSON: {e}"]})
        raise typer.Exit(1)


@app.command()
def outline(repo: Path = RepoOpt, depth: int = typer.Option(3, help="Directory depth to show.")):
    """The whole repository at a glance: directories, entry points, important files, externals."""
    from .semantic.context import outline as q
    emit(q(repo.resolve(), depth))


@app.command()
def context(target: str = typer.Argument(".", help="region:<id>, a directory, or a file."),
            repo: Path = RepoOpt, limit: int = typer.Option(40, help="Max member files listed.")):
    """Members, docstrings, main symbols and dependencies of a region, directory or file."""
    from .semantic.context import context as q
    emit(q(repo.resolve(), target, limit))


@app.command()
def agenda(repo: Path = RepoOpt, limit: int = typer.Option(20), type: list[str] = typer.Option(None, "--type",
           help="Only these task types (regionize, assign, refresh, link, annotate…).")):
    """What the semantic layer needs next, most important first."""
    from .semantic.agenda import agenda as q
    emit(q(repo.resolve(), limit, type))


@app.command()
def validate(file: Path = typer.Option(None, "--file", "-f", help="Changeset JSON (default: stdin)."), repo: Path = RepoOpt):
    """Dry-run a changeset: report every error and warning, change nothing."""
    from .semantic.changeset import validate as v
    try:
        report, _, _ = v(repo.resolve(), _read_changeset(file))
    except Exception as e:  # the command promises JSON, never a traceback
        emit({"ok": False, "errors": [f"internal error: {type(e).__name__}: {e}"]})
        raise typer.Exit(1)
    emit(report)
    raise typer.Exit(0 if report["ok"] else 1)


@app.command()
def apply(file: Path = typer.Option(None, "--file", "-f", help="Changeset JSON (default: stdin)."), repo: Path = RepoOpt,
          run: str = typer.Option(None, help="Run id (default: timestamp).")):
    """Validate and write a changeset into .codemap/."""
    from .semantic.changeset import apply as a
    try:
        report = a(repo.resolve(), _read_changeset(file), run)
    except Exception as e:  # the command promises JSON, never a traceback
        emit({"ok": False, "errors": [f"internal error: {type(e).__name__}: {e}"]})
        raise typer.Exit(1)
    emit(report)
    raise typer.Exit(0 if report["ok"] else 1)


@app.command()
def log(repo: Path = RepoOpt, limit: int = typer.Option(20)):
    """Applied changesets, newest first."""
    from .semantic.store import read_log
    emit(list(reversed(read_log(repo.resolve())))[:limit])


@app.command()
def revert(run: str, repo: Path = RepoOpt):
    """Undo the most recent run (only if nothing was applied after it)."""
    from .semantic.changeset import revert as r
    emit(r(repo.resolve(), run))


card_app = typer.Typer(help="Explainer cards: visual answers to a reader's questions, hung on the code they explain.")
app.add_typer(card_app, name="card")


@card_app.command("bake")
def card_bake(path: Path = typer.Argument(..., help="Card directory (card.yaml + index.html + media/)."),
              only: list[str] = typer.Option(None, "--only", help="Bake just this asset (repeatable).")):
    """Render the card's animation frames and Vega-Lite charts into media/ (needs `repo-code-atlas\\[media]`)."""
    from .explainer_kit.media import BakeError, bake_card
    path = path.resolve()
    if not path.is_dir():  # bake_card would raise FileNotFoundError while making media/
        emit({"ok": False, "errors": [f"{path}: no card directory"]})
        raise typer.Exit(1)
    try:
        report = bake_card(path, only=set(only) if only else None)
    except BakeError as e:
        emit({"ok": False, "errors": [str(e)]})
        raise typer.Exit(1)
    except ImportError as e:  # the frames path imports Pillow directly, outside its own BakeError handling
        emit({"ok": False, "errors": [f"media baking needs the media extra: pip install 'repo-code-atlas[media]' ({e})"]})
        raise typer.Exit(1)
    except OSError as e:
        emit({"ok": False, "errors": [f"{path}: {e}"]})
        raise typer.Exit(1)
    missing = sorted(set(only or ()) - set(report["media"]))
    if missing:
        emit({"ok": False, "errors": [f"this card declares no media named {', '.join(missing)}"]})
        raise typer.Exit(1)
    emit(report)


@card_app.command("validate")
def card_validate(path: Path = typer.Argument(..., help="Card directory (card.yaml + index.html)."), repo: Path = RepoOpt,
                  no_browser: bool = typer.Option(False, "--no-browser", help="Skip headless Chrome geometry audit.")):
    """Dry-run a card: lint its files, check anchors, and run Chrome geometry audit when available."""
    from .semantic.explainers import validate_card
    report = validate_card(repo.resolve(), path.resolve(), browser=not no_browser)
    emit(report)
    raise typer.Exit(0 if report["ok"] else 1)


@card_app.command("apply")
def card_apply(path: Path = typer.Argument(..., help="Card directory (card.yaml + index.html)."), repo: Path = RepoOpt,
               run: str = typer.Option(None, help="Run id (default: timestamp)."),
               no_browser: bool = typer.Option(False, "--no-browser", help="Skip headless Chrome geometry audit.")):
    """Validate a card and write it into .codemap/explainers/ (same id replaces; identical content changes nothing)."""
    from .semantic.explainers import apply_card
    _check_run(run)
    report = apply_card(repo.resolve(), path.resolve(), run, browser=not no_browser)
    emit(report)
    raise typer.Exit(0 if report["ok"] else 1)


@card_app.command("search")
def card_search(query: str = typer.Argument("", help="Words from the title, questions, summary or tags; empty lists all."),
                anchor: str = typer.Option(None, help="Only cards that explain this file, symbol or region:<id>."),
                repo: Path = RepoOpt, limit: int = typer.Option(10)):
    """Find existing cards — run before writing a new one, and update a match instead of adding a duplicate."""
    from .semantic.explainers import search_cards
    emit(search_cards(repo.resolve(), query, anchor, limit))


@card_app.command("confirm")
def card_confirm(card_id: str, repo: Path = RepoOpt, run: str = typer.Option(None)):
    """After reviewing a stale card against the current code, refresh its anchors without changing its text."""
    from .semantic.explainers import confirm_card
    _check_run(run)
    report = confirm_card(repo.resolve(), card_id, run)
    emit(report)
    raise typer.Exit(0 if report["ok"] else 1)


@card_app.command("delete")
def card_delete(card_id: str, repo: Path = RepoOpt, run: str = typer.Option(None)):
    """Remove a card (revertible with `codeatlas revert <run>`)."""
    from .semantic.explainers import delete_card
    _check_run(run)
    report = delete_card(repo.resolve(), card_id, run)
    emit(report)
    raise typer.Exit(0 if report["ok"] else 1)


@card_app.command("compile")
def card_compile(source: Path = typer.Argument(..., help="A `*.spec.yaml` file or directory of spec files."),
                 repo: Path = RepoOpt,
                 out_dir: Path = typer.Option(None, "--out", "-o", help="Directory for compiled card folders."),
                 apply: bool = typer.Option(False, "--apply", help="Apply compiled cards into .codemap/explainers/."),
                 tour: bool = typer.Option(False, "--tour", help="Auto-generate and apply the architecture tour (requires --apply)."),
                 tour_id: str = typer.Option("architecture-highlights", "--tour-id"),
                 no_browser: bool = typer.Option(False, "--no-browser", help="Skip headless Chrome geometry audit.")):
    """Compile compact card spec YAML(s) with Tree-sitter line anchoring, auto noise folding, HTML assembly, and validation."""
    from .semantic.card_compile import compile_specs
    report = compile_specs(
        repo.resolve(),
        source.resolve(),
        out_dir=out_dir.resolve() if out_dir else None,
        apply=apply,
        build_tour=tour,
        tour_id=tour_id,
        browser=not no_browser,
    )
    emit(report)
    raise typer.Exit(0 if report.get("ok") else 1)


glossary_app = typer.Typer(help="Repository domain glossary (.codemap/glossary.yaml) for inline code term popovers.")
app.add_typer(glossary_app, name="glossary")


@glossary_app.command("apply")
def glossary_apply(file: Path = typer.Option(..., "--file", "-f", help="Glossary YAML file."), repo: Path = RepoOpt):
    """Validate, auto-link definitions, and write .codemap/glossary.yaml."""
    from .semantic.glossary import apply_glossary
    report = apply_glossary(repo.resolve(), file.resolve())
    emit(report)
    raise typer.Exit(0 if report.get("ok") else 1)


skill_app = typer.Typer(help="The agent skill that writes the semantic layer.")
app.add_typer(skill_app, name="skill")


@skill_app.command("install")
def skill_install(target: str = typer.Option("claude", help="claude → ~/.claude/skills, agents → ./.agents/skills, "
                                             "or a directory path."),
                  repo: Path = RepoOpt):
    """Copy the codeatlas skill where your coding agent looks for skills."""
    import shutil
    src = Path(__file__).parent / "skill"
    if target == "claude":
        dst = Path.home() / ".claude" / "skills" / "codeatlas"
    elif target == "agents":
        dst = repo.resolve() / ".agents" / "skills" / "codeatlas"
    else:
        dst = Path(target) / "codeatlas"
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst)
    emit({"ok": True, "installed": str(dst)})


@app.command()
def build(repo: Path = RepoOpt,
          out: Path = typer.Option(None, "--out", "-o", help="Output directory (default: .codemap/cache/site)."),
          no_source: bool = typer.Option(False, "--no-source", help="Do not embed source code in the site."),
          repack: bool = typer.Option(False, "--repack", help="Discard cached positions and compact the map."),
          force: bool = typer.Option(False, "--force", help="Write into a non-empty directory that is not a Code Atlas site.")):
    """Build the static map site (open index.html via any static file server)."""
    import os
    from .index import cache_dir
    from .site import build_site
    repo = repo.resolve()
    # absolute, not resolved: resolving would hide a link inside the repository from build_site's check
    report = build_site(repo, Path(os.path.abspath(out or cache_dir(repo) / "site")), include_source=not no_source,
                        repack=repack, force=force)
    emit(report)
    raise typer.Exit(0 if report.get("ok") else 1)


@app.command()
def serve(repo: Path = RepoOpt,
          port: int = typer.Option(8765, help="Port to listen on."),
          scan_first: bool = typer.Option(True, "--scan/--no-scan", help="Run an incremental scan first."),
          no_source: bool = typer.Option(False, "--no-source"),
          watch: bool = typer.Option(True, "--watch/--no-watch", help="Rebuild when semantic files change.")):
    """Scan, build and serve the map at http://127.0.0.1:PORT."""
    import functools
    import os
    import socket
    import threading
    from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
    from .index import cache_dir
    from .scan import scan as run_scan
    from .site import build_site
    repo = repo.resolve()
    out = cache_dir(repo) / "site"

    class Quiet(SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def end_headers(self):
            # index.html and the JSON payloads are rebuilt in place; only /assets/ names are content-hashed.
            if self.path.split("?", 1)[0].startswith("/assets/"):
                self.send_header("Cache-Control", "public, max-age=31536000, immutable")
            else:
                self.send_header("Cache-Control", "no-store")
            super().end_headers()

    class Server(ThreadingHTTPServer):
        # http.server sets SO_REUSEADDR; on Windows that lets a second process co-bind a live port silently.
        allow_reuse_address = os.name != "nt"

        def server_bind(self):
            if os.name == "nt":
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            super().server_bind()

    handler = functools.partial(Quiet, directory=str(out))
    try:
        httpd = Server(("127.0.0.1", port), handler)  # bind before the scan so a busy port fails fast
    except OverflowError:  # socket.bind rejects a port outside 0-65535 with OverflowError, not OSError
        emit({"ok": False, "errors": [f"cannot listen on 127.0.0.1:{port}: port must be between 0 and 65535"]})
        raise typer.Exit(1)
    except OSError as e:
        emit({"ok": False, "errors": [f"cannot listen on 127.0.0.1:{port}: port in use ({e.strerror or e}); "
                                      f"pass --port 0 for a free port or --port N for another one"]})
        raise typer.Exit(1)
    port = httpd.server_address[1]
    stopped = threading.Event()

    def rebuild() -> dict:
        # this cache directory is serve's own output, so a partial previous build must never block a rebuild
        report = build_site(repo, out, include_source=not no_source, force=True)
        if report.get("skipped_cards"):
            print(f"skipped cards: {json.dumps(report['skipped_cards'], ensure_ascii=False)}", file=sys.stderr, flush=True)
        return report

    if scan_first:
        rep = run_scan(repo)
        print(f"scanned {rep.files} files ({rep.parsed} parsed, {rep.reused} cached) in {rep.seconds}s", file=sys.stderr)
    try:  # a rebuild over our own partial cache is always allowed, and the socket must not leak on an interrupt
        report = build_site(repo, out, include_source=not no_source, refresh_index=False, force=True)
    except BaseException:
        httpd.server_close()
        raise
    if not report.get("ok"):
        httpd.server_close()
        emit(report)
        raise typer.Exit(1)
    if report.get("skipped_cards"):
        print(f"skipped cards: {json.dumps(report['skipped_cards'], ensure_ascii=False)}", file=sys.stderr, flush=True)
    if watch:
        from .watch import watch_semantics
        threading.Thread(target=watch_semantics, daemon=True,
                         args=(repo, rebuild, stopped,
                               lambda msg: print(msg, file=sys.stderr, flush=True))).start()
    print(f"Code Atlas: http://127.0.0.1:{port}/", file=sys.stderr, flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stopped.set()
        httpd.server_close()


if __name__ == "__main__":
    app()
