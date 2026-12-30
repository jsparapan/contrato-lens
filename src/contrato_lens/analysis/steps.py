"""One model step with validation-driven retries, independent of transport.

A StepRun is a small state machine: read `pending`, send it anywhere (direct call or batch),
`feed` the outcome back. The retry policy lives here once, for both transports.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace

from pydantic import BaseModel, ValidationError

from contrato_lens.analysis import labels
from contrato_lens.analysis.prompts import feedback_message
from contrato_lens.analysis.validation import Checked, Issue, schema_issues
from contrato_lens.llm import ErrorCategory, LLMError, LLMRequest, LLMResult, Usage

logger = logging.getLogger("contrato_lens.analysis.steps")

MAX_RESUBMISSIONS = 2


class Attempt(BaseModel):
    number: int
    outcome: str
    issues: list[Issue]
    # What was asked for, with its provider, and what the provider says answered.
    requested: str = ""
    model: str | None = None
    usage: Usage = Usage()


@dataclass(frozen=True)
class _Candidate[T: BaseModel]:
    value: T
    checked: Checked

    @property
    def retryable(self) -> list[Issue]:
        return [i for i in self.checked.issues if i.retryable]


class StepRun[T: BaseModel]:
    def __init__(
        self,
        request: LLMRequest,
        check: Callable[[T], Checked],
        *,
        max_attempts: int,
    ) -> None:
        self.name = request.purpose
        self._model = request.model
        self.pending: LLMRequest | None = request
        self.attempts: list[Attempt] = []
        self.error: LLMError | None = None
        self._check = check
        self._max_attempts = max_attempts
        self._best: _Candidate[T] | None = None
        self._resubmissions = 0
        self._truncation: LLMError | None = None
        self._previous_issues: set[tuple[str, str, str]] = set()

    @property
    def value(self) -> T | None:
        return self._best.value if self._best else None

    @property
    def checked(self) -> Checked:
        return self._best.checked if self._best else Checked()

    def feed(self, outcome: LLMResult | LLMError, *, may_resubmit: bool = False) -> None:
        """Advance the machine. `may_resubmit` is for batches, where nobody retried for us."""
        request = self.pending
        assert request is not None, "feed() after the step finished"
        self.pending = None
        if isinstance(outcome, LLMError):
            self._feed_error(request, outcome, may_resubmit)
        else:
            self._feed_result(request, outcome)
        last = self.attempts[-1]
        logger.info(
            "step=%s attempt=%d outcome=%s issues=%d in=%d out=%d cache_read=%d",
            self.name,
            last.number,
            last.outcome,
            len(last.issues),
            last.usage.input_tokens,
            last.usage.output_tokens,
            last.usage.cache_read_input_tokens,
        )

    def _feed_error(self, request: LLMRequest, error: LLMError, may_resubmit: bool) -> None:
        self._log(f"error:{error.code}", [])
        truncated = error.code == "max_tokens"
        if truncated:
            self._truncation = error
        elif error.code == "bad_request" and self._truncation:
            # The larger limit was refused. The cut answer is still what went wrong.
            error = self._truncation
        transient = may_resubmit and error.is_retryable
        if (truncated or transient) and self._resubmissions < MAX_RESUBMISSIONS:
            self._resubmissions += 1
            tokens = min(request.max_tokens * 2, 128_000) if truncated else request.max_tokens
            self.pending = replace(request, max_tokens=tokens)
            return
        # A failed retry does not discard an earlier usable answer.
        self.error = None if self._best else error

    def _feed_result(self, request: LLMRequest, result: LLMResult) -> None:
        try:
            value = request.schema.model_validate_json(result.text)
        except ValidationError as exc:
            issues = schema_issues(exc)
        else:
            candidate = _Candidate(value, self._check(value))  # type: ignore[arg-type]
            issues = candidate.checked.issues
            if self._best is None or len(candidate.retryable) <= len(self._best.retryable):
                self._best = candidate  # type: ignore[assignment]
        self._log("answered", issues, result)
        self._decide_retry(request, result, [i for i in issues if i.retryable])

    def _decide_retry(
        self, request: LLMRequest, result: LLMResult, retryable: Sequence[Issue]
    ) -> None:
        if not retryable:
            self.attempts[-1].outcome = "accepted"
            return
        signature = {(i.subject, i.code, i.message) for i in retryable}
        answered = sum(not a.outcome.startswith("error:") for a in self.attempts)
        if signature == self._previous_issues:
            self.attempts[-1].outcome = "stopped:no_progress"
        elif answered >= self._max_attempts:
            self.attempts[-1].outcome = "stopped:retry_cap"
        else:
            self.attempts[-1].outcome = "retry"
            self._previous_issues = signature
            self.pending = replace(
                request,
                messages=(
                    *request.messages,
                    {"role": "assistant", "content": result.content},
                    {"role": "user", "content": feedback_message(retryable)},
                ),
            )
            return
        if self._best is None:
            self.error = LLMError(
                ErrorCategory.VALIDATION,
                "invalid_output",
                f"O modelo não deu uma resposta válida na etapa {labels.STEPS[self.name]}. "
                "Tente de novo ou use outro modelo.",
                is_retryable=False,
            )

    def _log(self, outcome: str, issues: list[Issue], result: LLMResult | None = None) -> None:
        self.attempts.append(
            Attempt(
                number=len(self.attempts) + 1,
                outcome=outcome,
                issues=issues,
                requested=self._model,
                model=result.model if result else None,
                usage=result.usage if result else Usage(),
            )
        )
