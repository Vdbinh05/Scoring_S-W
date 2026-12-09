"""C22R-F05 controls using synthetic input, with no assessment accuracy measurement."""
from __future__ import annotations

import shutil
import struct
import zlib
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from services.scoring.visual_grounding import APPROVED_VISUAL_STIMULI, resolve_writing_visual_grounding
from services.storage.image_guards import (
    inspect_and_validate_image_bytes,
    inspect_visual_content,
    store_private_visual_bytes,
)


def _rgba_png(pixels: bytes, *, corrupt: bool = False) -> bytes:
    def chunk(kind: bytes, content: bytes) -> bytes:
        return struct.pack(">I", len(content)) + kind + content + struct.pack(">I", zlib.crc32(kind + content))

    header = struct.pack(">IIBBBBB", 2, 1, 8, 6, 0, 0, 0)
    payload = b"invalid zlib data" if corrupt else zlib.compress(b"\x00" + pixels)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", payload) + chunk(b"IEND", b"")


@pytest.mark.unit
@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="optional local FFmpeg decoder is unavailable")
@pytest.mark.parametrize(
    ("pixels", "corrupt", "diagnostic"),
    [
        (bytes((255, 255, 255, 255)) * 2, False, "blank"),
        (bytes((0, 0, 0, 255)) * 2, False, "blank"),
        (bytes((17, 85, 217, 255)) * 2, False, "blank"),
        (bytes((17, 85, 217, 96)) * 2, False, "blank"),
        (bytes((0, 0, 0, 0, 255, 255, 255, 0)), False, "blank"),
        (bytes((0, 0, 0, 0, 0, 0, 0, 255)), False, "nonflat"),
        (bytes((255, 255, 255, 255, 0, 0, 0, 255)), False, "nonflat"),
        (b"", True, "corrupt"),
    ],
    ids=["white", "black", "solid-color", "solid-translucent", "hidden-rgb", "alpha-mark", "simple-mark", "bad-idat"],
)
def test_decoded_pixel_diagnostics(pixels: bytes, corrupt: bool, diagnostic: str) -> None:
    image = _rgba_png(pixels, corrupt=corrupt)
    metadata = inspect_and_validate_image_bytes(image, "image/png")
    assert inspect_visual_content(image, metadata) == diagnostic


@pytest.mark.unit
async def test_private_upload_stays_unverified_when_decoder_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("services.storage.image_guards.shutil.which", lambda _name: None)
    image = _rgba_png(bytes((255, 255, 255, 255, 0, 0, 0, 255)))
    image_id = uuid4()
    metadata = inspect_and_validate_image_bytes(image, "image/png")
    object_key, _ = store_private_visual_bytes(tmp_path, str(image_id), "image/png", image)
    asset = SimpleNamespace(id=image_id, object_key=object_key, sha256=metadata.sha256, media_type=metadata.media_type)

    class UnexpectedCloudDispatch:
        is_fixture = False

        async def extract(self, *_args, **_kwargs):
            pytest.fail("Resolving unverified private visual evidence dispatched to the configured extractor")

    result = await resolve_writing_visual_grounding(
        module="academic",
        task="task1",
        stimulus_source="private_upload",
        visual_asset_row=asset,
        private_storage_dir=tmp_path,
        consent_cloud_image=True,
        extractor=UnexpectedCloudDispatch(),
    )
    assert result.grounding_status == "unverified_incomplete"
    assert result.extraction_provenance == "unverified_private_visual_inspection_unavailable"
    assert result.verified_facts_count == 0


@pytest.mark.unit
@pytest.mark.parametrize("altered", [False, True], ids=["registered-facts", "fabricated-number"])
async def test_inline_registry_reference_requires_matching_facts(altered: bool) -> None:
    stimulus_id = "acad-solar-bar-2018-2024-v1"
    registered = APPROVED_VISUAL_STIMULI[stimulus_id]
    context = registered.model_dump()
    context["source_provenance"] = f"approved_dataset:{stimulus_id}; synthetic_input; not an accuracy measurement"
    if altered:
        context["facts"][1] = "Central Valley: 18% (2018), 29% (2021), 99% (2024)"

    result = await resolve_writing_visual_grounding(
        module="academic",
        task="task1",
        stimulus_source="structured_inline",
        structured_visual_context=context,
    )
    if altered:
        assert result.grounding_status == "unverified_incomplete"
        assert result.verified_facts_count == 0
        assert result.grounded_source_block is None
    else:
        assert result.grounding_status == "grounded"
        assert result.verified_facts_count == len(registered.facts)
        assert result.context == registered


@pytest.mark.unit
@pytest.mark.parametrize("source", ["approved_dataset", "structured_inline"])
@pytest.mark.parametrize("prompt", [
    "Summarise the attached pie chart showing the kinds of books pupils read.",
    "Summarise the bar chart showing public library visits by district.",
    "Summarise the approved chart covering stage 1, stage 2 and stage 3.",
])
async def test_registry_facts_require_a_matching_task_prompt(source: str, prompt: str) -> None:
    stimulus_id = "acad-solar-bar-2018-2024-v1"
    context = APPROVED_VISUAL_STIMULI[stimulus_id].model_dump()
    context["source_provenance"] = f"approved_dataset:{stimulus_id}"
    locator = {"approved_stimulus_id": stimulus_id} if source == "approved_dataset" else {
        "structured_visual_context": context,
    }
    result = await resolve_writing_visual_grounding(
        module="academic", task="task1", task_prompt=prompt, stimulus_source=source, **locator,
    )
    assert result.grounding_status == "unverified_incomplete"
    assert result.extraction_provenance == "unverified_registered_visual_prompt_mismatch"
    assert result.verified_facts_count == 0
    assert result.grounded_source_block is None

    matched = await resolve_writing_visual_grounding(
        module="academic", task="task1", task_prompt="Summarise the registered bar chart.",
        stimulus_source=source, **locator,
    )
    assert matched.grounding_status == "grounded"
    assert matched.verified_facts_count == 3
