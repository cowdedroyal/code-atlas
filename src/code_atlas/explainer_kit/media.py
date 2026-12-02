"""Bake authored media into something a card can carry.

Two kinds of explanation need more than HTML: a short animation ("what happens between these two states") and a
chart of real data ("how often, how much, compared to what"). Neither library may run in the reader — a card is one
self-contained page with no network and no scripts of its own — so the heavy tools run here, at authoring time:

| Written with | Runs during | Becomes |
|---|---|---|
| [Motion Canvas](https://github.com/motion-canvas/motion-canvas) (MIT), Manim (MIT), or any tool that writes frames | `atlas-explainer bake` | one sprite sheet (`media/<name>.webp`) + frame grid |
| [Vega-Lite](https://github.com/vega/vega-lite) (BSD-3) | `atlas-explainer bake` | inline SVG per theme, plus a compiled Vega spec for interaction |

`pack` inlines the baked files, so the card stays a single file that opens anywhere. Baking is never implicit: a
card with no `media/` directory is unaffected, and the tools are optional extras (`uv sync --extra media`).

Source layout (everything except the two baked outputs is optional):

    media/bake.yaml            how to produce each asset, when convention is not enough
    media/src/<name>/…         the animation project (Motion Canvas), the scene (Manim), or frames
    media/<name>.vl.json       a Vega-Lite spec; `data.url` files next to it are inlined
    media/<name>.csv|json      data that spec reads
    media/<name>.json          BAKED manifest — commit it
    media/<name>.webp          BAKED sprite sheet — commit it
"""

from __future__ import annotations

import hashlib
import io
import json
import math
import os
import re
from bisect import bisect_right
import shlex
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

import yaml

MAX_FRAMES = 240              # longer animations are subsampled; a card is a gloss, not a film
SHEET_MAX_WIDTH = 2048        # keeps the sheet inside what every browser will decode
SHEET_MAX_HEIGHT = 16383      # WebP's hard per-dimension limit
SHEET_MAX_PIXELS = 16_000_000 # bound decoded memory as well as encoded bytes
SHEET_BUDGET = 900_000        # bytes; quality steps down until the sheet fits
SHEET_METHOD = 4              # libwebp's default; method 6 is ~30x slower for a few percent fewer bytes
DEFAULT_FPS = 12
DEFAULT_WIDTH = 560
CHART_WIDTH = 620             # the card's column is ~46rem; a chart baked this wide reads well and still scales down
CHART_HEIGHT = 280
MEDIA_DIR = "media"
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
VIDEO_SUFFIXES = {".mp4", ".webm", ".mov", ".mkv", ".gif"}
TEXT_SUFFIXES = {".yaml", ".yml", ".json", ".geojson", ".csv", ".tsv", ".ts", ".tsx", ".js", ".mjs", ".py", ".md",
                 ".txt"}
MANIFEST_SUFFIX = ".json"
SPEC_SUFFIX = ".vl.json"
CONFIG = "bake.yaml"

# The kit's palette, so a chart looks like the card around it and follows the reader's theme. A card may override any
# of it: its own `config` in the Vega-Lite spec is merged on top.
BASE_CONFIG = {
    "background": "transparent",
    "font": 'system-ui, -apple-system, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif',
    "view": {"stroke": None},
    "axis": {"labelFontSize": 11, "titleFontSize": 11, "titleFontWeight": 500, "grid": True},
    "legend": {"labelFontSize": 11, "titleFontSize": 11},
    "title": {"fontSize": 13, "anchor": "start"},
}
THEME_CONFIG = {
    "light": {
        "axis": {"labelColor": "#667085", "titleColor": "#667085", "domainColor": "#dcdcd4",
                 "gridColor": "#e8e8e3", "tickColor": "#dcdcd4"},
        "legend": {"labelColor": "#667085", "titleColor": "#667085"},
        "title": {"color": "#1d2127"},
        "range": {"category": ["#2a6f97", "#e07a5f", "#7f9c6f", "#9a6700", "#7b6d8d", "#3d5a80", "#b3402f", "#5f8a8b"]},
    },
    "dark": {
        "axis": {"labelColor": "#98a2b3", "titleColor": "#98a2b3", "domainColor": "#2f353d",
                 "gridColor": "#272c33", "tickColor": "#2f353d"},
        "legend": {"labelColor": "#98a2b3", "titleColor": "#98a2b3"},
        "title": {"color": "#e4e6ea"},
        "range": {"category": ["#6aa9cf", "#ec8b7a", "#a3c46a", "#e0b04a", "#b3a1c9", "#8fb3d9", "#e17f6d", "#8fc7c8"]},
    },
}


class BakeError(Exception):
    """A source the author controls is missing, unreadable, or produced nothing usable."""


def _hash(path: Path) -> str:
    data = path.read_bytes()
    if path.suffix.lower() in TEXT_SUFFIXES:
        data = data.replace(b"\r\n", b"\n")   # a Windows checkout must not make every card stale
    return hashlib.sha256(data).hexdigest()[:16]


def _lexical_rel(value) -> str | None:
    """A card-relative path from untrusted data: posix, no drive/UNC/anchor, no `.` or `..` parts.

    Checked before any Path operation, because resolving a Windows UNC path opens a network connection.
    """
    if not isinstance(value, str) or not value or "\\" in value or ":" in value:
        return None
    if PurePosixPath(value).is_absolute() or any(part in ("", ".", "..") for part in value.split("/")):
        return None
    return value


def _inside(card: Path, path: Path) -> Path:
    """`path`, resolved, or BakeError when it is outside the card."""
    try:
        resolved = path.resolve()
    except OSError as e:
        raise BakeError(f"{path.name}: cannot resolve ({e})") from e
    if not resolved.is_relative_to(card.resolve()):
        raise BakeError(f"{path.name}: is outside the card")
    return resolved


def _rel(card: Path, path: Path) -> str:
    return _inside(card, path).relative_to(card.resolve()).as_posix()


def _guard_outputs(card: Path, name: str, inputs: list[Path], suffixes: tuple[str, ...]) -> None:
    """Refuse to bake over a source: JSON data named `<name>.json` shares the manifest's path."""
    outputs = {(card / MEDIA_DIR / f"{name}{suffix}").resolve() for suffix in suffixes}
    for p in inputs:
        if p.resolve() in outputs:
            raise BakeError(f"`{p.name}` is a source and also the baked output for `{name}`; rename one of them")


def _sources(card: Path, paths: list[Path]) -> dict[str, str]:
    seen: dict[str, str] = {}
    for p in paths:
        if p.is_file():
            seen[_rel(card, p)] = _hash(p)
    return seen


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def bake_config(card: Path) -> dict:
    """`media/bake.yaml`, or `{}` when the card relies on conventions alone."""
    p = card / MEDIA_DIR / CONFIG
    if not p.exists():
        return {}
    try:
        data = yaml.safe_load(p.read_text("utf-8")) or {}
    except UnicodeDecodeError as e:
        raise BakeError(f"media/{CONFIG}: not UTF-8; re-save it as UTF-8") from e
    except yaml.YAMLError as e:
        raise BakeError(f"media/{CONFIG}: not valid YAML ({e})") from e
    if not isinstance(data, dict):
        raise BakeError(f"media/{CONFIG}: must be a mapping of `anim:` / `chart:` entries")
    for key in data:
        if key not in ("anim", "chart", "scene"):
            raise BakeError(f"media/{CONFIG}: unknown key `{key}` (expected `anim`, `chart` or `scene`)")
        if not isinstance(data[key], dict):
            raise BakeError(f"media/{CONFIG}: `{key}` must map names to settings")
        for entry, settings in data[key].items():
            if not isinstance(entry, str):
                raise BakeError(f"media/{CONFIG}: `{key}` names must be strings")
            if not isinstance(settings, dict):
                raise BakeError(f"media/{CONFIG}: `{key}.{entry}` must map settings to values")
    return data


def anim_names(card: Path, cfg: dict) -> list[str]:
    names = set(cfg.get("anim") or {})
    src = card / MEDIA_DIR / "src"
    if src.is_dir():
        names.update(d.name for d in src.iterdir() if d.is_dir() and _auto_frames(d))
    return sorted(names)


def chart_names(card: Path, cfg: dict) -> list[str]:
    names = set(cfg.get("chart") or {})
    media = card / MEDIA_DIR
    if media.is_dir():
        names.update(p.name[: -len(SPEC_SUFFIX)] for p in media.glob("*" + SPEC_SUFFIX))
    return sorted(names)


def _auto_frames(project: Path) -> list[Path]:
    return sorted(p for p in project.glob("frames/*") if p.suffix.lower() in IMAGE_SUFFIXES)


def _frames_from_dir(card: Path, pattern: str) -> list[Path]:
    if not isinstance(pattern, str):
        raise BakeError("frames must be a glob pattern")
    try:
        matches = sorted(card.glob(pattern)) if pattern else []
    except (ValueError, NotImplementedError) as e:
        raise BakeError(f"frames pattern `{pattern}` must be relative to the card") from e
    frames = [p for p in matches if p.is_file() and p.suffix.lower() in IMAGE_SUFFIXES]
    if not frames:
        raise BakeError(f"no frames match `{pattern}` (expected png/jpg/webp stills)")
    return [_inside(card, p) for p in frames]


def _frames_from_video(path: Path, tmp: Path) -> tuple[list[Path], list[float]]:
    """Decode a video (Manim's output is one) into stills, without requiring ffmpeg on PATH."""
    try:
        import imageio.v3 as iio
        from PIL import Image
    except ImportError as e:  # pragma: no cover - depends on the optional extra
        raise BakeError("reading a video needs the media extra: `uv sync --extra media`") from e
    try:
        meta = iio.immeta(path)
        fps = float(meta.get("fps") or 0)
        if path.suffix.lower() != ".gif" and (not math.isfinite(fps) or fps <= 0):
            raise BakeError(f"{path.name}: video does not report a valid frame rate")
        durations = []
        for i, frame in enumerate(iio.imiter(path)):
            Image.fromarray(frame).save(tmp / f"{i:05d}.png")
            duration = (float(iio.immeta(path, index=i).get("duration", 100))
                        if path.suffix.lower() == ".gif" else 1000 / fps)
            if not math.isfinite(duration) or duration <= 0:
                raise BakeError(f"{path.name}: invalid duration for frame {i}")
            durations.append(duration)
        if not durations:
            raise BakeError(f"{path.name} decoded to no frames")
        return sorted(tmp.glob("*.png")), durations
    except BakeError:
        raise
    except Exception as e:  # imageio raises plugin-specific errors
        raise BakeError(f"cannot read {path.name}: {e}") from e


def _run(card: Path, command: str, allow_run: bool | None = None) -> None:
    """Run the author's declared render command, but only after the maintainer opts in.

    `run` comes from a card that may have travelled through git, so it is not run by default: bake is meant to
    render frames, not to execute a contributor's shell command. `allow_run=None` consults the environment so the
    CLI flag and the env var share one switch.
    """
    if not command:
        return
    if not isinstance(command, (str, list)):
        raise BakeError("run must be a command string or a list of arguments")
    args = command if isinstance(command, str) else " ".join(shlex.quote(a) for a in command)
    if allow_run is None:
        allow_run = os.environ.get("ATLAS_EXPLAINER_ALLOW_RUN") == "1"
    if not allow_run:
        raise BakeError(f"refusing to run `{args}` from media/bake.yaml: it is author-controlled code. "
                        "Pass --allow-run or set ATLAS_EXPLAINER_ALLOW_RUN=1 to allow it")
    r = subprocess.run(args, cwd=card, shell=True, capture_output=True, text=True)
    if r.returncode != 0:
        tail = (r.stderr or r.stdout or "").strip().splitlines()[-8:]
        raise BakeError(f"`{args}` failed (exit {r.returncode}):\n" + "\n".join(tail))


def _sheet(frames: list[Path], width: int):
    """Lay the frames out in a grid and encode it small enough to inline."""
    from PIL import Image, UnidentifiedImageError

    try:
        with Image.open(frames[0]) as first:
            w, h = first.size
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError) as e:
        raise BakeError(f"{frames[0].name}: cannot read image ({e})") from e
    if width and width != w:
        h = max(1, round(h * width / w))
        w = width
    # Reducing JPEG/WebP quality cannot fix an oversized image. Shrink cells until the entire grid fits.
    while True:
        columns = max(1, min(len(frames), SHEET_MAX_WIDTH // max(w, 1)))
        rows = (len(frames) + columns - 1) // columns
        if columns * w <= SHEET_MAX_WIDTH and rows * h <= SHEET_MAX_HEIGHT and columns * w * rows * h <= SHEET_MAX_PIXELS:
            break
        w, h = max(1, int(w * .9)), max(1, int(h * .9))
    sheet = Image.new("RGBA", (columns * w, rows * h), (0, 0, 0, 0))
    for i, f in enumerate(frames):
        try:
            with Image.open(f) as source:
                im = source.convert("RGBA")
        except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError) as e:
            raise BakeError(f"{f.name}: cannot read image ({e})") from e
        if im.size != (w, h):
            im = im.resize((w, h), Image.LANCZOS)
        sheet.paste(im, ((i % columns) * w, (i // columns) * h))
        im.close()
    data = b""
    for quality in (80, 65, 50, 40):
        buf = io.BytesIO()
        try:
            sheet.save(buf, format="WEBP", quality=quality, method=SHEET_METHOD)
        except (ValueError, OSError) as e:
            raise BakeError(f"cannot encode animation sheet ({sheet.width}x{sheet.height}): {e}") from e
        data = buf.getvalue()
        if len(data) <= SHEET_BUDGET:
            break
    return w, h, columns, data


def _subsample(frames: list[Path], fps: float) -> tuple[list[Path], float]:
    if len(frames) <= MAX_FRAMES:
        return frames, fps
    step = len(frames) / MAX_FRAMES
    picked = [frames[min(len(frames) - 1, int(i * step))] for i in range(MAX_FRAMES)]
    return picked, fps / step


def _sample_video(frames: list[Path], durations: list[float], fps: float) -> tuple[list[Path], list[float]]:
    """Sample by source time, retaining the complete clip duration at any target FPS or frame limit."""
    total = sum(durations)
    count = min(MAX_FRAMES, max(1, math.ceil(total * fps / 1000 - 1e-8)))
    starts, at = [], 0.0
    for duration in durations:
        starts.append(at)
        at += duration
    picked = [frames[min(len(frames) - 1, bisect_right(starts, i * total / count) - 1)] for i in range(count)]
    return picked, [total / count] * count


def bake_anim(card: Path, name: str, cfg: dict | None = None, allow_run: bool | None = None) -> dict:
    """Sprite-sheet one animation: run its declared command, collect frames, write `media/<name>.*`."""
    cfg = cfg or {}
    if cfg.get("run"):
        _run(card, cfg["run"], allow_run)
    try:
        fps = float(cfg.get("fps") or DEFAULT_FPS)
    except (TypeError, ValueError):
        raise BakeError(f"{name}: fps must be a number") from None
    if not math.isfinite(fps) or fps <= 0:
        raise BakeError(f"{name}: fps must be positive and finite")
    try:
        width = int(cfg.get("width") or DEFAULT_WIDTH)
    except (TypeError, ValueError):
        raise BakeError(f"{name}: width must be a positive integer") from None
    if width <= 0:
        raise BakeError(f"{name}: width must be a positive integer")
    captions_cfg = cfg.get("captions") or []
    if not isinstance(captions_cfg, list):
        raise BakeError(f"{name}: captions must be a list")
    sources: list[Path] = []
    durations = None
    video = cfg.get("video")
    tmp = tempfile.TemporaryDirectory(prefix="atlas-frames-")   # decoded video frames never live in the card
    try:
        if video:
            if not isinstance(video, str):
                raise BakeError(f"{name}: video must be a glob pattern")
            try:
                paths = sorted(p for p in card.glob(video) if p.suffix.lower() in VIDEO_SUFFIXES)
            except (ValueError, NotImplementedError) as e:
                raise BakeError(f"{name}: video pattern `{video}` must be relative to the card") from e
            if not paths:
                raise BakeError(f"no video matches `{video}`")
            paths = [_inside(card, p) for p in paths]
            frames, durations = _frames_from_video(paths[0], Path(tmp.name))
            frames, durations = _sample_video(frames, durations, fps)
            fps = 1000 / durations[0]
            sources += paths
        elif cfg.get("frames"):
            frames = _frames_from_dir(card, cfg["frames"])
        else:
            project = card / MEDIA_DIR / "src" / name
            frames = [_inside(card, p) for p in _auto_frames(project)]
            if not frames:
                raise BakeError(
                    f"{name}: no frames. Render the scene to stills (`frames/` under media/src/{name}/), or set "
                    f"`anim.{name}.frames` / `anim.{name}.video` in media/bake.yaml")
        sheet_sources = list(frames) if not video else []
        original_count = len(frames)
        frames, fps = _subsample(frames, fps)
        config_path = card / MEDIA_DIR / CONFIG
        inputs = sources + sheet_sources + ([config_path] if config_path.exists() else [])
        _guard_outputs(card, name, inputs, (".json", ".webp"))
        width, height, columns, data = _sheet(frames, width)
    finally:
        tmp.cleanup()
    sheet = card / MEDIA_DIR / f"{name}.webp"
    sources_hash = _sources(card, inputs)
    sheet.write_bytes(data)
    captions = [str(c) for c in captions_cfg][: len(frames)]
    if not video and original_count > len(frames):
        authored = [str(c) for c in captions_cfg]
        captions = [authored[int(i * original_count / len(frames))] if int(i * original_count / len(frames)) < len(authored)
                    else "" for i in range(len(frames))]
    manifest = {
        "kind": "anim",
        "id": name,
        "sheet": f"{name}.webp",
        "width": width,
        "height": height,
        "columns": columns,
        "frames": len(frames),
        "fps": round(fps, 3),
        "ms": 1000 / fps,
        "captions": captions,
        "baked_at": _now(),
        "sources": sources_hash,
    }
    if durations is not None:
        manifest["durations"] = durations
    (card / MEDIA_DIR / f"{name}.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1) + "\n", "utf-8")
    return {"kind": "anim", "frames": len(frames), "bytes": len(data), "sheet": f"media/{name}.webp"}


def _inline_data(spec: dict, base: Path, used: list[Path], card: Path) -> dict:
    """Replace `data.url` with the file's values, so the card never needs to fetch anything."""
    if isinstance(spec, dict):
        out = {}
        for k, v in spec.items():
            if k == "data" and isinstance(v, dict) and "url" in v and "values" not in v:
                if not isinstance(v["url"], str):
                    raise BakeError("data.url must name a file next to the spec; a URL built at bake time "
                                    "cannot be inlined")
                out[k] = _load_data(v, base, card)
                used.append(_inside(card, base / v["url"]))
            else:
                out[k] = _inline_data(v, base, used, card)
        return out
    if isinstance(spec, list):
        return [_inline_data(v, base, used, card) for v in spec]
    return spec


def _load_data(data: dict, base: Path, card: Path) -> dict:
    """Keep every key of the data object except `url`; the file text becomes `values`."""
    url = data["url"]
    if "://" in url or url.startswith("data:"):
        raise BakeError(f"data url `{url}` is remote; download the data next to the spec so it can be inlined")
    if _lexical_rel(url) is None:
        raise BakeError(f"data url `{url}` must be a relative path inside the card")
    path = _inside(card, base / url)
    if not path.is_file():
        raise BakeError(f"data file `{url}` is missing next to the spec")
    kind = {".csv": "csv", ".json": "json", ".geojson": "json"}.get(path.suffix.lower())
    if kind is None:
        raise BakeError(f"`{url}`: only csv and json data can be inlined")
    try:
        text = path.read_text("utf-8-sig")
    except UnicodeDecodeError as e:
        raise BakeError(f"`{url}` is not UTF-8; re-save it as UTF-8") from e
    if kind == "json":
        try:
            json.loads(text)
        except json.JSONDecodeError as e:
            raise BakeError(f"`{url}`: not valid JSON ({e})") from e
    # Hand Vega the file text and let `format` (or a type matching the suffix) parse it, exactly as it would a
    # fetch of that url. Parsing cells here would flatten `1.10`/`007` and turn `Nan`/`Infinity` into null.
    out = {k: v for k, v in data.items() if k != "url"}
    out["values"] = text
    fmt = out.get("format") if isinstance(out.get("format"), dict) else {}
    fmt.setdefault("type", kind)   # the url used to supply this; without it Vega would assume json
    out["format"] = fmt
    return out


def _tooltip_fields(spec: dict) -> list[str]:
    """The fields the spec asks to show on hover, so the reader's tooltip needs no guesswork."""
    fields: list[str] = []

    def walk(node):
        if isinstance(node, dict):
            enc = node.get("encoding")
            if isinstance(enc, dict):
                tip = enc.get("tooltip")
                items = tip if isinstance(tip, list) else ([tip] if isinstance(tip, dict) else [])
                for it in items:
                    if isinstance(it, dict) and isinstance(it.get("field"), str) and it["field"] not in fields:
                        fields.append(it["field"])
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(spec)
    return fields[:8]


def _merge(base: dict, extra: dict) -> dict:
    out = dict(base)
    for k, v in (extra or {}).items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def bake_chart(card: Path, name: str, cfg: dict | None = None) -> dict:
    """Compile one Vega-Lite spec into per-theme SVG, and into per-theme Vega specs for interaction."""
    cfg = cfg or {}
    try:
        import vl_convert
    except ImportError as e:
        raise BakeError("charts need the media extra: `uv sync --extra media`") from e
    spec_rel = str(cfg.get("spec") or f"{name}{SPEC_SUFFIX}")
    if _lexical_rel(spec_rel) is None:
        raise BakeError(f"{name}: spec must be a path inside the card")
    spec_path = _inside(card, card / MEDIA_DIR / spec_rel)
    if not spec_path.is_file():
        raise BakeError(f"media/{spec_path.name} is missing")
    try:
        spec = json.loads(spec_path.read_text("utf-8-sig"))
    except UnicodeDecodeError as e:
        raise BakeError(f"media/{spec_path.name}: not UTF-8; re-save it as UTF-8") from e
    except json.JSONDecodeError as e:
        raise BakeError(f"media/{spec_path.name}: not valid JSON ({e})") from e
    if not isinstance(spec, dict):
        raise BakeError(f"media/{spec_path.name}: a Vega-Lite spec is a JSON object")
    used: list[Path] = []
    author_config = spec.get("config") if isinstance(spec.get("config"), dict) else {}
    body = _inline_data({k: v for k, v in spec.items() if k != "config"}, spec_path.parent, used, card)
    config_path = card / MEDIA_DIR / CONFIG
    inputs = used + [spec_path] + ([config_path] if config_path.exists() else [])
    _guard_outputs(card, name, inputs, (".json",))
    svg, vega = {}, {}
    for theme, colors in THEME_CONFIG.items():
        themed = dict(body, config=_merge(_merge(BASE_CONFIG, colors), author_config))
        # Size is a design decision the spec may make; otherwise fill the card's column instead of Vega-Lite's
        # 20px-per-band default, which would bake a 60px-wide chart and then be stretched.
        themed.setdefault("width", CHART_WIDTH)
        themed.setdefault("height", CHART_HEIGHT)
        if themed["width"] == "container":
            themed["width"] = CHART_WIDTH
        try:
            # Inline data is the only data a card may carry; never let a spec fetch at bake time.
            svg[theme] = vl_convert.vegalite_to_svg(themed, allowed_base_urls=[])
            if cfg.get("interactive"):
                vega[theme] = vl_convert.vegalite_to_vega(themed)
        except Exception as e:  # vl-convert reports compile errors as ValueError
            raise BakeError(f"media/{spec_path.name}: {e}") from e
    manifest = {
        "kind": "chart",
        "id": name,
        "svg": svg,
        "vega": vega or None,
        "tooltip": _tooltip_fields(spec),
        "baked_at": _now(),
        "sources": _sources(card, inputs),
    }
    (card / MEDIA_DIR / f"{name}.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1) + "\n", "utf-8")
    return {"kind": "chart", "svg_bytes": sum(len(s) for s in svg.values()),
            "interactive": bool(vega), "bytes": (card / MEDIA_DIR / f"{name}.json").stat().st_size}


# ---- scenes: a click-through diagram, drawn live ------------------------------------------------
#
# A frame animation is a video: the explanation is baked into pixels, cannot be searched or translated, and the reader
# can only watch it. A scene says the same thing as data instead — labelled boxes, arrows and values — and the reader
# clicks through the steps, each of which names what changed and why. The kit draws it as SVG from these numbers, so it
# follows the theme, the language and the reader's text size, and costs a few kilobytes instead of a few hundred.

SCENE_KINDS = {"box", "chip", "label", "dot", "bar", "record", "list"}
SCENE_TONES = {"default", "accent", "own", "ok", "warn", "del", "muted"}
SCENE_LAYOUTS = {"flow", "compare", "split", "grid", "layers"}
SCENE_DEFAULT_SIZE = [720, 300]
SCENE_NODE_SIZE = {"box": [128, 56], "chip": [56, 32], "label": [0, 0], "dot": [14, 14], "bar": [180, 16],
                   "record": [260, 120], "list": [260, 120]}
SCENE_MAX_NODES, SCENE_MAX_EDGES, SCENE_MAX_STEPS = 40, 60, 12
SCENE_MAX_ROWS = 10


def _pair(value) -> list[float] | None:
    if isinstance(value, (list, tuple)) and len(value) == 2 and all(
            isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in value):
        return [float(value[0]), float(value[1])]
    return None


def _text(value, limit: int) -> str | None:
    if isinstance(value, str) and len(value) <= limit:
        return value
    return None


def _char_units(ch: str) -> float:
    o = ord(ch)
    if o > 127:
        return 1.95
    if ch in "il1.,:;|!'` ":
        return 0.65
    if ch in "MW@#%&":
        return 1.2
    return 1.0


def _text_units(text: str | None) -> float:
    """Approximate visual width in ASCII-character units."""
    if not isinstance(text, str):
        return 0.0
    return sum(_char_units(ch) for ch in text)


def _io_str(v: object, limit: int) -> str:
    return str(v).strip()[:limit] if isinstance(v, (str, int, float)) and not isinstance(v, bool) else ""


def _norm_io_rows(raw: object, max_rows: int) -> list[dict]:
    rows: list[dict] = []
    for r in (raw if isinstance(raw, list) else [])[:max_rows]:
        if not isinstance(r, dict) or not _io_str(r.get("k"), 40):
            continue
        row: dict = {"k": _io_str(r["k"], 40), "v": _io_str(r.get("v"), 180)}
        sub = [[_io_str(x[0], 40), _io_str(x[1], 180)] for x in (r.get("sub") or [])[:12]
               if isinstance(x, list) and len(x) == 2]
        if sub:
            row["sub"] = sub
        if isinstance(r.get("n"), int) and not isinstance(r.get("n"), bool):
            row["n"] = r["n"]
        if r.get("mark") is True:
            row["mark"] = True
        if r.get("schema") is True:
            row["schema"] = True
        rows.append(row)
    return rows


def _norm_io_boxes(raw: list) -> list[dict]:
    """Structured unit IO from `codeatlas card compile`: `[{var, type?, type_target?, rows, more?}]`."""
    boxes: list[dict] = []
    for b in raw[:3]:
        if not isinstance(b, dict) or not _io_str(b.get("var"), 60):
            continue
        box: dict = {"var": _io_str(b["var"], 60), "rows": _norm_io_rows(b.get("rows"), 8)}
        if _io_str(b.get("type"), 60):
            box["type"] = _io_str(b["type"], 60)
        if _io_str(b.get("type_target"), 240):
            box["type_target"] = _io_str(b["type_target"], 240).removeprefix("atlas://").replace("\\", "/")
        more = _norm_io_rows(b.get("more"), 24)
        if more:
            box["more"] = more
        boxes.append(box)
    return boxes


def _norm_unit_steps(raw: list) -> list[dict]:
    steps: list[dict] = []
    for s in raw[:4]:
        if not isinstance(s, dict) or not _io_str(s.get("text"), 60):
            continue
        step: dict = {"text": _io_str(s["text"], 60)}
        if _io_str(s.get("target"), 240):
            step["target"] = _io_str(s["target"], 240).removeprefix("atlas://").replace("\\", "/")
        ln = s.get("lines")
        if (isinstance(ln, list) and len(ln) == 2 and all(isinstance(x, int) and not isinstance(x, bool) for x in ln)
                and 1 <= ln[0] <= ln[1] <= 200_000):
            step["lines"] = [ln[0], ln[1]]
        for key in ("reads", "writes"):
            names = [_io_str(n, 40) for n in (s.get(key) or []) if _io_str(n, 40)]
            if names:
                step[key] = names[:8]
        steps.append(step)
    return steps


def _wrap_units(text: str, max_units: float, max_lines: int = 3) -> list[str]:
    """Deterministically wrap CJK/ASCII text into lines that fit inside `max_units`."""
    s = (text or "").strip()
    if not s or max_units <= 4:
        return [s] if s else [""]
    lines: list[str] = []
    cur = ""
    cur_u = 0.0
    i = 0
    while i < len(s):
        ch = s[i]
        cu = _char_units(ch)
        if cur and cur_u + cu > max_units:
            # Prefer breaking at a recent separator if not splitting a CJK character.
            cut = -1
            if ord(ch) <= 127:
                for j in range(len(cur) - 1, max(-1, len(cur) - 14), -1):
                    if cur[j] in " ,;:/→·-()[]{}|":
                        cut = j + 1
                        break
            if cut > 0 and cut < len(cur):
                lines.append(cur[:cut].rstrip())
                rem = cur[cut:].lstrip()
                cur = rem + ch
                cur_u = _text_units(cur)
            else:
                lines.append(cur.rstrip())
                cur = ch.lstrip()
                cur_u = _text_units(cur)
            if len(lines) >= max_lines:
                # Truncate gracefully with ellipsis on the final line only when exceeding max_lines.
                last = lines[-1]
                while last and _text_units(last + "…") > max_units:
                    last = last[:-1]
                lines[-1] = last.rstrip() + "…"
                return lines
        else:
            cur += ch
            cur_u += cu
        i += 1
    if cur:
        lines.append(cur.rstrip())
    return lines or [""]


def _norm_badge(val) -> dict | None:
    if val is None or val == "":
        return None
    if isinstance(val, dict):
        txt = str(val.get("text", val.get("v", ""))).strip()
        if not txt:
            return None
        return {"text": txt[:28], "tone": str(val.get("tone") or "accent")}
    txt = str(val).strip()
    if not txt:
        return None
    tone = "del" if any(m in txt for m in ("×", "✗", "撞墙", "丢", "爆", "错")) else (
        "ok" if any(m in txt for m in ("✓", "放行", "完成", "成功", "恢复")) else (
            "warn" if any(m in txt for m in ("⏸", "暂停", "背压", "等", "跳")) else "accent"))
    return {"text": txt[:28], "tone": tone}


_LINE_SPAN_RE = re.compile(r"^(\d+)\s*[-–~:]\s*(\d+)$")
_TARGET_TRAILING_SPAN = re.compile(r"^(.*?):(\d+)(?:\s*[-–~]\s*(\d+))?((?:#.+)?)$")


def _parse_line_ranges(raw) -> list[list[int]]:
    if raw is None or raw == "":
        return []
    if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 1:
        return [[raw, raw]]
    if isinstance(raw, str):
        out: list[list[int]] = []
        for part in re.split(r"[,，\s]+", raw.strip()):
            if not part:
                continue
            if part.isdigit():
                n = int(part)
                if n >= 1:
                    out.append([n, n])
                continue
            m = _LINE_SPAN_RE.match(part)
            if m:
                a, b = int(m.group(1)), int(m.group(2))
                if a >= 1 and b >= 1:
                    out.append([min(a, b), max(a, b)])
        return out
    if isinstance(raw, (list, tuple)):
        if (len(raw) == 2 and all(isinstance(x, int) and not isinstance(x, bool) for x in raw)
                and raw[0] >= 1 and raw[1] >= 1):
            return [[min(raw[0], raw[1]), max(raw[0], raw[1])]]
        out = []
        for item in raw:
            out.extend(_parse_line_ranges(item))
        return out
    return []


def _norm_code_spotlight(raw) -> dict | None:
    """Normalize optional per-step source code spotlight (`{target, lines, note}` or `'path.py:10-30'`)."""
    if raw is None or raw == "":
        return None
    if isinstance(raw, str):
        raw = {"target": raw.strip()}
    if not isinstance(raw, dict):
        return {"target": ""}
    target = str(raw.get("target") or raw.get("file") or raw.get("at") or raw.get("path") or "").strip()
    if target.startswith("atlas://"):
        target = target[len("atlas://"):]
    ranges = _parse_line_ranges(
        raw.get("lines") if "lines" in raw else (raw.get("ranges") if "ranges" in raw else raw.get("range"))
    )
    # Strip `:start-end` off `path/to/file.py:12-34` or `path/to/file.py:12-34#Sym` or `path/to/file.py#Sym:12-34`
    if ":" in target and not target.startswith("region:"):
        if "#" in target:
            p_part, s_part = target.split("#", 1)
            m_sym = re.match(r"^([^:]+):(\d+)(?:\s*[-–~]\s*(\d+))?$", s_part)
            if m_sym:
                s_part = m_sym.group(1)
                a = int(m_sym.group(2))
                b = int(m_sym.group(3) or a)
                if not ranges and a >= 1 and b >= 1:
                    ranges = [[min(a, b), max(a, b)]]
            m_path = _TARGET_TRAILING_SPAN.match(p_part)
            if m_path:
                p_part = m_path.group(1)
                a = int(m_path.group(2))
                b = int(m_path.group(3) or a)
                if not ranges and a >= 1 and b >= 1:
                    ranges = [[min(a, b), max(a, b)]]
            target = f"{p_part}#{s_part}" if s_part else p_part
        else:
            m_path = _TARGET_TRAILING_SPAN.match(target)
            if m_path:
                target = m_path.group(1) + (m_path.group(4) or "")
                a = int(m_path.group(2))
                b = int(m_path.group(3) or a)
                if not ranges and a >= 1 and b >= 1:
                    ranges = [[min(a, b), max(a, b)]]
    raw_units = raw.get("units") if isinstance(raw.get("units"), list) else []
    norm_units: list[dict] = []
    for u in raw_units[:4]:
        if not isinstance(u, dict):
            continue
        ut = u.get("target") or u.get("symbol") or u.get("id")
        if not isinstance(ut, str) or not ut.strip():
            continue
        ut_clean = ut.strip().removeprefix("atlas://").replace("\\", "/")
        u_entry: dict = {"target": ut_clean[:240]}
        urole = u.get("role") or u.get("label") or u.get("title")
        if isinstance(urole, str) and urole.strip():
            u_entry["role"] = urole.strip()[:120]
        for key in ("call", "gist"):
            if isinstance(u.get(key), str) and u[key].strip():
                u_entry[key] = u[key].strip()[:180 if key == "call" else 120]
        uin = u.get("in") if "in" in u else u.get("input")
        if isinstance(uin, str) and uin.strip():
            u_entry["in"] = uin.strip()[:300]
        elif isinstance(uin, list):
            u_entry["in"] = _norm_io_boxes(uin)
        uout = u.get("out") if "out" in u else u.get("output")
        if isinstance(uout, str) and uout.strip():
            u_entry["out"] = uout.strip()[:300]
        elif isinstance(uout, list):
            u_entry["out"] = _norm_io_boxes(uout)
        if isinstance(u.get("steps"), list):
            u_entry["steps"] = _norm_unit_steps(u["steps"])
        fl = u.get("focus_line")
        if (isinstance(fl, list) and len(fl) == 2
                and all(isinstance(x, int) and not isinstance(x, bool) for x in fl)
                and 1 <= fl[0] <= fl[1] <= 200_000):
            u_entry["focus_line"] = [fl[0], fl[1]]
        norm_units.append(u_entry)
    if not target and norm_units:
        target = norm_units[0]["target"]
    if not target:
        return None
    out: dict = {"target": target.replace("\\", "/")}
    if norm_units:
        out["units"] = norm_units
    norm_blocks: list[dict] = []
    raw_blocks = raw.get("blocks") if isinstance(raw.get("blocks"), list) else []
    for blk in raw_blocks[:6]:
        if not isinstance(blk, dict):
            continue
        b_ranges = _parse_line_ranges(
            blk.get("lines") if "lines" in blk else ([blk.get("line"), blk.get("end") or blk.get("line")]
                                                     if isinstance(blk.get("line"), int) else None)
        )
        body = str(blk.get("body") or blk.get("text") or blk.get("note") or "").strip()
        if not b_ranges or not body:
            continue
        b_entry: dict = {"line": b_ranges[0][0], "end": b_ranges[0][1], "body": body[:360]}
        lbl = blk.get("label") or blk.get("title")
        if isinstance(lbl, str) and lbl.strip():
            b_entry["label"] = lbl.strip()[:120]
        norm_blocks.append(b_entry)
    if norm_blocks and not ranges:
        ranges = [[b["line"], b["end"]] for b in norm_blocks]
    if ranges:
        out["ranges"] = ranges[:8]
    if norm_blocks:
        out["blocks"] = norm_blocks
    raw_skips = raw.get("skips") if isinstance(raw.get("skips"), list) else []
    norm_skips: list[dict] = []
    for sk in raw_skips[:10]:
        if not isinstance(sk, dict):
            continue
        s_from, s_to = sk.get("from"), sk.get("to")
        if (isinstance(s_from, int) and not isinstance(s_from, bool)
                and isinstance(s_to, int) and not isinstance(s_to, bool)
                and 1 <= s_from <= s_to <= 200_000):
            reason = str(sk.get("reason") or "外围工业样板").strip()[:160]
            norm_skips.append({"from": s_from, "to": s_to, "reason": reason})
    if norm_skips:
        out["skips"] = norm_skips
    note = raw.get("note") if "note" in raw else (raw.get("why") if "why" in raw else raw.get("caption"))
    if isinstance(note, str) and note.strip():
        out["note"] = note.strip()[:240]
    return out


def _norm_row(entry, is_record: bool = False, default_tone: str = "default") -> dict:
    if isinstance(entry, dict):
        k = entry.get("k") if "k" in entry else entry.get("key")
        v = entry.get("v", entry.get("value", entry.get("text", "")))
        return {"k": None if k is None else str(k), "v": str(v), "tone": str(entry.get("tone") or default_tone)}
    if isinstance(entry, (list, tuple)) and len(entry) >= 2:
        tone = str(entry[2]) if len(entry) > 2 and entry[2] else default_tone
        return {"k": str(entry[0]), "v": str(entry[1]), "tone": tone}
    s = str(entry)
    if is_record:
        for sep in (":", "："):
            if sep in s:
                k, v = s.split(sep, 1)
                return {"k": k.strip(), "v": v.strip(), "tone": default_tone}
    return {"k": None, "v": s, "tone": default_tone}


def _norm_rows(raw_rows, is_record: bool = False, default_tone: str = "default") -> list[dict]:
    if not isinstance(raw_rows, list):
        return []
    return [_norm_row(r, is_record=is_record, default_tone=default_tone) for r in raw_rows]


def _layout_row(row: dict, inner_units: float) -> tuple[dict, float]:
    """Compute wrapped lines and pixel height for one row so key and value can never collide."""
    k = row.get("k")
    v = row.get("v", "")
    ku = _text_units(k) if k else 0.0
    vu = _text_units(v)
    out = {"k": k, "v": v, "tone": row.get("tone", "default")}
    if k:
        if ku + vu + 3.2 <= inner_units:
            out["lines"] = [v]
            out["stacked"] = False
            return out, 26.0
        v_lines = _wrap_units(v, inner_units, max_lines=3)
        out["lines"] = v_lines
        out["stacked"] = True
        return out, float(16 + len(v_lines) * 15 + 8)
    v_lines = _wrap_units(v, inner_units, max_lines=3)
    out["lines"] = v_lines
    out["stacked"] = False
    return out, float(len(v_lines) * 15 + 10)


def _header_height(kind: str, sub: str | None) -> float:
    if kind not in ("record", "list"):
        return 0.0
    return 44.0 if sub else 30.0


def _auto_node_size(kind: str, text: str, sub: str | None, max_rows_h: float = 28.0, max_row_units: float = 0.0) -> list[float]:
    if kind == "label":
        return [0.0, 0.0]
    if kind == "dot":
        return [16.0, 16.0]
    if kind == "bar":
        return [max(160.0, min(260.0, _text_units(text) * 8.0 + 36.0)), 22.0]
    if kind in ("record", "list"):
        head_w = max(_text_units(text) * 8.0 + 28.0, (_text_units(sub) * 6.8 + 28.0) if sub else 0.0)
        body_w = max_row_units * 7.2 + 36.0
        w = round(max(250.0, min(370.0, max(head_w, body_w))))
        h = round(_header_height(kind, sub) + max(28.0, max_rows_h) + 10.0)
        return [w, float(h)]
    w_main = _text_units(text) * (8.5 if kind == "box" else 8.0) + 28.0
    w_sub = _text_units(sub) * 7.2 + 24.0 if sub else 0.0
    if kind == "chip":
        return [round(max(96.0, min(230.0, max(w_main, w_sub)))), 42.0 if sub else 34.0]
    return [round(max(132.0, min(280.0, max(w_main, w_sub)))), 62.0 if sub else 48.0]


def _lane_row(node: dict) -> int:
    if isinstance(node.get("row"), int) and not isinstance(node.get("row"), bool):
        return max(0, node["row"])
    lane = str(node.get("lane") or node.get("side") or "").strip().lower()
    if lane in ("b", "right", "design", "after", "good", "new", "chosen", "bottom", "solution"):
        return 1
    if lane in ("c", "extra", "cost", "note"):
        return 2
    return 0


def _apply_auto_layout(raw: dict, normalized_nodes: list, raw_nodes: list, moved_ids: set[str]) -> list[float]:
    """Deterministically place nodes without `at` so cheap models never have to compute SVG pixel math."""
    mode = str(raw.get("layout") or "").strip().lower()
    margin_x, margin_y = 36.0, 36.0
    has_edge_labels = any(isinstance(e, dict) and e.get("label") for e in (raw.get("edges") or []))
    gap_x = 136.0 if has_edge_labels else 60.0
    gap_y = 66.0 if has_edge_labels else 48.0

    entries = [(i, n, raw_nodes[i]) for i, n in enumerate(normalized_nodes)
               if isinstance(n, dict) and isinstance(raw_nodes[i], dict)]
    auto_entries = [(i, n, r) for i, n, r in entries if _pair(r.get("at")) is None]
    floating = [(i, n, r) for i, n, r in auto_entries if n.get("kind") == "chip" and n.get("id") in moved_ids
                and r.get("col") is None]
    placed = [(i, n, r) for i, n, r in auto_entries if (i, n, r) not in floating]

    if mode == "split":
        cols: dict[int, list[dict]] = {0: [], 1: []}
        for _, n, r in placed:
            cols[1 if _lane_row(r) >= 1 else 0].append(n)
        col_w = {c: max((it["size"][0] or 160.0 for it in items), default=250.0) for c, items in cols.items()}
        col_x = {0: margin_x, 1: margin_x + col_w[0] + (146.0 if has_edge_labels else 84.0)}
        for c, items in cols.items():
            y = margin_y
            for it in items:
                w, h = it["size"][0], it["size"][1]
                nx = col_x[c] + col_w[c] / 2.0 if it["kind"] == "label" else col_x[c] + (col_w[c] - w) / 2.0
                it["at"] = [round(nx), round(y)]
                y += (h or 24.0) + (68.0 if has_edge_labels else 38.0)
    elif mode == "grid":
        rows: dict[int, dict[int, tuple[dict, dict]]] = {}
        auto_col: dict[int, int] = {}
        for _, n, r in placed:
            row = r.get("row") if isinstance(r.get("row"), int) and not isinstance(r.get("row"), bool) else 0
            col = r.get("col") if isinstance(r.get("col"), int) and not isinstance(r.get("col"), bool) else auto_col.get(row, 0)
            while col in rows.setdefault(row, {}):
                col += 1
            rows[row][col] = (n, r)
            auto_col[row] = col + 1
        col_widths: dict[int, float] = {}
        row_heights: dict[int, float] = {}
        for r_idx, cols in rows.items():
            for c_idx, (n, _) in cols.items():
                w, h = n["size"][0] or 110.0, n["size"][1] or 28.0
                col_widths[c_idx] = max(col_widths.get(c_idx, 0.0), w)
                row_heights[r_idx] = max(row_heights.get(r_idx, 0.0), h)
        col_x: dict[int, float] = {}
        x = margin_x
        for c_idx in sorted(col_widths):
            col_x[c_idx] = x
            x += col_widths[c_idx] + gap_x
        row_y: dict[int, float] = {}
        y = margin_y
        for r_idx in sorted(row_heights):
            row_y[r_idx] = y
            y += row_heights[r_idx] + gap_y
        for r_idx, cols in rows.items():
            for c_idx, (n, _) in cols.items():
                w, h = n["size"][0], n["size"][1]
                cx = col_x[c_idx] + (col_widths[c_idx] - w) / 2.0 if n["kind"] != "label" else col_x[c_idx] + col_widths[c_idx] / 2.0
                cy = row_y[r_idx] + (row_heights[r_idx] - h) / 2.0
                n["at"] = [round(cx), round(cy)]
    elif mode in ("compare", "layers"):
        grouped: dict[int, list[dict]] = {}
        for _, n, r in placed:
            grouped.setdefault(_lane_row(r), []).append(n)
        row_widths = {}
        row_heights = {}
        for r_idx, items in grouped.items():
            widths = [it["size"][0] or 110.0 for it in items]
            row_widths[r_idx] = sum(widths) + gap_x * max(0, len(items) - 1)
            row_heights[r_idx] = max((it["size"][1] or 28.0 for it in items), default=48.0)
        max_w = max(row_widths.values(), default=560.0)
        y = margin_y
        for r_idx in sorted(grouped):
            items = grouped[r_idx]
            rh = row_heights[r_idx]
            x = margin_x + (max_w - row_widths[r_idx]) / 2.0 if mode == "layers" else margin_x
            for it in items:
                w, h = it["size"][0], it["size"][1]
                eff_w = w or 110.0
                nx = x + eff_w / 2.0 if it["kind"] == "label" else x
                ny = y + (rh - h) / 2.0
                it["at"] = [round(nx), round(ny)]
                x += eff_w + gap_x
            y += rh + (gap_y + 18.0 if mode == "compare" else gap_y)
    else:  # "flow": left-to-right pipeline, wrapping cleanly
        has_wide = any(n.get("kind") in ("record", "list") for _, n, _ in placed)
        per_row = raw.get("columns") if isinstance(raw.get("columns"), int) and 1 <= raw["columns"] <= 6 else (3 if has_wide else 4)
        grouped: dict[int, list[dict]] = {}
        idx_in_default = 0
        for _, n, r in placed:
            if isinstance(r.get("row"), int) and not isinstance(r.get("row"), bool):
                r_idx = max(0, r["row"])
            else:
                r_idx = idx_in_default // per_row
                idx_in_default += 1
            grouped.setdefault(r_idx, []).append(n)
        y = margin_y
        for r_idx in sorted(grouped):
            items = grouped[r_idx]
            rh = max((it["size"][1] or 28.0 for it in items), default=48.0)
            x = margin_x
            for it in items:
                w, h = it["size"][0], it["size"][1]
                eff_w = w or 110.0
                nx = x + eff_w / 2.0 if it["kind"] == "label" else x
                ny = y + (rh - h) / 2.0
                it["at"] = [round(nx), round(ny)]
                x += eff_w + gap_x
            y += rh + gap_y

    if floating:
        bottom = max(((n["at"][1] + n["size"][1]) for _, n, _ in placed), default=margin_y) + 24.0
        fx = margin_x
        for _, n, _ in floating:
            n["at"] = [round(fx), round(bottom)]
            fx += (n["size"][0] or 100.0) + 18.0

    explicit = _pair(raw.get("size"))
    if explicit:
        return explicit
    max_x, max_y = 580.0, 240.0
    for n in normalized_nodes:
        if not isinstance(n, dict):
            continue
        at = _pair(n.get("at")) or [0.0, 0.0]
        sz = _pair(n.get("size")) or [0.0, 0.0]
        pad_x = max(sz[0], 60.0 if n.get("kind") == "label" else 0.0)
        pad_y = max(sz[1], 24.0 if n.get("kind") == "label" else 0.0)
        max_x = max(max_x, at[0] + pad_x + margin_x)
        max_y = max(max_y, at[1] + pad_y + margin_y)
    return [round(min(1640.0, max_x)), round(min(1360.0, max_y))]


def _curve_hits(p1: list[float], ctrl: list[float], p2: list[float], obstacles: list[tuple[float, float, float, float]]) -> int:
    hits = 0
    for s in range(1, 24):
        t = s / 24.0
        u = 1.0 - t
        px = u * u * p1[0] + 2 * u * t * ctrl[0] + t * t * p2[0]
        py = u * u * p1[1] + 2 * u * t * ctrl[1] + t * t * p2[1]
        for x0, y0, x1, y1 in obstacles:
            if x0 <= px <= x1 and y0 <= py <= y1:
                hits += 1
                break
    return hits


def _border_pt(node: dict, toward: list[float]) -> list[float]:
    x, y = node["at"]
    w, h = node["size"]
    cx, cy = x + w / 2.0, y + h / 2.0
    dx, dy = toward[0] - cx, toward[1] - cy
    if not dx and not dy:
        return [cx, cy]
    sx = (w / 2.0) / abs(dx) if dx else 1e9
    sy = (h / 2.0) / abs(dy) if dy else 1e9
    t = min(sx, sy)
    return [cx + dx * t, cy + dy * t]


def _route_edges(edges: list[dict], by_id: dict[str, dict], canvas: list[float]) -> None:
    """Assign deterministic curve bend offsets so bidirectional, parallel and cross-box edges never overlap."""
    pair_counts: dict[tuple[str, str], int] = {}
    pair_seen: dict[tuple[str, str], int] = {}
    dir_set: set[tuple[str, str]] = set()
    for e in edges:
        if not isinstance(e, dict):
            continue
        u, v = e.get("from"), e.get("to")
        if isinstance(u, str) and isinstance(v, str):
            dir_set.add((u, v))
            pair_counts[(u, v)] = pair_counts.get((u, v), 0) + 1
    for e in edges:
        if not isinstance(e, dict):
            continue
        if isinstance(e.get("bend"), (int, float)) and not isinstance(e.get("bend"), bool):
            continue
        u, v = e.get("from"), e.get("to")
        if not (isinstance(u, str) and isinstance(v, str) and u in by_id and v in by_id):
            continue
        nu, nv = by_id[u], by_id[v]
        cu = [nu["at"][0] + nu["size"][0] / 2.0, nu["at"][1] + nu["size"][1] / 2.0]
        cv = [nv["at"][0] + nv["size"][0] / 2.0, nv["at"][1] + nv["size"][1] / 2.0]
        dx, dy = cv[0] - cu[0], cv[1] - cu[1]
        dist = math.hypot(dx, dy) or 1.0
        nx, ny = -dy / dist, dx / dist
        idx = pair_seen.get((u, v), 0)
        pair_seen[(u, v)] = idx + 1
        has_rev = (v, u) in dir_set
        total = pair_counts[(u, v)]
        base_bend = 0.0
        if total > 1:
            slot = idx - (total - 1) / 2.0
            base_bend = round((slot + (0.5 if has_rev else 0.0)) * 42.0)
        elif has_rev:
            base_bend = 38.0
        obstacles = []
        for oid, on in by_id.items():
            if oid in (u, v) or on.get("kind") == "label":
                continue
            ox, oy = on["at"]
            ow, oh = on["size"]
            obstacles.append((ox - 4.0, oy - 4.0, ox + ow + 4.0, oy + oh + 4.0))
        mid = [(cu[0] + cv[0]) / 2.0, (cu[1] + cv[1]) / 2.0]
        init_ctrl = [mid[0] + nx * base_bend, mid[1] + ny * base_bend]
        p1_0 = _border_pt(nu, init_ctrl if base_bend else cv)
        p2_0 = _border_pt(nv, init_ctrl if base_bend else cu)
        if _curve_hits(p1_0, init_ctrl, p2_0, obstacles) == 0:
            if base_bend:
                e["bend"] = base_bend
            continue
        # Straight/default curve cuts across an intermediate box: find the tightest obstacle-free bypass arc.
        best_b, best_score, best_apex = base_bend, 999.0, None
        mags = [28.0, 64.0, 112.0, 168.0, 232.0, 310.0, 410.0, 540.0, 680.0]
        cands = [s * m for m in mags for s in (1.0, -1.0)]
        for b in cands:
            ctrl = [mid[0] + nx * b, mid[1] + ny * b]
            p1 = _border_pt(nu, ctrl)
            p2 = _border_pt(nv, ctrl)
            hits = _curve_hits(p1, ctrl, p2, obstacles)
            apex = [0.25 * p1[0] + 0.5 * ctrl[0] + 0.25 * p2[0], 0.25 * p1[1] + 0.5 * ctrl[1] + 0.25 * p2[1]]
            neg_pen = 8.0 if (apex[0] < 48.0 or apex[1] < 24.0) else 0.0
            grow_pen = 0.5 if (apex[0] > canvas[0] - 64.0 or apex[1] > canvas[1] - 28.0) else 0.0
            sc = hits * 10.0 + neg_pen + grow_pen + abs(b) / 1000.0
            if sc < best_score:
                best_score, best_b, best_apex = sc, b, apex
                if hits == 0 and neg_pen == 0 and grow_pen == 0:
                    break
        if best_b:
            e["bend"] = round(best_b)
            if best_apex:
                pad_r = 76.0 if e.get("label") else 24.0
                pad_b = 34.0 if e.get("label") else 24.0
                if best_apex[0] + pad_r > canvas[0]:
                    canvas[0] = round(min(1760.0, best_apex[0] + pad_r))
                if best_apex[1] + pad_b > canvas[1]:
                    canvas[1] = round(min(1440.0, best_apex[1] + pad_b))


def _resolve_move_ref(mover: dict | None, target_ref, by_id: dict[str, dict], canvas: list[float]):
    """Turn `"@node_id"` (or `"@node_id:above|below|center"`) into exact `[x, y]` coordinates."""
    if not isinstance(target_ref, str) or not target_ref.startswith("@"):
        return target_ref
    spec = target_ref[1:]
    anchor_id, _, pos = spec.partition(":")
    target = by_id.get(anchor_id)
    if not target:
        return target_ref
    tx, ty = target["at"]
    tw, th = target["size"]
    mw, mh = (mover["size"] if mover else [0.0, 0.0])
    cx = tx + (tw - mw) / 2.0
    if pos == "above":
        cy = ty - mh - 8.0
    elif pos == "below":
        cy = ty + th + 8.0
    else:
        cy = ty + (th - mh) / 2.0
    return [round(max(4.0, min(canvas[0] - mw - 4.0, cx))), round(max(4.0, min(canvas[1] - mh - 4.0, cy)))]


def _row_units(row: dict) -> float:
    return (_text_units(row.get("k")) + 2.5 if row.get("k") else 0.0) + _text_units(row.get("v"))


def normalize_scene(raw: dict) -> dict:
    """Fill in what an author may leave out, so validation and the kit see one shape."""
    layout_mode = str(raw.get("layout") or "").strip().lower()
    use_auto = layout_mode in SCENE_LAYOUTS
    scene = {"size": _pair(raw.get("size")) or list(SCENE_DEFAULT_SIZE), "nodes": [], "edges": [], "steps": []}
    nodes = raw.get("nodes") if isinstance(raw.get("nodes"), list) else []
    edges = raw.get("edges") if isinstance(raw.get("edges"), list) else []
    steps = raw.get("steps") if isinstance(raw.get("steps"), list) else []

    node_kinds = {n.get("id"): n.get("kind", "box") for n in nodes if isinstance(n, dict) and isinstance(n.get("id"), str)}
    cur_rows: dict[str, list[dict]] = {}
    init_rows_map: dict[str, list[dict] | None] = {}
    max_units: dict[str, float] = {}
    for n in nodes:
        if not isinstance(n, dict) or not isinstance(n.get("id"), str):
            continue
        nid, kind = n["id"], n.get("kind", "box")
        raw_r = n.get("rows") if "rows" in n else n.get("items")
        rows = _norm_rows(raw_r, is_record=(kind == "record")) if raw_r is not None else []
        init_rows_map[nid] = rows if raw_r is not None else None
        cur_rows[nid] = rows
        max_units[nid] = max((_row_units(r) for r in rows), default=0.0)

    compiled_step_rows: list[dict[str, list[dict]]] = []
    moved_ids: set[str] = set()
    for step in steps:
        if not isinstance(step, dict):
            compiled_step_rows.append({})
            continue
        if isinstance(step.get("move"), dict):
            moved_ids.update(k for k in step["move"] if isinstance(k, str))
        mutated: dict[str, list[dict]] = {}
        for alias in ("rows", "items"):
            spec = step.get(alias)
            if isinstance(spec, dict):
                for nid, val in spec.items():
                    if isinstance(val, list):
                        rows = _norm_rows(val, is_record=(node_kinds.get(nid) == "record"))
                        cur_rows[nid] = rows
                        mutated[nid] = [dict(r) for r in rows]
        patch = step.get("patch")
        if isinstance(patch, dict):
            for nid, changes in patch.items():
                if not isinstance(changes, dict):
                    continue
                rows = [dict(r) for r in cur_rows.get(nid, [])]
                for key, val in changes.items():
                    if isinstance(val, dict):
                        new_v = str(val.get("v", val.get("value", "")))
                        tone = str(val.get("tone") or "ok")
                    else:
                        new_v, tone = str(val), "ok"
                    hit = next((r for r in rows if r.get("k") == str(key)), None)
                    if hit is not None:
                        hit["v"], hit["tone"] = new_v, tone
                    else:
                        rows.append({"k": str(key), "v": new_v, "tone": tone})
                cur_rows[nid] = rows
                mutated[nid] = [dict(r) for r in rows]
        app = step.get("append")
        if isinstance(app, dict):
            for nid, added in app.items():
                rows = [dict(r) for r in cur_rows.get(nid, [])]
                items_to_add = added if isinstance(added, list) else [added]
                is_rec = node_kinds.get(nid) == "record"
                for item in items_to_add:
                    rows.append(_norm_row(item, is_record=is_rec, default_tone="accent"))
                cur_rows[nid] = rows
                mutated[nid] = [dict(r) for r in rows]
        pop = step.get("pop")
        if isinstance(pop, list):
            for nid in pop:
                rows = [dict(r) for r in cur_rows.get(nid, [])][:-1]
                cur_rows[nid] = rows
                mutated[nid] = [dict(r) for r in rows]
        elif isinstance(pop, dict):
            for nid, cnt in pop.items():
                n_pop = cnt if isinstance(cnt, int) and cnt > 0 else 1
                rows = [dict(r) for r in cur_rows.get(nid, [])][:-n_pop]
                cur_rows[nid] = rows
                mutated[nid] = [dict(r) for r in rows]
        for nid, rows in mutated.items():
            max_units[nid] = max(max_units.get(nid, 0.0), max((_row_units(r) for r in rows), default=0.0))
        compiled_step_rows.append(mutated)

    # Wrap rows against each record/list node's final width and compute exact max height across all steps.
    node_widths: dict[str, float] = {}
    node_max_h: dict[str, float] = {}
    wrapped_init_rows: dict[str, list[dict]] = {}
    wrapped_step_rows: list[dict[str, list[dict]]] = [{} for _ in steps]
    for n in nodes:
        if not isinstance(n, dict) or not isinstance(n.get("id"), str):
            continue
        nid, kind = n["id"], n.get("kind", "box")
        if kind not in ("record", "list"):
            continue
        text = n.get("text", "") if isinstance(n.get("text"), str) else ""
        sub = n.get("sub") if isinstance(n.get("sub"), str) else None
        explicit_sz = _pair(n.get("size"))
        if explicit_sz:
            w = explicit_sz[0]
        elif use_auto:
            head_w = max(_text_units(text) * 8.0 + 28.0, (_text_units(sub) * 6.8 + 28.0) if sub else 0.0)
            body_w = max_units.get(nid, 0.0) * 7.2 + 36.0
            w = float(round(max(250.0, min(370.0, max(head_w, body_w)))))
        else:
            w = float(SCENE_NODE_SIZE[kind][0])
        node_widths[nid] = w
        inner_units = max(12.0, (w - 28.0) / 6.9)
        init_r = init_rows_map.get(nid) or []
        w_init, h_init = [], 0.0
        for r in init_r:
            lr, rh = _layout_row(r, inner_units)
            w_init.append(lr)
            h_init += rh + 4.0
        wrapped_init_rows[nid] = w_init
        max_h = h_init
        for si, mut in enumerate(compiled_step_rows):
            if nid not in mut:
                continue
            w_s, h_s = [], 0.0
            for r in mut[nid]:
                lr, rh = _layout_row(r, inner_units)
                w_s.append(lr)
                h_s += rh + 4.0
            wrapped_step_rows[si][nid] = w_s
            max_h = max(max_h, h_s)
        node_max_h[nid] = max_h

    for node in nodes:
        if not isinstance(node, dict):
            scene["nodes"].append(node)
            continue
        nid = node.get("id")
        kind = node.get("kind", "box")
        text = node.get("text", "")
        sub = node.get("sub")
        if kind in ("record", "list") and isinstance(nid, str):
            default_size = ([node_widths[nid], float(round(_header_height(kind, sub if isinstance(sub, str) else None)
                                                           + max(28.0, node_max_h.get(nid, 28.0)) + 10.0))]
                            if use_auto else list(SCENE_NODE_SIZE[kind]))
        else:
            default_size = (_auto_node_size(kind, text if isinstance(text, str) else "", sub if isinstance(sub, str) else None)
                            if use_auto and isinstance(kind, str) and kind in SCENE_KINDS
                            else (SCENE_NODE_SIZE.get(kind, SCENE_NODE_SIZE["box"]) if isinstance(kind, str) else SCENE_NODE_SIZE["box"]))
        entry = {
            "id": nid,
            "kind": kind,
            "at": _pair(node.get("at")) or [0, 0],
            "size": _pair(node.get("size")) or list(default_size),
            "text": text,
            "sub": sub,
            "tone": node.get("tone", "default"),
            "value": node.get("value", 1 if kind == "bar" else None),
            "dashed": bool(node.get("dashed")),
        }
        badge = _norm_badge(node.get("badge"))
        if badge:
            entry["badge"] = badge
        if kind in ("record", "list") and isinstance(nid, str):
            entry["rows"] = wrapped_init_rows.get(nid, [])
        elif init_rows_map.get(nid) is not None:
            entry["rows"] = init_rows_map[nid]
        scene["nodes"].append(entry)
    if use_auto:
        scene["size"] = _apply_auto_layout(raw, scene["nodes"], nodes, moved_ids)
    by_id = {n["id"]: n for n in scene["nodes"] if isinstance(n, dict) and isinstance(n.get("id"), str)}
    for edge in edges:
        if not isinstance(edge, dict):
            scene["edges"].append(edge)
            continue
        lbl = edge.get("label")
        eobj = {"from": edge.get("from"), "to": edge.get("to"), "label": lbl,
                "dashed": bool(edge.get("dashed"))}
        if isinstance(lbl, str) and lbl.strip():
            # Wrap long edge labels into 1–2 compact lines so pills sit inside column gaps with margin.
            eobj["lines"] = _wrap_units(lbl, 14.0, max_lines=2)
        if isinstance(edge.get("bend"), (int, float)) and not isinstance(edge.get("bend"), bool):
            eobj["bend"] = float(edge["bend"])
        scene["edges"].append(eobj)
    if use_auto:
        _route_edges(scene["edges"], by_id, scene["size"])
    edge_lookup = {(e.get("from"), e.get("to")): idx for idx, e in enumerate(scene["edges"])
                   if isinstance(e, dict) and isinstance(e.get("from"), str) and isinstance(e.get("to"), str)}
    for idx, step in enumerate(steps):
        if not isinstance(step, dict):
            scene["steps"].append(step)
            continue
        raw_move = step.get("move") or {}
        resolved_move = ({k: _resolve_move_ref(by_id.get(k), v, by_id, scene["size"]) for k, v in raw_move.items()}
                         if isinstance(raw_move, dict) else raw_move)
        step_obj = {
            "title": step.get("title", ""),
            "detail": step.get("detail"),
            "show": step.get("show") or [],
            "hide": step.get("hide") or [],
            "focus": step["focus"] if "focus" in step else None,
            "move": resolved_move,
            "size": step.get("size") or {},
            "text": step.get("text") or {},
            "sub": step.get("sub") or {},
            "value": step.get("value") or {},
            "tone": step.get("tone") or {},
        }
        if wrapped_step_rows[idx]:
            step_obj["rows"] = wrapped_step_rows[idx]
        elif compiled_step_rows[idx]:
            step_obj["rows"] = compiled_step_rows[idx]
        raw_badge = step.get("badge")
        if isinstance(raw_badge, dict):
            step_obj["badge"] = {nid: _norm_badge(val) for nid, val in raw_badge.items()}
        raw_ae = step.get("active_edges") if "active_edges" in step else step.get("edges")
        if isinstance(raw_ae, list):
            ae_idx: list[int] = []
            for item in raw_ae:
                if isinstance(item, int) and not isinstance(item, bool) and 0 <= item < len(scene["edges"]):
                    ae_idx.append(item)
                elif isinstance(item, (list, tuple)) and len(item) == 2 and (item[0], item[1]) in edge_lookup:
                    ae_idx.append(edge_lookup[(item[0], item[1])])
            step_obj["active_edges"] = ae_idx
        code_sp = _norm_code_spotlight(step.get("code") if "code" in step else step.get("spotlight"))
        if code_sp is not None:
            step_obj["code"] = code_sp
        scene["steps"].append(step_obj)
    return scene


def _validate_rows(where: str, rows) -> list[str]:
    if not isinstance(rows, list) or len(rows) > SCENE_MAX_ROWS:
        return [f"{where}: rows must be a list of at most {SCENE_MAX_ROWS} entries"]
    errs: list[str] = []
    for j, r in enumerate(rows):
        if not isinstance(r, dict):
            errs.append(f"{where}[{j}]: row must be an object")
            continue
        if r.get("k") is not None and _text(r.get("k"), 40) is None:
            errs.append(f"{where}[{j}]: row key must be a string of at most 40 characters")
        if _text(r.get("v", ""), 120) is None:
            errs.append(f"{where}[{j}]: row value must be a string of at most 120 characters")
        tone = r.get("tone", "default")
        if not isinstance(tone, str) or tone not in SCENE_TONES:
            errs.append(f"{where}[{j}]: row tone must be one of {', '.join(sorted(SCENE_TONES))}")
    return errs


def validate_scene(scene) -> list[str]:
    """Everything a baked scene must satisfy for the kit to draw it without guessing."""
    if not isinstance(scene, dict):
        return ["a scene is an object with size, nodes, edges and steps"]
    errors: list[str] = []
    size = _pair(scene.get("size"))
    if not size or not all(100 <= v <= 4000 for v in size):
        errors.append("size must be [width, height] between 100 and 4000")
        size = SCENE_DEFAULT_SIZE
    nodes = scene.get("nodes")
    if not isinstance(nodes, list) or not 1 <= len(nodes) <= SCENE_MAX_NODES:
        return errors + [f"nodes must be a list of 1–{SCENE_MAX_NODES} entries"]
    ids: set[str] = set()
    for i, node in enumerate(nodes):
        where = f"nodes[{i}]"
        if not isinstance(node, dict):
            errors.append(f"{where}: not an object")
            continue
        name = node.get("id")
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,23}", name):
            errors.append(f"{where}: id must start with a letter and use up to 24 letters, digits, `_` or `-`")
        elif name in ids:
            errors.append(f"{where}: duplicate id `{name}`")
        else:
            ids.add(name)
        kind = node.get("kind")
        if not isinstance(kind, str) or kind not in SCENE_KINDS:
            errors.append(f"{where}: kind must be one of {', '.join(sorted(SCENE_KINDS))}")
        at, box = _pair(node.get("at")), _pair(node.get("size"))
        if not at or not (0 <= at[0] <= size[0] and 0 <= at[1] <= size[1]):
            errors.append(f"{where}: at must be a point inside {size[0]}×{size[1]}")
        if not box or box[0] < 0 or box[1] < 0:
            errors.append(f"{where}: size must be a non-negative pair")
        if _text(node.get("text", ""), 160) is None:
            errors.append(f"{where}: text must be a string of at most 160 characters")
        if node.get("sub") is not None and _text(node.get("sub"), 120) is None:
            errors.append(f"{where}: sub must be a string of at most 120 characters")
        tone = node.get("tone")
        if not isinstance(tone, str) or tone not in SCENE_TONES:
            errors.append(f"{where}: tone must be one of {', '.join(sorted(SCENE_TONES))}")
        if not isinstance(node.get("dashed", False), bool):
            errors.append(f"{where}: dashed must be true or false")
        value = node.get("value")
        if value is not None and (not isinstance(value, (int, float)) or isinstance(value, bool)
                                  or not 0 <= float(value) <= 1):
            errors.append(f"{where}: value must be a number between 0 and 1")
        if "rows" in node and node["rows"] is not None:
            errors.extend(_validate_rows(f"{where}.rows", node["rows"]))
    edges = scene.get("edges")
    if not isinstance(edges, list) or len(edges) > SCENE_MAX_EDGES:
        errors.append(f"edges must be a list of at most {SCENE_MAX_EDGES} entries")
        edges = []
    for i, edge in enumerate(edges):
        where = f"edges[{i}]"
        if not isinstance(edge, dict):
            errors.append(f"{where}: not an object")
            continue
        for end in ("from", "to"):
            value = edge.get(end)
            if not (isinstance(value, str) and value in ids) and _pair(value) is None:
                errors.append(f"{where}: {end} must name a node id or be a point")
        if edge.get("label") is not None and _text(edge.get("label"), 80) is None:
            errors.append(f"{where}: label must be a string of at most 80 characters")
    steps = scene.get("steps")
    if not isinstance(steps, list) or not 2 <= len(steps) <= SCENE_MAX_STEPS:
        return errors + [f"steps must be a list of 2–{SCENE_MAX_STEPS} entries: a scene is read click by click"]
    for i, step in enumerate(steps):
        where = f"steps[{i}]"
        if not isinstance(step, dict):
            errors.append(f"{where}: not an object")
            continue
        title = step.get("title")
        if not isinstance(title, str) or not title.strip() or len(title) > 120:
            errors.append(f"{where}: every step needs a title (≤ 120 characters) — it is what the click explains")
        detail = step.get("detail")
        if detail is not None and _text(detail, 500) is None:
            errors.append(f"{where}: detail must be a string of at most 500 characters")
        for key in ("show", "hide"):
            value = step.get(key)
            if not isinstance(value, list) or any(not isinstance(v, str) or v not in ids for v in value):
                errors.append(f"{where}: {key} must name node ids")
        focus = step.get("focus")
        if focus is not None and (not isinstance(focus, list)
                                  or any(not isinstance(v, str) or v not in ids for v in focus)):
            errors.append(f"{where}: focus must name node ids (an empty list clears the spotlight)")
        for key in ("move", "text", "sub", "value", "tone", "size"):
            value = step.get(key)
            if value is None:
                continue                    # a manifest baked before this key existed
            if not isinstance(value, dict):
                errors.append(f"{where}: {key} must map node ids to changes")
                continue
            for node_id, change in value.items():
                if node_id not in ids:
                    errors.append(f"{where}: {key} names unknown node `{node_id}`")
                elif key in ("move", "size"):
                    pair = _pair(change)
                    if pair is None:
                        errors.append(f"{where}: {key}[{node_id}] must be a point")
                    elif key == "size" and not all(v > 0 for v in pair):
                        errors.append(f"{where}: size[{node_id}] must be positive")
                elif key in ("text", "sub") and _text(change, 160) is None:
                    errors.append(f"{where}: {key}[{node_id}] must be a string of at most 160 characters")
                elif key == "value" and (not isinstance(change, (int, float)) or isinstance(change, bool)
                                         or not 0 <= float(change) <= 1):
                    errors.append(f"{where}: value[{node_id}] must be between 0 and 1")
                elif key == "tone" and (not isinstance(change, str) or change not in SCENE_TONES):
                    errors.append(f"{where}: tone[{node_id}] must be one of {', '.join(sorted(SCENE_TONES))}")
        step_rows = step.get("rows")
        if step_rows is not None:
            if not isinstance(step_rows, dict):
                errors.append(f"{where}: rows must map node ids to row lists")
            else:
                for node_id, rlist in step_rows.items():
                    if node_id not in ids:
                        errors.append(f"{where}: rows names unknown node `{node_id}`")
                    else:
                        errors.extend(_validate_rows(f"{where}.rows[{node_id}]", rlist))
        code_sp = step.get("code")
        if code_sp is not None:
            if not isinstance(code_sp, dict):
                errors.append(f"{where}.code: must be an object with `target` (and optional `ranges`, `note`)")
            else:
                ct = code_sp.get("target")
                if not isinstance(ct, str) or not ct.strip() or len(ct) > 240 or ".." in ct.split("/"):
                    errors.append(f"{where}.code.target: must be a relative repo path or `path#Symbol`")
                cr = code_sp.get("ranges")
                if cr is not None:
                    if (not isinstance(cr, list) or len(cr) > 8
                            or any(not isinstance(p, list) or len(p) != 2
                                   or any(not isinstance(x, int) or isinstance(x, bool) for x in p)
                                   or p[0] < 1 or p[1] < p[0] or p[1] > 200_000 for p in cr)):
                        errors.append(f"{where}.code.ranges: must be a list of `[start_line, end_line]` pairs (1-based)")
                cblocks = code_sp.get("blocks")
                if cblocks is not None:
                    if not isinstance(cblocks, list) or len(cblocks) > 6:
                        errors.append(f"{where}.code.blocks: must be a list of up to 6 callout blocks")
                    else:
                        for bi, blk in enumerate(cblocks):
                            if (not isinstance(blk, dict)
                                    or not isinstance(blk.get("line"), int) or isinstance(blk.get("line"), bool)
                                    or not isinstance(blk.get("end"), int) or isinstance(blk.get("end"), bool)
                                    or blk["line"] < 1 or blk["end"] < blk["line"] or blk["end"] > 200_000
                                    or _text(blk.get("body"), 360) is None):
                                errors.append(f"{where}.code.blocks[{bi}]: needs integer `line`/`end` and `body` (≤ 360 chars)")
                            elif blk.get("label") is not None and _text(blk.get("label"), 120) is None:
                                errors.append(f"{where}.code.blocks[{bi}].label: must be a string of at most 120 characters")
                cskips = code_sp.get("skips")
                if cskips is not None:
                    if not isinstance(cskips, list) or len(cskips) > 10:
                        errors.append(f"{where}.code.skips: must be a list of up to 10 skip ranges")
                    else:
                        for si, sk in enumerate(cskips):
                            if (not isinstance(sk, dict)
                                    or not isinstance(sk.get("from"), int) or isinstance(sk.get("from"), bool)
                                    or not isinstance(sk.get("to"), int) or isinstance(sk.get("to"), bool)
                                    or sk["from"] < 1 or sk["to"] < sk["from"] or sk["to"] > 200_000
                                    or _text(sk.get("reason"), 160) is None):
                                errors.append(f"{where}.code.skips[{si}]: needs integer `from`/`to` and `reason` (≤ 160 chars)")
                cn = code_sp.get("note")
                if cn is not None and _text(cn, 260) is None:
                    errors.append(f"{where}.code.note: must be a string of at most 260 characters")
                cunits = code_sp.get("units")
                if cunits is not None:
                    if not isinstance(cunits, list) or not 1 <= len(cunits) <= 4:
                        errors.append(f"{where}.code.units: must be a list of 1–4 minimal unit entries")
                    else:
                        for ui, u in enumerate(cunits):
                            if not isinstance(u, dict):
                                errors.append(f"{where}.code.units[{ui}]: must be an object")
                                continue
                            ut = u.get("target")
                            if not isinstance(ut, str) or not ut.strip() or len(ut) > 240 or ".." in ut.split("/"):
                                errors.append(f"{where}.code.units[{ui}].target: must be a relative repo path or `path#Symbol`")
                            if u.get("role") is not None and _text(u.get("role"), 120) is None:
                                errors.append(f"{where}.code.units[{ui}].role: must be ≤ 120 chars")
                            for side in ("in", "out"):
                                io = u.get(side)
                                if io is not None and not isinstance(io, list) and _text(io, 300) is None:
                                    errors.append(f"{where}.code.units[{ui}].{side}: must be ≤ 300 chars or a list of boxes")
                            fl = u.get("focus_line")
                            if fl is not None and (
                                not isinstance(fl, list) or len(fl) != 2
                                or any(not isinstance(x, int) or isinstance(x, bool) for x in fl)
                                or fl[0] < 1 or fl[1] < fl[0] or fl[1] > 200_000
                            ):
                                errors.append(f"{where}.code.units[{ui}].focus_line: must be `[start_line, end_line]`")
        changes = any(step.get(k) for k in ("show", "hide", "focus", "move", "text", "sub", "value", "tone", "size", "rows", "badge", "active_edges", "code"))
        if not changes and not (isinstance(detail, str) and detail.strip()):
            errors.append(f"{where}: a step must change something or explain something, or the click is pointless")
    return errors


def scene_names(card: Path, cfg: dict) -> list[str]:
    names = set(cfg.get("scene") or {})
    d = card / MEDIA_DIR / "scenes"
    if d.is_dir():
        names.update(p.stem for p in d.iterdir()
                     if p.is_file() and p.suffix.lower() in (".yaml", ".yml", ".json") and not p.name.startswith("."))
    return sorted(names)


def bake_scene(card: Path, name: str, cfg: dict | None = None) -> dict:
    """Read an authored scene, check it, and write the manifest the kit draws from."""
    cfg = cfg or {}
    source = str(cfg.get("source") or f"scenes/{name}.yaml")
    if _lexical_rel(source) is None:
        raise BakeError(f"{name}: source must be a path inside the card")
    src = _inside(card, card / MEDIA_DIR / source)
    if not src.is_file():
        for suffix in (".yaml", ".yml", ".json"):
            candidate = card / MEDIA_DIR / "scenes" / f"{name}{suffix}"
            if candidate.is_file():
                src = _inside(card, candidate)
                break
        else:
            raise BakeError(f"{name}: no scene source. Write media/scenes/{name}.yaml "
                            f"(a `size`, `nodes`, `edges` and at least two `steps`)")
    try:
        raw = json.loads(src.read_text("utf-8-sig")) if src.suffix.lower() == ".json" else yaml.safe_load(src.read_text("utf-8"))
    except (json.JSONDecodeError, yaml.YAMLError, UnicodeDecodeError) as e:
        raise BakeError(f"media/{src.name}: not valid YAML/JSON ({e})") from e
    if not isinstance(raw, dict):
        raise BakeError(f"media/{src.name}: a scene is a mapping of size, nodes, edges and steps")
    scene = normalize_scene(raw)
    errors = validate_scene(scene)
    if errors:
        raise BakeError(f"media/{src.name}: " + "\n".join(errors[:8]))
    config_path = card / MEDIA_DIR / CONFIG
    inputs = [src] + ([config_path] if config_path.exists() else [])
    _guard_outputs(card, name, inputs, (".json",))
    manifest = {
        "kind": "scene",
        "id": name,
        "scene": scene,
        "baked_at": _now(),
        "sources": _sources(card, inputs),
    }
    (card / MEDIA_DIR / f"{name}.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1) + "\n", "utf-8")
    return {"kind": "scene", "steps": len(scene["steps"]), "nodes": len(scene["nodes"]),
            "bytes": (card / MEDIA_DIR / f"{name}.json").stat().st_size}


def bake_names(card: Path) -> list[str]:
    """Every asset this card declares, whether by convention or in media/bake.yaml."""
    cfg = bake_config(card)
    return sorted(set(anim_names(card, cfg)) | set(chart_names(card, cfg)) | set(scene_names(card, cfg)))


def _one_kind(kinds: dict[str, str], name: str, kind: str) -> None:
    """A name may only mean one thing: all three kinds write `media/<name>.json`."""
    if name in kinds:
        words = {"anim": "an animation", "chart": "a chart", "scene": "a scene"}
        raise BakeError(f"`{name}` is declared as both {words[kinds[name]]} and {words[kind]}; rename one "
                        f"(every kind bakes to media/<name>.json)")
    kinds[name] = kind


def bake_card(card: Path, only: set[str] | None = None, allow_run: bool | None = None) -> dict:
    """Bake every asset the card declares. Returns what was written, for the CLI's JSON output.

    `allow_run=None` means the environment variable ATLAS_EXPLAINER_ALLOW_RUN=1 decides whether a card's
    media/bake.yaml `run` command may execute; the CLI exposes the same switch as `--allow-run`.
    """
    cfg = bake_config(card)
    anims, charts, scenes = anim_names(card, cfg), chart_names(card, cfg), scene_names(card, cfg)
    kinds: dict[str, str] = {}
    for name, kind in [(n, "anim") for n in anims] + [(n, "chart") for n in charts] + [(n, "scene") for n in scenes]:
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name):
            raise BakeError("media names may use letters, digits, dot, dash and underscore only")
        _one_kind(kinds, name, kind)
    (card / MEDIA_DIR).mkdir(exist_ok=True)
    written = {}
    for name in anims:
        if only is None or name in only:
            written[name] = bake_anim(card, name, (cfg.get("anim") or {}).get(name) or {}, allow_run)
    for name in charts:
        if only is None or name in only:
            written[name] = bake_chart(card, name, (cfg.get("chart") or {}).get(name) or {})
    for name in scenes:
        if only is None or name in only:
            written[name] = bake_scene(card, name, (cfg.get("scene") or {}).get(name) or {})
    if not written:
        raise BakeError("nothing to bake: add media/scenes/<name>.yaml, media/<name>.vl.json, media/src/<name>/ "
                        "frames, or media/bake.yaml")
    return {"ok": True, "card": card.name, "media": written}


def stale(card: Path, manifest: dict) -> list[str]:
    """Source files that are still here but changed since `bake`.

    A source that no longer exists is not stale: an applied card keeps only the baked result, and its sources stay
    with the author. What matters is a file that is present and different — that is a picture of yesterday's code.
    """
    changed = []
    sources = manifest.get("sources")
    if not isinstance(sources, dict):
        return ["invalid sources"]
    for rel, digest in sources.items():
        if _lexical_rel(rel) is None:
            changed.append(f"invalid source path: {rel}")
            continue
        try:
            p = _inside(card, card / rel)
            if p.is_file() and _hash(p) != digest:
                changed.append(rel)
        except (BakeError, OSError):
            changed.append(f"invalid source path: {rel}")
    return changed
