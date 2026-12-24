"""The adapter that asks a Claude model to review one chunk of a pull request."""

import json

import anthropic
from pydantic import ValidationError

from app.llm.base import (
    LlmError,
    LlmRateLimited,
    LlmRefused,
    ProviderResult,
    ReviewOutput,
)
from app.llm.prompt import OUTPUT_SCHEMA, SYSTEM_PROMPT, build_user_message
from app.services.diff_utils import DiffFile

DEFAULT_RETRY_SECONDS = 60.0
MAX_OUTPUT_TOKENS = 16000


class AnthropicReviewer:
    def __init__(
        self,
        client: anthropic.AsyncAnthropic,
        model: str,
        *,
        max_output_tokens: int = MAX_OUTPUT_TOKENS,
    ) -> None:
        self._client = client
        self._model = model
        self._max_output_tokens = max_output_tokens

    async def review(self, files: list[DiffFile], instructions: str = "") -> ProviderResult:
        try:
            response = await self._client.messages.create(
                model=self._model,
                max_tokens=self._max_output_tokens,
                system=SYSTEM_PROMPT,
                messages=[
                    {
                        "role": "user",
                        "content": build_user_message(files, instructions=instructions),
                    }
                ],
                output_config={"format": {"type": "json_schema", "schema": OUTPUT_SCHEMA}},
            )
        except anthropic.RateLimitError as error:
            raise LlmRateLimited("Anthropic asked us to slow down", _wait(error)) from None
        except anthropic.APIStatusError as error:
            # error.message is Anthropic's own text. It does not contain our prompt or key.
            raise LlmError(
                f"Anthropic answered HTTP {error.status_code}: {error.message}"
            ) from None
        except anthropic.APIConnectionError:
            raise LlmError("Could not reach Anthropic") from None

        # Only a finished answer is usable. A refusal, a cut-off or a broken schema is not.
        if response.stop_reason == "refusal":
            raise LlmRefused("the model declined to review this change")
        if response.stop_reason != "end_turn":
            raise LlmError(f"the model stopped early: {response.stop_reason}")

        text = next((b.text for b in reversed(response.content) if b.type == "text"), "")
        try:
            output = ReviewOutput.model_validate(json.loads(text))
        except (ValueError, ValidationError):
            # Leave the model's text out of the error: it is long and comes from a stranger's code.
            raise LlmError("the model's answer did not match the expected format") from None

        return ProviderResult(
            output=output,
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
            model=response.model,
        )


def _wait(error: anthropic.RateLimitError) -> float:
    try:
        return max(float(error.response.headers["retry-after"]), 0)
    except (KeyError, ValueError):
        return DEFAULT_RETRY_SECONDS
