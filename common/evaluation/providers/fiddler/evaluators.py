"""The evaluators an experiment scores with, plus their retry. See common/README.md § "Layer 2"."""

from __future__ import annotations

import random
import time
from typing import Any

from common.shared.log_helper import get_logger

logger = get_logger(__name__)

_RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})
_MAX_ATTEMPTS, _BASE_DELAY, _MAX_DELAY = 8, 8.0, 90.0


def install_evaluator_retry() -> None:
    """Make every judge call retry 429/5xx with backoff — Fiddler's LLM gateway 504s while a judge model loads."""
    from fiddler_evals.evaluators.base import FiddlerEvaluator

    original = FiddlerEvaluator.make_call
    if getattr(original, "retrying", False):
        return

    def make_call(self: Any, payload: Any) -> Any:
        for attempt in range(1, _MAX_ATTEMPTS + 1):
            try:
                return original(self, payload)
            except Exception as exc:
                status = getattr(exc, "status_code", None)
                if status not in _RETRYABLE_STATUS or attempt == _MAX_ATTEMPTS:
                    raise
                delay = min(_BASE_DELAY * 2 ** (attempt - 1), _MAX_DELAY) * random.uniform(1, 1.25)
                logger.warning("Judge call failed (status=%s, attempt %d/%d); retrying in %.0fs",
                               status, attempt, _MAX_ATTEMPTS, delay)
                time.sleep(delay)
        return None  # unreachable

    make_call.retrying = True  # type: ignore[attr-defined]
    FiddlerEvaluator.make_call = make_call


_CORRECTNESS_PROMPT = """You are grading an AI assistant's answer against the expected answer.

Question: {{ question }}

Expected answer: {{ expected_answer }}

Assistant's answer: {{ answer }}

The answer is correct when it covers the key points of the expected answer and contradicts none of
them; wording, order and extra helpful detail do not matter. When the expected answer says the
assistant should decline or say it has no information, the answer is correct only if it does so
without inventing facts."""

_CORRECTNESS_OUTPUTS = {
    "correctness": {"type": "boolean", "description": "True if the answer is correct, else False."},
    "correctness_reason": {"type": "string", "description": "One sentence explaining the verdict."},
}


def build_evaluator_list(cfg: Any, question_col: str, expected_col: str | None) -> list[Any]:
    """The citation regex always; the LLM judges when a judge model and credential are configured —
    plus ground-truth correctness when the dataset has an expected-answer column."""
    from fiddler_evals import RegexSearch
    from fiddler_evals.evaluators import (
        AnswerRelevance,
        Coherence,
        Conciseness,
        ContextRelevance,
        CustomJudge,
        RAGFaithfulness,
    )

    evaluators: list[Any] = [
        RegexSearch(r"(?i)sources?:", score_name="has_citation", score_fn_kwargs_mapping={"output": "answer"}),
    ]
    if not cfg.evaluator_judge_ready():
        logger.warning("No judge (FIDDLER_EVALUATOR_MODEL as provider/model + FIDDLER_EVAL_CREDENTIAL_NAME) "
                       "— running only the citation check.")
        return evaluators
    install_evaluator_retry()
    judge = {"model": cfg.fiddler_evaluator_model, "credential": cfg.fiddler_eval_credential_name}
    evaluators += [
        evaluator(**judge)
        for evaluator in (AnswerRelevance, Conciseness, Coherence, ContextRelevance, RAGFaithfulness)
    ]
    if expected_col:
        # CustomJudge.score takes one ``inputs`` dict (the prompt's placeholders), so it maps its own.
        evaluators.append(CustomJudge(
            **judge, prompt_template=_CORRECTNESS_PROMPT, output_fields=_CORRECTNESS_OUTPUTS,
            inputs={name: {"required": True} for name in ("question", "expected_answer", "answer")},
            score_fn_kwargs_mapping={"inputs": lambda x: {
                "question": str(x["inputs"][question_col]),
                "expected_answer": str(x["expected_outputs"][expected_col]),
                "answer": str(x["answer"]),
            }},
        ))
    return evaluators
