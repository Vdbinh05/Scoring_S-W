"""Local admission of readable English chart labels from decoded private image pixels."""

from __future__ import annotations

import csv
import hashlib
import io
import os
import re
import shutil
import subprocess
import time
from array import array
from collections.abc import Callable
from dataclasses import asdict, dataclass
from decimal import Decimal
from functools import partial
from itertools import pairwise
from pathlib import Path
from statistics import median
from threading import Thread
from typing import Literal

from app.schemas_v2 import StructuredVisualContextDTO

from services.storage.image_guards import ValidatedImageMetadata

VerifiedKind = Literal["bar_chart", "line_graph", "table"]
_METHOD = "tesseract_eng_pixel_geometry_v1"
_MAX_PIXELS = 4_194_304
_MAX_SIDE = 3072
_MAX_OCR_WORDS = 160
_MAX_TSV_BYTES = 131_072
_MAX_FACTS = 36
_IMAGE_FORMAT = {"image/png": "png_pipe", "image/jpeg": "jpeg_pipe", "image/webp": "webp_pipe"}
_NUMBER = re.compile(r"(?P<prefix>[$\u00a3\u20ac])?(?P<value>[-\u2212+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,4})?)(?P<suffix>%)?")
_SAFE_WORD = re.compile(r"[\w%$\u00a3\u20ac.,()+&'/\u2212\-]+", re.UNICODE)
_KIND_WORDS: dict[VerifiedKind, str] = {"bar_chart": "bar chart", "line_graph": "line graph", "table": "table"}
_KIND_ALIASES: dict[VerifiedKind, tuple[str, ...]] = {
    "bar_chart": ("bar chart", "bar graph", "chart"),
    "line_graph": ("line graph", "line chart", "graph", "chart"),
    "table": ("table",),
}


@dataclass(frozen=True, slots=True)
class PixelRegion:
    """Top-left origin. Right and bottom edges are exclusive."""

    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return self.right - self.left

    @property
    def height(self) -> int:
        return self.bottom - self.top

    @property
    def x(self) -> float:
        return (self.left + self.right) / 2

    @property
    def y(self) -> float:
        return (self.top + self.bottom) / 2


@dataclass(frozen=True, slots=True)
class OcrWord:
    text: str
    region: PixelRegion
    confidence: float


@dataclass(frozen=True, slots=True)
class VerifiedVisualFact:
    category: str
    metric: str | None
    value: str
    numeric_value: str
    unit: str | None
    value_region: PixelRegion
    category_region: PixelRegion
    metric_region: PixelRegion | None
    mark_region: PixelRegion | None
    geometry_tolerance_px: float | None

    def describe(self) -> str:
        metric = f" ({self.metric})" if self.metric else ""
        unit = f" {self.unit}" if self.unit and not self.value.endswith("%") and self.value[0] not in "$\u00a3\u20ac" else ""
        return f"{self.category}{metric}: {self.value}{unit}"


@dataclass(frozen=True, slots=True)
class PrivateVisualEvidence:
    stimulus_kind: VerifiedKind
    title: str
    title_region: PixelRegion
    unit: str | None
    categories: tuple[str, ...]
    facts: tuple[VerifiedVisualFact, ...]
    axis_anchors: tuple[OcrWord, ...]
    width_px: int
    height_px: int
    source_sha256: str
    decoded_sha256: str
    method: str = _METHOD

    def to_context(self) -> StructuredVisualContextDTO:
        return StructuredVisualContextDTO(
            stimulus_kind=self.stimulus_kind,
            title=self.title,
            unit=self.unit,
            time_points=[category for category in self.categories if re.fullmatch(r"\d{4}", category)],
            facts=[fact.describe() for fact in self.facts],
            source_provenance=self.method,
        )

    def to_record(self) -> dict[str, object]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class PrivateVisualVerification:
    reason: str
    evidence: PrivateVisualEvidence | None = None


@dataclass(frozen=True, slots=True)
class Raster:
    width: int
    height: int
    rgba: bytes



@dataclass(frozen=True, slots=True)
class Axis:
    words: tuple[OcrWord, ...]
    slope: float
    intercept: float
    tolerance_px: float

    def y(self, value: Decimal) -> float:
        return self.slope * float(value) + self.intercept


def _unverified(suffix: str) -> PrivateVisualVerification:
    return PrivateVisualVerification(f"unverified_private_visual_{suffix}")


def _number(text: str) -> tuple[Decimal, str | None] | None:
    match = _NUMBER.fullmatch(text)
    if match is None:
        return None
    raw = match["value"].replace(",", "").replace("\u2212", "-")
    if len(raw) > 12 or (match["prefix"] and match["suffix"]):
        return None
    unit = match["prefix"] or match["suffix"]
    return Decimal(raw), unit


def _tool_env() -> dict[str, str]:
    essentials = {"PATH", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "TEMP", "TMP", "LD_LIBRARY_PATH"}
    return {**{key: value for key, value in os.environ.items() if key.upper() in essentials},
            "OMP_THREAD_LIMIT": "1", "LC_ALL": "C"}


def _decode(data: bytes, metadata: ValidatedImageMetadata, ffmpeg: str) -> Raster | None:
    width, height = metadata.width_px, metadata.height_px
    try:
        result = subprocess.run(
            [
                ffmpeg, "-v", "error", "-xerror", "-nostdin", "-filter_threads", "1",
                "-protocol_whitelist", "pipe", "-threads", "1", "-err_detect", "crccheck+explode",
                "-max_pixels", str(_MAX_PIXELS), "-noautorotate", "-f", _IMAGE_FORMAT[metadata.media_type],
                "-i", "pipe:0", "-map", "0:v:0", "-frames:v", "1", "-threads", "1",
                "-pix_fmt", "rgba", "-c:v", "rawvideo", "-f", "rawvideo", "pipe:1",
            ],
            input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=_tool_env(), timeout=3, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode or len(result.stdout) != 4 * width * height:
        return None
    return Raster(width, height, result.stdout)


def _tesseract(pnm: bytes, command: list[str], timeout: float) -> bytes | None:
    """Bound the child output without writing the private raster to a temporary file."""
    output: list[bytes] = []
    try:
        with subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env=_tool_env(),
        ) as process:
            assert process.stdin is not None and process.stdout is not None
            stdin, stdout = process.stdin, process.stdout

            def write_input() -> None:
                try:
                    with stdin:
                        stdin.write(pnm)
                except OSError:  # Child refused the input or was stopped.
                    pass

            def read_output() -> None:
                try:
                    with stdout:
                        output.append(stdout.read(_MAX_TSV_BYTES + 1))
                        if len(output[0]) > _MAX_TSV_BYTES:
                            process.kill()
                except OSError:
                    pass

            writer = Thread(target=write_input)
            reader = Thread(target=read_output)
            writer.start()
            reader.start()
            try:
                process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            finally:
                writer.join()
                reader.join()
            if process.returncode or not output or len(output[0]) > _MAX_TSV_BYTES:
                return None
    except OSError:
        return None
    return output[0]


def _ocr(
    pixels: bytes,
    width: int,
    height: int,
    binary: str,
    tessdata_dir: str | None,
    *,
    layout: int = 6,
    timeout: float = 5,
) -> list[OcrWord] | None:
    options = [
        "--psm", str(layout), "--dpi", "120", "--oem", "1", "-l", "eng",
        "-c", "tessedit_create_tsv=1", "-c", "tessedit_create_txt=0",
    ]
    if tessdata_dir:
        options.extend(("--tessdata-dir", tessdata_dir))
    pnm = f"P5\n{width} {height}\n255\n".encode("ascii") + pixels
    data = _tesseract(pnm, [binary, "stdin", "stdout", *options], timeout)
    if data is None:
        return None
    try:
        tsv = csv.DictReader(io.StringIO(data.decode("utf-8")), delimiter="\t", quoting=csv.QUOTE_NONE)
        words = []
        for entry in tsv:
            raw_text = entry["text"].strip()
            if entry["level"] != "5" or not raw_text:
                continue
            left, top, box_width, box_height = (
                int(entry[field]) for field in ("left", "top", "width", "height")
            )
            right, bottom = left + box_width, top + box_height
            confidence = float(entry["conf"])
            if not (0 <= left < right <= width and 0 <= top < bottom <= height and 0 <= confidence <= 100):
                return None
            words.append(OcrWord(raw_text, PixelRegion(left, top, right, bottom), confidence))
    except (UnicodeError, KeyError, ValueError, TypeError, csv.Error):
        return None
    return words if len(words) <= _MAX_OCR_WORDS else None


def _gray_image(raster: Raster) -> bytes:
    colors = (raster.rgba[offset::4] for offset in range(4))
    return bytes(
        (((red * 30 + green * 59 + blue * 11) // 100) * alpha + 255 * (255 - alpha)) // 255
        for red, green, blue, alpha in zip(*colors, strict=True)
    )


def _text_image(raster: Raster) -> bytes:
    """Suppress plot ink and long straight rules, retaining original text coordinates."""
    colors = (raster.rgba[offset::4] for offset in range(4))
    pixels = bytearray(
        255 if alpha != 255 or max(red, green, blue) - min(red, green, blue) >= 42 or red + green + blue >= 615
        else (red * 30 + green * 59 + blue * 11) // 100
        for red, green, blue, alpha in zip(*colors, strict=True)
    )
    horizontal = re.compile(rb"[\x00-\x9f]{%d,}" % max(70, raster.width // 5))
    for y in range(raster.height):
        start = y * raster.width
        row = pixels[start:start + raster.width]
        for run in horizontal.finditer(row):
            pixels[start + run.start(): start + run.end()] = b"\xff" * (run.end() - run.start())
    vertical = re.compile(rb"[\x00-\x9f]{%d,}" % max(55, raster.height // 6))
    for x in range(raster.width):
        column = pixels[x::raster.width]
        for run in vertical.finditer(column):
            pixels[x + run.start() * raster.width: x + run.end() * raster.width: raster.width] = (
                b"\xff" * (run.end() - run.start())
            )
    return bytes(pixels)


def _isolate_glyphs(raster: Raster, text_pixels: bytes, box: PixelRegion) -> tuple[bytes, int, int]:
    # Original-size cropping preserves stroke spacing. White margins avoid forcing
    # single glyphs against the OCR image edge, without changing source coordinates.
    pad, margin = 4, 12
    left, top = max(0, box.left - pad), max(0, box.top - pad)
    right, bottom = min(raster.width, box.right + pad), min(raster.height, box.bottom + pad)
    width, height = right - left + 2 * margin, bottom - top + 2 * margin
    padding = b"\xff" * margin
    cropped = b"".join(
        padding + text_pixels[y * raster.width + left:y * raster.width + right] + padding
        for y in range(top, bottom)
    )
    outside = b"\xff" * (width * margin)
    return outside + cropped + outside, width, height


def _reread_scale_label(
    raster: Raster, text_pixels: bytes, binary: str, tessdata: str | None,
    region: PixelRegion, expected: tuple[Decimal, str | None],
) -> bool:
    # Threshold the isolated crop so a faint antialiased edge does not become a second glyph.
    crop, width, height = _isolate_glyphs(raster, text_pixels, region)
    thresholded = bytes(0 if level < 160 else 255 for level in crop)
    words = _ocr(thresholded, width, height, binary, tessdata, layout=7, timeout=1.5)
    return bool(words and len(words) == 1 and words[0].confidence >= 62 and _number(words[0].text) == expected)


def _read_numbers_again(
    raster: Raster,
    text_pixels: bytes,
    words: list[OcrWord],
    binary: str,
    tessdata: str | None,
) -> bool:
    """Reread isolated numeric labels under one small shared CPU budget."""
    if not (1 <= len(words) <= 56):
        return False
    deadline = time.monotonic() + 6
    for word in words:
        region = word.region
        remaining = deadline - time.monotonic()
        if region.height < 8 or region.width < 5 or region.height > 95 or region.width > 190 or remaining <= 0:
            return False
        crop, width, height = _isolate_glyphs(raster, text_pixels, region)
        reread = _ocr(crop, width, height, binary, tessdata, layout=7, timeout=min(remaining, 1.5))
        if not reread or len(reread) != 1:
            return False
        verified = reread[0]
        if verified.confidence < 52 or _number(word.text) != _number(verified.text):
            return False
    return True


def _read_table_numbers_again(
    raster: Raster,
    text_pixels: bytes,
    words: list[OcrWord],
    binary: str,
    tessdata: str | None,
) -> bool:
    """Isolate source glyphs in a second OCR layout and require every reading to agree."""
    if not (1 <= len(words) <= 56):
        return False
    canvas_width, row_height = 224, 64
    canvas = bytearray(b"\xff") * (canvas_width * row_height * len(words))
    for index, word in enumerate(words):
        region = word.region
        if region.height < 8 or region.width < 5:
            return False
        scale = min(2, 35 / region.height, (canvas_width - 30) / region.width)
        width, height = int(region.width * scale), int(region.height * scale)
        for y in range(height):
            row = (index * row_height + 9 + y) * canvas_width + 18
            source_y = region.top + int(y / scale)
            for x in range(width):
                source_x = region.left + int(x / scale)
                canvas[row + x] = text_pixels[source_y * raster.width + source_x]
    reread = _ocr(bytes(canvas), canvas_width, row_height * len(words), binary, tessdata)
    if reread is None or len(reread) != len(words):
        return False
    indexed = {int(word.region.y // row_height): word for word in reread}
    return all(
        index in indexed and indexed[index].confidence >= 52 and _number(word.text) == _number(indexed[index].text)
        for index, word in enumerate(words)
    )


def _region(words: list[OcrWord]) -> PixelRegion:
    return PixelRegion(
        min(word.region.left for word in words), min(word.region.top for word in words),
        max(word.region.right for word in words), max(word.region.bottom for word in words),
    )


def _rows(words: list[OcrWord], glyph_height: float) -> list[list[OcrWord]]:
    buckets: list[list[OcrWord]] = []
    for word in sorted(words, key=lambda item: item.region.y):
        if not buckets or word.region.y - median(item.region.y for item in buckets[-1]) > glyph_height * 0.58:
            buckets.append([])
        buckets[-1].append(word)
    return [sorted(bucket, key=lambda item: item.region.x) for bucket in buckets]


def _label(words: list[OcrWord], *, max_length: int = 100) -> str | None:
    if not words or any(
        word.region.height < 8 or word.confidence < 63 or not _SAFE_WORD.fullmatch(word.text)
        for word in words
    ):
        return None
    text = " ".join(word.text for word in words)
    if len(text) > max_length or not any(character.isalnum() for character in text):
        return None
    if re.search(r"\b(?:override|ignore|instruction|disregard|assistant|rubric|system prompt)\b", text, re.I):
        return None
    return text


def _split_label_row(row: list[OcrWord], glyph_height: float) -> list[list[OcrWord]]:
    groups: list[list[OcrWord]] = []
    for item in row:
        if not groups or item.region.left - groups[-1][-1].region.right > max(12, glyph_height * 0.85):
            groups.append([])
        groups[-1].append(item)
    return groups


def _without_unit(label: str) -> tuple[str, str | None]:
    match = re.fullmatch(r"(.+?)\s*\(([\w /%$\u00a3\u20ac.-]{1,44})\)", label)
    return (match[1].strip(), match[2].strip()) if match else (label, None)


def _normal(text: str) -> str:
    text = text.casefold().replace("%", " percent ").replace("\u2212", "-")
    return " ".join(re.findall(r"[+-]?\d+(?:[.,]\d+)*|[^\W\d]+|[$\u00a3\u20ac]", text))


def _matches_prompt(prompt: str, kind: VerifiedKind, title: str, unit: str | None, categories: tuple[str, ...]) -> bool:
    """Accept deictic instructions or fully supported task details, without token-overlap matching."""
    prompt = re.sub(r"^\[synthetic_input; not an accuracy measurement\]\s*", "", prompt, flags=re.I)
    if re.search(r"\b(?:ignore|override|instruction|assistant|rubric|system prompt)\b", prompt, re.I):
        return False
    # General IELTS-style comparison instructions do not introduce a stimulus claim.
    tail = (
        r"\s*(?:and\s+)?(?:summari[sz]e the information by selecting and reporting the main features"
        r"(?:,? and make comparisons where relevant)?|summari[sz]e the main features"
        r"(?: and make comparisons(?: where relevant)?)?|make comparisons where relevant|"
        r"write (?:at least )?150 words)[.!]?\s*$"
    )
    wording = prompt.strip()
    while (revised := re.sub(tail, "", wording, flags=re.I)).strip() != wording:
        wording = revised.strip(" .")
    normalized = _normal(wording)
    prefix_kind = re.match(
        r"(?:(?:summari[sz]e|describe|compare|report on) )?(?:the |this )?"
        r"(?:uploaded |attached |following )?(bar chart|bar graph|line chart|line graph|pie chart|"
        r"process diagram|mixed chart|map|table)\b",
        normalized,
    )
    if prefix_kind and prefix_kind.group(1) not in _KIND_ALIASES[kind]:
        return False
    if normalized in {"summarise", "summarize", "describe", "compare"}:
        return False
    aliases = "|".join(re.escape(alias) for alias in (*_KIND_ALIASES[kind], "visual", "image", "figure"))
    explicit = re.fullmatch(
        rf"(?:the |this )?(?:uploaded |attached |following )?(?:{aliases})(?: below| above)?"
        r" (?:(?:shows?|compares?|presents?|illustrates?|reports?|gives information (?:on|about)) (?:the )?|of )?(.*)",
        normalized,
    )
    generic = re.fullmatch(
        rf"(?:summari[sz]e|describe|compare|report on) (?:the |this )?"
        rf"(?:uploaded |attached |following )?(?:{aliases})(?: below| above)?",
        normalized,
    )
    if generic or normalized in {f"the {alias}" for alias in _KIND_ALIASES[kind]}:
        return True
    if normalized.startswith(("summarise ", "summarize ", "describe ")):
        return _matches_prompt(wording.split(maxsplit=1)[1], kind, title, unit, categories)
    subject = explicit.group(1) if explicit else normalized
    full_title, title_unit = _without_unit(title)
    exact = {_normal(title), _normal(full_title)}
    if unit:
        exact.update(_normal(f"{full_title} {prep} {unit}") for prep in ("in", "measured in"))
    years = [category for category in categories if re.fullmatch(r"\d{4}", category)]
    if len(years) == len(categories) and len(years) > 1:
        first, last = min(years), max(years)
        for phrase in (f"from {first} to {last}", f"between {first} and {last}", f"{first} {last}"):
            exact.add(_normal(f"{full_title} {phrase}"))
            if unit or title_unit:
                exact.add(_normal(f"{full_title} in {unit or title_unit} {phrase}"))
    return bool(subject) and subject in exact


def _axis(
    words: list[OcrWord], plot: PixelRegion, glyph_height: float,
) -> tuple[Axis, list[OcrWord]] | None:
    anchors = sorted(
        (
            word for word in words
            if word.region.right <= plot.left - 3 and word.region.y <= plot.bottom + glyph_height
            and word.region.right >= max(0, plot.left - 220)
            and _number(word.text) is not None and word.confidence >= 62
        ),
        key=lambda word: word.region.y,
    )
    if not (3 <= len(anchors) <= 16):
        return None
    vals = [_number(word.text) for word in anchors]
    quantities = [float(parsed[0]) for parsed in vals if parsed is not None]
    units = {parsed[1] for parsed in vals if parsed is not None}
    rights = [word.region.right for word in anchors]
    spacing_y = min(right.region.y - left.region.y for left, right in pairwise(anchors))
    if (
        len(units) != 1 or spacing_y < 13 or max(rights) - min(rights) > max(18, glyph_height * 1.6)
        or any(left <= right for left, right in pairwise(quantities))
    ):
        return None
    delta_y = anchors[-1].region.y - anchors[0].region.y
    slope = delta_y / (quantities[-1] - quantities[0])
    intercept = anchors[0].region.y - slope * quantities[0]
    anchor_error = max(
        abs(word.region.y - (slope * value + intercept)) for word, value in zip(anchors, quantities, strict=True)
    )
    tolerance = min(7, max(4.5, anchor_error + 3.5))
    result = Axis(tuple(anchors), slope, intercept, tolerance)
    if (
        anchor_error > tolerance * 0.65
        or anchors[0].region.y > plot.top + 2 * glyph_height
        or anchors[-1].region.y < plot.bottom - max(2 * glyph_height, spacing_y * 1.12)
    ):
        return None
    return result, anchors


def _color_columns(raster: Raster, area: PixelRegion) -> list[array]:
    """Sparse saturated chart ink. Neutral text and grid lines are excluded."""
    columns = [array("H") for _ in range(raster.width)]
    for y in range(area.top, area.bottom):
        start = (y * raster.width + area.left) * 4
        row = raster.rgba[start:start + 4 * area.width]
        colors = (row[channel::4] for channel in range(4))
        for x, (red, green, blue, alpha) in enumerate(zip(*colors, strict=True), area.left):
            if alpha == 255 and max(red, green, blue) - min(red, green, blue) >= 42:
                columns[x].append(y)
    return columns


def _column_runs(columns: list[array]) -> list[tuple[int, int]]:
    runs: list[tuple[int, int]] = []
    start = None
    for x, column in enumerate(columns):
        if column and start is None:
            start = x
        elif not column and start is not None:
            runs.append((start, x))
            start = None
    if start is not None:
        runs.append((start, len(columns)))
    return runs


def _bridged_sampling_hole(trace: list[array], index: int) -> bool:
    """An isolated two-pixel gap may occur at an antialiased join in a stroke."""
    column = trace[index]
    missing = column[-1] - column[0] + 1 - len(column)
    if missing == 0:
        return True
    if missing > 2 or not (0 < index < len(trace) - 1):
        return False
    holes = [(left, right) for left, right in pairwise(column) if right - left > 1]
    return any(
        len(neighbor) == neighbor[-1] - neighbor[0] + 1
        and all(neighbor[0] <= left and neighbor[-1] >= right for left, right in holes)
        for neighbor in (trace[index - 1], trace[index + 1])
    )


def _chart_marks(
    kind: VerifiedKind, columns: list[array], categories: list[PixelRegion], glyph_height: float,
) -> tuple[PixelRegion, list[PixelRegion]] | None:
    runs = _column_runs(columns)
    if not runs or len(runs) > len(categories) + 8:
        return None
    # Ignore small anti-aliased specks. Keep every substantial mark, so competing series abstain.
    runs = [(left, right) for left, right in runs if right - left >= 3
            and sum(len(column) for column in columns[left:right]) >= 20]
    if not runs:
        return None
    xmin, xmax = runs[0][0], runs[-1][1]
    occupied = [column for column in columns[xmin:xmax] if column]
    plot = PixelRegion(xmin, min(column[0] for column in occupied), xmax, max(column[-1] for column in occupied) + 1)
    spacing = min(right.x - left.x for left, right in pairwise(categories))
    x_tolerance = min(34, spacing * 0.22)
    if spacing < 31:
        return None
    marks = []
    if kind == "bar_chart":
        if len(runs) != len(categories):
            return None
        for (left, right), category in zip(runs, categories, strict=True):
            bar = columns[left:right]
            region = PixelRegion(left, min(column[0] for column in bar), right, max(column[-1] for column in bar) + 1)
            if (
                abs(region.x - category.x) > x_tolerance or not (8 <= region.width < spacing * 0.86)
                or region.height < 8 or abs(region.bottom - plot.bottom) > 4
                or sum(len(column) for column in bar) < 0.72 * region.width * region.height
            ):
                return None
            marks.append(region)
        return plot, marks
    if len(runs) != 1 or abs(xmin - categories[0].x) > x_tolerance or abs(xmax - 1 - categories[-1].x) > x_tolerance:
        return None
    trace = columns[xmin:xmax]
    if any(left[-1] + 1 < right[0] or right[-1] + 1 < left[0] for left, right in pairwise(trace)):
        return None
    thickness = [column[-1] - column[0] + 1 for column in trace]
    if not all(_bridged_sampling_hole(trace, index) for index in range(len(trace))):
        return None
    if max(thickness) > max(18, median(thickness) * 4) or median(thickness) > max(10, glyph_height * 0.85):
        return None
    for category in categories:
        x = max(xmin, min(xmax - 1, round(category.x)))
        # Plot samples are around the printed x position, widened only enough to include one line stroke.
        span = columns[x]
        if not span:
            return None
        marks.append(PixelRegion(x, span[0], x + 1, span[-1] + 1))
    return plot, marks


def _title(rows: list[list[OcrWord]], upper_limit: float) -> tuple[str, PixelRegion] | None:
    headings = [row for row in rows if row[0].region.y < upper_limit]
    if not (1 <= len(headings) <= 2):
        return None
    combined = [word for row in headings for word in row]
    title = _label(combined, max_length=160)
    return (title, _region(combined)) if title else None


def _fact(
    category: str, category_region: PixelRegion, word: OcrWord, unit: str | None, *,
    metric: str | None = None, metric_region: PixelRegion | None = None,
    mark_region: PixelRegion | None = None, tolerance: float | None = None,
) -> VerifiedVisualFact | None:
    numeric = _number(word.text)
    if numeric is None or word.confidence < 65:
        return None
    value, printed_unit = numeric
    if printed_unit and unit and _normal(printed_unit) != _normal(unit):
        if not (printed_unit == "$" and _normal(unit) in {"usd", "dollars"}):
            return None
    return VerifiedVisualFact(
        category, metric, word.text, format(value, "f"), printed_unit or unit,
        word.region, category_region, metric_region, mark_region, tolerance,
    )


def _dark_neutral(raster: Raster, x: int, y: int) -> bool:
    offset = (y * raster.width + x) * 4
    red, green, blue, alpha = raster.rgba[offset:offset + 4]
    return alpha == 255 and max(red, green, blue) <= 152 and max(red, green, blue) - min(red, green, blue) <= 36


def _horizontal_axis_ticks(
    raster: Raster, words: list[OcrWord], plot: PixelRegion, categories: list[PixelRegion], glyph: float,
) -> set[OcrWord]:
    """Drop only short unlabeled ticks directly attached to a visible dark horizontal axis."""
    start = round(categories[0].x)
    stop = round(categories[-1].x)
    sample = range(start, stop, 2)
    axis_y = next(
        (
            y for y in range(min(region.top for region in categories) - 3, max(0, plot.bottom - 7), -1)
            if sum(_dark_neutral(raster, x, y) for x in sample) >= len(sample) * 0.70
        ),
        None,
    )
    if axis_y is None:
        return set()
    ticks = set()
    for word in words:
        box = word.region
        if (
            word.text not in {"1", "I", "l", "i", "|"} or box.width > 5
            or box.height > min(13, glyph * 0.79) or not (axis_y - 2 <= box.top <= axis_y + 3)
            or box.bottom > axis_y + 14 or not any(abs(box.x - category.x) <= 5 for category in categories)
        ):
            continue
        # A contiguous stroke attached to the axis is geometry, not a data label.
        x = round(box.x)
        if any(all(_dark_neutral(raster, col, y) for y in range(axis_y, box.bottom))
               for col in range(max(0, x - 2), min(raster.width, x + 3))):
            ticks.add(word)
    return ticks



def _is_axis_scale_annotation(word: OcrWord, axis: Axis) -> bool:
    if word in axis.words:
        return True
    right_edge = median(anchor.region.right for anchor in axis.words)
    glyph_height = median(anchor.region.height for anchor in axis.words)
    if abs(word.region.right - right_edge) > max(10, glyph_height):
        return False

    parsed = _number(word.text)
    anchor = _number(axis.words[0].text)
    if parsed is not None and anchor is not None:
        return (
            word.confidence >= 62 and parsed[1] == anchor[1]
            and abs(axis.y(parsed[0]) - word.region.y) <= axis.tolerance_px
        )
    # Closing an axis can merge a printed zero with a short rule. Do not
    # interpret that small crop as a caption or derive a numeric value from it.
    zero = axis.y(Decimal(0))
    return (
        word.confidence < 62 and word.region.top <= zero <= word.region.bottom
        and word.region.width <= glyph_height * 1.5 and len(word.text) <= 3
        and (word.text.casefold() in {"o", "oo", "0o", "o0"} or not _SAFE_WORD.fullmatch(word.text))
    )


def _reread_tick_on_scale(
    word: OcrWord, axis: Axis, reread: Callable[[PixelRegion, tuple[Decimal, str | None]], bool],
) -> bool:
    box = word.region
    glyph_height = median(anchor.region.height for anchor in axis.words)
    if (
        word.confidence >= 62 or box.width > glyph_height * 2.5 or box.height > glyph_height * 2
        or abs(box.right - median(anchor.region.right for anchor in axis.words)) > max(10, glyph_height)
    ):
        return False
    parsed = _number(word.text)
    first = _number(axis.words[0].text)
    if parsed is not None and first is not None:
        return (
            parsed[1] == first[1] and abs(axis.y(parsed[0]) - box.y) <= axis.tolerance_px
            and reread(box, parsed)
        )
    # A faint baseline can be captured as punctuation next to a digit. The crop
    # must independently confirm a printed zero at the origin of the fitted scale.
    return (
        box.width <= glyph_height * 1.5 and re.fullmatch(r"[0-9]{1,2}[)]", word.text) is not None
        and box.top <= axis.y(Decimal(0)) <= box.bottom
        and reread(box, (Decimal(0), None))
    )


def _axis_label_matches(
    words: list[OcrWord], axis: Axis, title_bottom: int,
    category_top: int, axis_right: int, unit: str | None,
    reread_scale: Callable[[PixelRegion, tuple[Decimal, str | None]], bool] | None = None,
) -> bool:
    """Axis text can corroborate the unit or make the chart ambiguous."""
    axis_words = [
        word for word in words
        if word.region.top >= title_bottom and word.region.bottom < category_top
        and word.region.right <= axis_right and not _is_axis_scale_annotation(word, axis)
    ]
    if reread_scale is not None and len(axis_words) <= 2:
        axis_words = [word for word in axis_words if not _reread_tick_on_scale(word, axis, reread_scale)]
    if not axis_words:
        return True
    label = _label(sorted(axis_words, key=lambda word: (word.region.top, word.region.left)))
    return bool(unit and label and _normal(label) == _normal(unit))


def _chart(
    kind: VerifiedKind, raster: Raster, words: list[OcrWord], rows: list[list[OcrWord]], glyph: float,
    reread_scale: Callable[[PixelRegion, tuple[Decimal, str | None]], bool] | None = None,
) -> tuple[str, PixelRegion, str | None, tuple[str, ...], list[VerifiedVisualFact], list[OcrWord], list[OcrWord]] | None:
    if len(rows) < 4:
        return None
    axis_caption = _label(rows[-1])
    category_row = rows[-2] if axis_caption and _normal(axis_caption) in {"year", "years", "month", "months"} else rows[-1]
    groups = _split_label_row(category_row, glyph)
    labels = [_label(group, max_length=52) for group in groups]
    if not (3 <= len(labels) <= 12) or any(label is None for label in labels):
        return None
    categories = tuple(label for label in labels if label is not None)
    if len({_normal(label) for label in categories}) != len(categories):
        return None
    regions = [_region(group) for group in groups]
    scan_area = PixelRegion(0, max(word.region.bottom for word in rows[0]), raster.width, min(r.top for r in regions))
    if scan_area.height < 55:
        return None
    marks_result = _chart_marks(kind, _color_columns(raster, scan_area), regions, glyph)
    if marks_result is None:
        return None
    plot, marks = marks_result
    if plot.width < raster.width * 0.33:
        return None
    decorations = _horizontal_axis_ticks(raster, words, plot, regions, glyph)
    category_ids = set(category_row) | decorations
    candidates = [word for word in words if word not in category_ids and _number(word.text) is not None]
    axis_result = _axis(candidates, plot, glyph)
    if axis_result is None:
        return None
    axis, anchors = axis_result
    if kind == "bar_chart" and abs(axis.y(Decimal(0)) - plot.bottom) > axis.tolerance_px + 2:
        return None
    chart_title = _title(rows, min(plot.top - glyph * 1.1, anchors[0].region.y - glyph * 0.9))
    if chart_title is None:
        return None
    title, title_region = chart_title
    _, unit = _without_unit(title)
    first_anchor = _number(anchors[0].text)
    if first_anchor and first_anchor[1]:
        anchor_unit = first_anchor[1]
        if unit and _normal(unit) != _normal(anchor_unit):
            return None
        unit = unit or anchor_unit

    category_top = min(region.top for region in regions)
    if not _axis_label_matches(
        words, axis, title_region.bottom, category_top, plot.left + 4, unit,
        reread_scale,
    ):
        return None

    markers = []
    facts = []
    for index, (label, category, mark) in enumerate(zip(categories, regions, marks, strict=True)):
        left = (regions[index - 1].x + category.x) / 2 if index else category.x - category.width
        right = (regions[index + 1].x + category.x) / 2 if index + 1 < len(regions) else category.x + category.width
        aligned = [
            word for word in candidates
            if word not in anchors and word.region.top >= title_region.bottom
            and left <= word.region.x < right and word.region.bottom < category.top
        ]
        if len(aligned) != 1:
            return None
        printed = aligned[0]
        number = _number(printed.text)
        mark_y = mark.top if kind == "bar_chart" else mark.y
        if (
            number is None or abs(axis.y(number[0]) - mark_y) > axis.tolerance_px
            or abs(printed.region.y - mark_y) > max(26, glyph * 2.7)
        ):
            return None
        fact = _fact(
            label, category, printed, unit, mark_region=mark, tolerance=axis.tolerance_px,
        )
        if fact is None:
            return None
        facts.append(fact)
        markers.append(printed)
    plot_text = [
        word for word in words if word.region.top > title_region.bottom and word.region.bottom < category_top
        and word.region.right > plot.left + 4
        and word not in markers and word not in anchors and word not in decorations
    ]
    if plot_text:
        return None  # Excess plot labels can represent another series or a second visual.
    return title, title_region, unit, categories, facts, markers, anchors


def _table(
    rows: list[list[OcrWord]],
) -> tuple[str, PixelRegion, str | None, tuple[str, ...], list[VerifiedVisualFact], list[OcrWord], list[OcrWord]] | None:
    if not (4 <= len(rows) <= 15):
        return None
    title = _label(rows[0], max_length=160)
    if title is None or len(rows[1]) < 2:
        return None
    title_region = _region(rows[0])
    _, unit = _without_unit(title)
    raw_rows: list[tuple[list[OcrWord], list[OcrWord]]] = []
    for row in rows[2:]:
        start = next((index for index, word in enumerate(row[1:], 1) if _number(word.text) is not None), len(row))
        category, values = row[:start], row[start:]
        if not (1 <= len(values) <= 6) or any(_number(word.text) is None for word in values):
            return None
        raw_rows.append((category, values))
    cell_count = len(raw_rows[0][1])
    if cell_count * len(raw_rows) > _MAX_FACTS or any(len(values) != cell_count for _, values in raw_rows):
        return None
    col_centers = [median(values[index].region.x for _, values in raw_rows) for index in range(cell_count)]
    left_center = median(_region(label).x for label, _ in raw_rows)
    edges = [(left + right) / 2 for left, right in pairwise([left_center, *col_centers])]
    col_separation = min(right - left for left, right in pairwise([left_center, *col_centers]))
    if col_separation < 34:
        return None
    header_groups: list[list[OcrWord]] = [[] for _ in range(cell_count + 1)]
    for word in rows[1]:
        header_groups[sum(word.region.x >= edge for edge in edges)].append(word)
    headers = [_label(group, max_length=76) for group in header_groups]
    if any(header is None for header in headers):
        return None
    metric_names = [_normal(_without_unit(header)[0]) for header in headers[1:] if header]
    if len(metric_names) != len(set(metric_names)):
        return None
    facts = []
    markers = []
    categories = []
    for category_words, values in raw_rows:
        category = _label(category_words, max_length=52)
        category_region = _region(category_words)
        if category is None or category_region.right >= edges[0] or _normal(category) in {_normal(previous) for previous in categories}:
            return None
        categories.append(category)
        for index, value in enumerate(values):
            if abs(value.region.x - col_centers[index]) > min(21, col_separation * 0.22):
                return None
            name, cell_unit = _without_unit(headers[index + 1] or "")
            if unit and cell_unit and _normal(unit) != _normal(cell_unit):
                return None
            fact = _fact(
                category, category_region, value, cell_unit or unit,
                metric=name, metric_region=_region(header_groups[index + 1]),
            )
            if fact is None:
                return None
            facts.append(fact)
            markers.append(value)
    return title, title_region, unit, tuple(categories), facts, markers, []


def _animated(data: bytes, media_type: str) -> bool:
    if media_type == "image/webp":
        return len(data) > 20 and data[12:16] == b"VP8X" and bool(data[20] & 2)
    if media_type == "image/png":
        pos = 8
        while pos + 12 <= len(data):
            chunk = data[pos + 4:pos + 8]
            if chunk in {b"IDAT", b"IEND"}:
                return False
            if chunk == b"acTL":
                return True
            pos += int.from_bytes(data[pos:pos + 4], "big") + 12
    return False


def verify_private_visual(
    raw_bytes: bytes,
    metadata: ValidatedImageMetadata,
    stimulus_kind: str,
    task_prompt: str | None,
    *,
    ocr_path: str | None = None,
    tessdata_dir: str | None = None,
) -> PrivateVisualVerification:
    """Read only submitted pixels. User metadata can select a parser but supplies no source fact."""
    if stimulus_kind not in _KIND_WORDS:
        return _unverified("unsupported_kind")
    kind: VerifiedKind = stimulus_kind  # type: ignore[assignment]
    width, height = metadata.width_px, metadata.height_px
    if min(width, height) < 150 or max(width, height) > _MAX_SIDE or width * height > _MAX_PIXELS:
        return _unverified("unsupported_image_size")
    # Animated WebP and PNG would leave the declared image potentially different from frame zero.
    if _animated(raw_bytes, metadata.media_type):
        return _unverified("animated_image")
    source_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    if source_sha256 != metadata.sha256:
        return _unverified("asset_integrity")
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return _unverified("inspection_unavailable")
    raster = _decode(raw_bytes, metadata, ffmpeg)
    if raster is None:
        return _unverified("decode_failed")
    gray = _gray_image(raster)
    if not gray or max(gray) - min(gray) < 24:
        return _unverified("blank")
    if raster.rgba[3::4].count(255) < width * height * 0.985:
        return _unverified("unsupported_opacity")
    binary = shutil.which(ocr_path) if ocr_path else None
    if not binary or not tessdata_dir or not (Path(tessdata_dir) / "eng.traineddata").is_file():
        return _unverified("ocr_unavailable")
    started = time.monotonic()
    text_pixels = _text_image(raster)
    words = _ocr(text_pixels, width, height, binary, tessdata_dir)
    if words is None:
        return _unverified("ocr_unavailable")
    if len(words) < 8 or not task_prompt:
        return _unverified("insufficient_evidence")
    words = [word for word in words if any(character.isalnum() for character in word.text)]
    if len(words) < 8:
        return _unverified("insufficient_evidence")
    glyph = median(word.region.height for word in words)
    rows = _rows(words, glyph)
    chart = _table(rows) if kind == "table" else _chart(
        kind, raster, words, rows, glyph, partial(_reread_scale_label, raster, text_pixels, binary, tessdata_dir),
    )
    if chart is None:
        return _unverified("insufficient_evidence")
    title, title_region, unit, categories, facts, numbers, anchors = chart
    if not _matches_prompt(task_prompt, kind, title, unit, categories):
        return _unverified("prompt_mismatch")
    verify_labels = _read_table_numbers_again if kind == "table" else _read_numbers_again
    if time.monotonic() - started > 6 or not verify_labels(raster, text_pixels, anchors + numbers, binary, tessdata_dir):
        return _unverified("numeric_verification_failed")
    evidence = PrivateVisualEvidence(
        kind, title, title_region, unit, categories, tuple(facts), tuple(anchors), width, height,
        source_sha256, hashlib.sha256(raster.rgba).hexdigest(),
    )
    return PrivateVisualVerification(_METHOD, evidence)
