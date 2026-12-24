"""What the review engine needs from a language model, whichever company provides it.

The engine only knows this file. The one adapter that talks to a real model is in
`anthropic_provider.py`, so another provider can be added without touching the engine.
"""

from dataclasses import dataclass
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from app.services.diff_utils import DiffFile

Severity = Literal["high", "medium", "low"]
Category = Literal["bug", "security", "performance", "maintainability", "testing"]

SEVERITY_ORDER: dict[str, int] = {"high": 3, "medium": 2, "low": 1}


class FoundProblem(BaseModel):
    """One problem the model says it found. The model's answer is checked against this shape."""

    model_config = ConfigDict(extra="forbid")

    file_path: str = Field(min_length=1, max_length=500)
    line: int = Field(ge=1, le=10_000_000)
    severity: Severity
    category: Category
    message: str = Field(min_length=1, max_length=1500)
    suggestion: str = Field(default="", max_length=3000)  # empty when there is no concrete fix


class ReviewOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary: str = Field(max_length=2000)
    findings: list[FoundProblem] = Field(max_length=50)


@dataclass(frozen=True)
class ProviderResult:
    output: ReviewOutput
    input_tokens: int
    output_tokens: int
    model: str


class LlmError(Exception):
    """The model could not give a usable answer. Trying again later may help."""


class LlmRefused(LlmError):
    """The model declined to look at this input. Trying again will not help."""


class LlmRateLimited(LlmError):
    """The provider asked us to slow down. `retry_after` is how many seconds to wait."""

    def __init__(self, message: str, retry_after: float) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class ReviewProvider(Protocol):
    async def review(self, files: list[DiffFile], instructions: str = "") -> ProviderResult: ...
