#!/usr/bin/env python3
"""Subset the self-hosted webfonts. This is not part of the Astro build.

Pushes to main that change src/content/blog run this through
.github/workflows/fonts.yml, which commits the result and then deploys.
Run it by hand for the other cases below:

    python3 scripts/subset-fonts.py

Pinned tools (install both before running):

    fonttools==4.60.1
    brotli==1.1.0

Re-run this script, then commit public/fonts/ and src/styles/fonts.css, when any of
these change:

- A new character shows up in src/content/blog, in a page/template string, or in
  CSS content / ::before / ::after. The vault syncs markdown into src/content/blog;
  this script reads that tree, it does not watch the vault itself.
- src/utils/date.ts changes how dates are formatted (the zh-CN year/month/day
  suffixes are added because Intl emits them and they are not literals in the
  markdown).
- A font file is upgraded or replaced (Charter, JetBrains Mono, VT323, 仓耳今楷02).
- CSS starts using another weight, a variable-font axis, or an OpenType feature
  (font-feature-settings, font-variant, font-weight other than 400 plus the
  synthetic bold already applied in .prose).
- The Latin unicode-range these families already serve changes. Coverage is the
  intersection of each font with that range. It is not widened, so a character
  the current CSS leaves to the fallback stays on the fallback.

Do not add this script to npm prebuild or to the Astro build.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import brotli
import fontTools
from fontTools.subset import main as subset_main
from fontTools.ttLib import TTFont

REQUIRED_FONTTOOLS = "4.60.1"
REQUIRED_BROTLI = "1.1.0"

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "public" / "fonts"
CSS_PATH = ROOT / "src" / "styles" / "fonts.css"

# The unicode-range Charter and JetBrains Mono already serve. Intersecting with
# this keeps today's fallback behaviour: glyphs outside it stay on the next face.
SERVED_RANGE = (
    "U+0000-00FF, U+0131, U+0152-0153, U+02BB-02BC, U+02C6, U+02DA, U+02DC, "
    "U+2000-206F, U+2074, U+20AC, U+2122, U+2191, U+2193, U+2212, U+2215, "
    "U+FEFF, U+FFFD"
)

# ASCII printable, plus curly quotes, en dash, em dash, and ellipsis.
CORE = set(range(0x20, 0x7F)) | {0x2013, 0x2014, 0x2018, 0x2019, 0x201C, 0x201D, 0x2026}

LATIN_FONTS = (
    {
        "id": "charter-regular",
        "family": "Charter",
        "style": "normal",
        "weight": 400,
        "src": ROOT / "node_modules/charter-webfont/fonts/charter_regular.woff2",
        "features": "*",
        "rename": None,
    },
    {
        "id": "charter-italic",
        "family": "Charter",
        "style": "italic",
        "weight": 400,
        "src": ROOT / "node_modules/charter-webfont/fonts/charter_italic.woff2",
        "features": "*",
        "rename": None,
    },
    {
        "id": "jetbrains-mono-regular",
        "family": '"JetBrains Mono"',
        "style": "normal",
        "weight": 400,
        "src": ROOT / "node_modules/@fontsource/jetbrains-mono/files/jetbrains-mono-latin-400-normal.woff2",
        "features": "*",
        "rename": "jetbrains",
    },
    {
        "id": "jetbrains-mono-italic",
        "family": '"JetBrains Mono"',
        "style": "italic",
        "weight": 400,
        "src": ROOT / "node_modules/@fontsource/jetbrains-mono/files/jetbrains-mono-latin-400-italic.woff2",
        "features": "*",
        "rename": "jetbrains",
    },
    {
        "id": "vt323",
        "family": "VT323",
        "style": "normal",
        "weight": 400,
        "src": ROOT / "fonts/vt323-latin.woff2",
        # Default pyftsubset features. Unused VT323 features (aalt, dlig, ordn,
        # sups, zero) are not in that set; a pixel diff of the masthead matched.
        "features": "default",
        "rename": None,
        "served": None,  # the file is already ASCII-only; keep its cmap
    },
)

TSANGER = ROOT / "fonts/TsangerJinKai02-W04.ttf"


def fail(message: str) -> None:
    raise SystemExit(f"subset-fonts: {message}")


def check_tools() -> None:
    if fontTools.__version__ != REQUIRED_FONTTOOLS:
        fail(f"fonttools {fontTools.__version__} is installed; pin {REQUIRED_FONTTOOLS}")
    if brotli.__version__ != REQUIRED_BROTLI:
        fail(f"brotli {brotli.__version__} is installed; pin {REQUIRED_BROTLI}")


def parse_range(text: str) -> set[int]:
    points: set[int] = set()
    for part in text.split(","):
        part = part.strip().replace("U+", "")
        if not part:
            continue
        if "-" in part:
            start, end = part.split("-")
            points.update(range(int(start, 16), int(end, 16) + 1))
        else:
            points.add(int(part, 16))
    return points


def unicode_range(points: set[int]) -> str:
    ordered = sorted(points)
    if not ordered:
        return ""
    parts: list[str] = []
    start = prev = ordered[0]
    for value in ordered[1:]:
        if value == prev + 1:
            prev = value
            continue
        parts.append(format_span(start, prev))
        start = prev = value
    parts.append(format_span(start, prev))
    return ", ".join(parts)


def format_span(start: int, end: int) -> str:
    if start == end:
        return f"U+{start:04X}"
    return f"U+{start:04X}-{end:04X}"


def font_cmap(path: Path) -> set[int]:
    font = TTFont(path)
    points: set[int] = set()
    for table in font["cmap"].tables:
        if table.isUnicode():
            points.update(table.cmap)
    font.close()
    return points


def collect_codepoints() -> set[int]:
    chunks: list[str] = []
    src = ROOT / "src"
    for path in src.rglob("*"):
        if not path.is_file() or "generated" in path.parts:
            continue
        # Markdown, templates, and CSS. TypeScript comments are not rendered text.
        if path.suffix.lower() not in {".md", ".astro", ".css"}:
            continue
        chunks.append(path.read_text(encoding="utf-8"))
    text = "\n".join(chunks)
    text = re.sub(r"\\([0-9a-fA-F]{4,6})", lambda match: chr(int(match.group(1), 16)), text)
    points = {ord(char) for char in text if ord(char) >= 0x20}
    date_src = (ROOT / "src/utils/date.ts").read_text(encoding="utf-8")
    if "zh-CN" in date_src:
        # Intl.DateTimeFormat zh-CN with year/month/day appends these suffixes.
        points.update(ord(char) for char in "年月日")
    return points


def subset_file(src: Path, dest: Path, points: set[int], features: str) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        dest.unlink()
    unicodes = ",".join(f"U+{point:04X}" for point in sorted(points))
    args = [
        str(src),
        f"--unicodes={unicodes}",
        "--flavor=woff2",
        f"--output-file={dest}",
        "--hinting",
        "--notdef-glyph",
        "--no-notdef-outline",
        "--name-IDs=*",
        "--glyph-names",
    ]
    if features != "default":
        args.append(f"--layout-features={features}")
    subset_main(args)


def renamed_source(src: Path) -> Path:
    """Rename the reserved JetBrains Mono name before subsetting.

    Rewriting the subset afterwards changes the head checksum between runs.
    The CSS font-family stays "JetBrains Mono"; only the name table changes.
    """
    font = TTFont(src)
    font.recalcTimestamp = False
    for record in font["name"].names:
        try:
            value = record.toUnicode()
        except Exception:
            continue
        updated = value.replace("JetBrains Mono", "JBM Web").replace("JetBrainsMono", "JBMWeb")
        if updated != value:
            record.string = updated
    font["head"].checkSumAdjustment = 0
    dest = Path("/tmp") / f"subset-src-{src.name}"
    font.flavor = None
    font["head"].modified = 3688015514
    font["head"].created = 3688015514
    font["head"].checkSumAdjustment = 0
    font.save(dest)
    font.close()
    return dest


def validate(path: Path, expected: set[int], rename: str | None) -> set[int]:
    font = TTFont(path)
    cmap = font.getBestCmap() or {}
    mapped_notdef = [point for point, name in cmap.items() if name == ".notdef" or font.getGlyphID(name) == 0]
    if mapped_notdef:
        font.close()
        fail(f"{path.name} maps {len(mapped_notdef)} codepoints to .notdef")
    actual = set(cmap)
    missing = expected - actual
    extra = actual - expected
    if missing or extra:
        font.close()
        fail(
            f"{path.name} cmap mismatch missing {sorted(missing)[:6]} extra {[hex(p) for p in sorted(extra)[:6]]}"
        )
    if rename == "jetbrains":
        families = []
        for record in font["name"].names:
            if record.nameID in (1, 4, 6, 16):
                try:
                    families.append(record.toUnicode())
                except Exception:
                    continue
        if any("JetBrains Mono" in item or "JetBrainsMono" in item for item in families):
            font.close()
            fail(f"{path.name} reserved name still present: {families}")
        if not any(item == "JBM Web" for item in families):
            font.close()
            fail(f"{path.name} primary name is {families}, expected JBM Web")
    font.close()
    return actual


def face_css(family: str, style: str, weight: int, filename: str, points: set[int]) -> str:
    return f"""@font-face {{
  font-family: {family};
  font-style: {style};
  font-weight: {weight};
  font-display: swap;
  src: url("/fonts/{filename}") format("woff2");
  unicode-range: {unicode_range(points)};
}}"""


def write_css(blocks: list[str]) -> None:
    header = """/* Generated by scripts/subset-fonts.py. Re-run that script instead of editing ranges.
   Charter (Bitstream), JetBrains Mono (OFL, name table renamed to JBM Web), VT323 (OFL),
   and TsangerJinKai02. font-display: swap. Core faces come before extended faces. */

"""
    CSS_PATH.write_text(header + "\n\n".join(blocks) + "\n", encoding="utf-8")


def copy_licenses() -> None:
    charter = ROOT / "node_modules/charter-webfont/LICENSE.fonts.txt"
    jetbrains = ROOT / "node_modules/@fontsource/jetbrains-mono/LICENSE"
    if charter.exists():
        (ROOT / "fonts/Charter-license.txt").write_text(charter.read_text(encoding="utf-8"), encoding="utf-8")
    if jetbrains.exists():
        (ROOT / "fonts/JetBrainsMono-OFL.txt").write_text(jetbrains.read_text(encoding="utf-8"), encoding="utf-8")


def main() -> None:
    check_tools()
    served = parse_range(SERVED_RANGE)
    used = collect_codepoints()
    blocks: list[str] = []
    written: list[tuple[str, int]] = []

    # Rename reserved names before subsetting. Doing it later is not byte-stable.
    prepared = []
    for spec in LATIN_FONTS:
        spec = dict(spec)
        if not spec["src"].exists():
            fail(f"missing source font {spec['src']}")
        if spec["rename"]:
            spec["src"] = renamed_source(spec["src"])
        prepared.append(spec)

    for spec in prepared:
        src = spec["src"]
        if not src.exists():
            fail(f"missing source font {src}")
        cmap = font_cmap(src)
        if spec.get("served") is None and spec["id"] != "vt323":
            keep = cmap & served
        else:
            keep = set(cmap)
        core_points = keep & CORE
        ext_points = keep - CORE
        if not core_points and not ext_points:
            fail(f"{spec['id']} has no glyphs to keep")
        if core_points:
            filename = f"{spec['id']}-core.woff2"
            dest = OUT_DIR / filename
            subset_file(src, dest, core_points, spec["features"])
            validate(dest, core_points, spec["rename"])
            blocks.append(face_css(spec["family"], spec["style"], spec["weight"], filename, core_points))
            written.append((filename, dest.stat().st_size))
        if ext_points:
            filename = f"{spec['id']}-ext.woff2"
            dest = OUT_DIR / filename
            subset_file(src, dest, ext_points, spec["features"])
            validate(dest, ext_points, spec["rename"])
            blocks.append(face_css(spec["family"], spec["style"], spec["weight"], filename, ext_points))
            written.append((filename, dest.stat().st_size))

    if not TSANGER.exists():
        fail(f"missing {TSANGER}")
    tsanger_cmap = font_cmap(TSANGER)
    # Latin stays on Charter. 仓耳今楷 only covers characters Charter's range does not.
    cjk_points = {point for point in used if point > 0xFF and point in tsanger_cmap}
    if not cjk_points:
        fail("no CJK codepoints collected; refusing to write an empty 仓耳今楷 face")
    filename = "tsanger-jinkai02-ext.woff2"
    dest = OUT_DIR / filename
    # Horizontal pages do not use vert/vrt2. Leave the default feature set,
    # which does not include those vertical features.
    subset_file(TSANGER, dest, cjk_points, "")
    validate(dest, cjk_points, None)
    blocks.append(face_css('"TsangerJinKai02"', "normal", 400, filename, cjk_points))
    written.append((filename, dest.stat().st_size))

    # Drop outputs from a previous run that this run did not write.
    keep_names = {name for name, _size in written}
    for old in OUT_DIR.glob("*.woff2"):
        if old.name not in keep_names:
            old.unlink()

    write_css(blocks)
    copy_licenses()
    total = sum(size for _name, size in written)
    print(f"wrote {len(written)} files, {total} bytes")
    for name, size in written:
        print(f"  {size:8}  {name}")
    print(f"css  {CSS_PATH}")
    print(f"cjk codepoints {len(cjk_points)}")


if __name__ == "__main__":
    main()
