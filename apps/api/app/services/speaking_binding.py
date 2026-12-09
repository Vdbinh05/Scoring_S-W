"""Private upload identity for single-question Speaking practice."""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from app.schemas_v2 import SpeakingPart


class SingleQuestionAudioBinding(BaseModel):
    """Created only after the server hashes validated text as exact UTF-8 bytes.

    Whitespace, line endings, and Unicode normalization forms are significant.
    The artifact row supplies its owner, artifact ID, and verified audio hash.
    The saved-question identity here survives removal of the artifact's foreign key.
    """

    model_config = ConfigDict(extra="forbid", strict=True)
    part: SpeakingPart
    question_id: str | None
    question_version: str
    question_item_id: str
    question_text_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    custom_question_id: str | None
    custom_question_version: int | None
