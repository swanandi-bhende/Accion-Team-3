"""One place that runs a structured LLM call safely.

Used by both the shared Task Reader (Step 1) and each agent's private
Decision Engine (Step 2), so every LLM call gets the same time budget, the
same typed errors and the same retryable/not-retryable classification.
Error messages never include keys or task text.
"""

from __future__ import annotations

import asyncio
from typing import Any

from langchain_core.exceptions import (
    ModelAPIError,
    ModelConnectionError,
    ModelError,
    ModelRateLimitError,
    ModelTimeoutError,
    OutputParserException,
)
from pydantic import ValidationError

from .errors import (
    DecisionEngineError,
    DecisionModelInvocationError,
    DecisionModelOutputError,
    DecisionModelRateLimitError,
    DecisionModelTimeoutError,
)

# Provider-neutral LangChain error types (used by both langchain-google-genai
# and langchain-openai). Temporary problems are worth retrying; everything
# else (authentication, permission, unknown model, invalid request) is not.
_RETRYABLE_MODEL_ERRORS = (ModelAPIError, ModelConnectionError, ModelTimeoutError)

# Older langchain-core releases do not have this class; then the 404 rule of
# the fallback list is simply not applied.
try:
    from langchain_core.exceptions import ModelNotFoundError as _MODEL_NOT_FOUND
except ImportError:  # pragma: no cover - depends on installed version
    _MODEL_NOT_FOUND = None

from .logging.decision_logger import log_decision_warning


def _is_temporary_transport_error(exc: BaseException) -> bool:
    if isinstance(exc, (ConnectionError, TimeoutError)):
        return True
    # httpx/httpcore transport errors, without importing those packages.
    name = type(exc).__name__
    return name.endswith(("ConnectError", "ReadError", "WriteError", "RemoteProtocolError"))


async def invoke_structured(
    chain: Any,
    payload: dict[str, Any],
    expected_type: type,
    *,
    timeout_seconds: float | None,
    label: str,
) -> Any:
    """Run ``chain.ainvoke(payload)`` and return an ``expected_type`` instance.

    ``label`` identifies the caller in error messages (e.g. an agent ID).
    """
    try:
        call = chain.ainvoke(payload)
        if timeout_seconds is not None:
            response = await asyncio.wait_for(call, timeout_seconds)
        else:
            response = await call
    except asyncio.TimeoutError as exc:
        raise DecisionModelTimeoutError(
            f"Model call exceeded {timeout_seconds}s ({label})"
        ) from exc
    except (OutputParserException, ValidationError) as exc:
        raise DecisionModelOutputError(
            f"Model output failed schema validation ({label}): {type(exc).__name__}"
        ) from exc
    except ModelRateLimitError as exc:
        raise DecisionModelRateLimitError(
            f"Provider rate limit reached ({label}): {type(exc).__name__}"
        ) from exc
    except ModelError as exc:
        raise DecisionModelInvocationError(
            f"Model call failed ({label}): {type(exc).__name__}",
            retryable=isinstance(exc, _RETRYABLE_MODEL_ERRORS),
        ) from exc
    except Exception as exc:
        raise DecisionModelInvocationError(
            f"Model call failed ({label}): {type(exc).__name__}",
            retryable=_is_temporary_transport_error(exc),
        ) from exc

    if not isinstance(response, expected_type):
        raise DecisionModelOutputError(
            f"Model returned {type(response).__name__}, expected "
            f"{expected_type.__name__} ({label})"
        )
    return response


def should_try_next_model(error: DecisionEngineError) -> bool:
    """Fallback rule: switch only when another model can plausibly help.

    Temporary problems (retryable=True) and an unknown/retired model name
    (HTTP 404, LangChain ModelNotFoundError) switch. Bad keys, permissions,
    invalid requests and schema-invalid output do not.
    """
    if getattr(error, "retryable", False):
        return True
    return _MODEL_NOT_FOUND is not None and isinstance(
        error.__cause__, _MODEL_NOT_FOUND
    )


async def invoke_structured_with_fallback(
    chains: list[tuple[str, Any]],
    payload: dict[str, Any],
    expected_type: type,
    *,
    timeout_seconds: float | None,
    label: str,
) -> tuple[Any, str]:
    """Try ``chains`` in order (the LLM fallback table).

    Returns ``(response, name_of_model_that_answered)``. Each attempt gets the
    full ``timeout_seconds`` budget. If every model fails, the last error is
    raised unchanged (its retryable flag drives the runtime's backoff).
    """
    if not chains:
        raise ValueError("invoke_structured_with_fallback needs at least one chain")
    last_index = len(chains) - 1
    for index, (name, chain) in enumerate(chains):
        try:
            response = await invoke_structured(
                chain,
                payload,
                expected_type,
                timeout_seconds=timeout_seconds,
                label=f"{label}, model {name}",
            )
        except DecisionEngineError as error:
            if index == last_index or not should_try_next_model(error):
                raise
            log_decision_warning(
                "model failed; trying next model in the fallback list",
                caller=label,
                failed_model=name,
                error_type=type(error).__name__,
                next_model=chains[index + 1][0],
            )
            continue
        if index > 0:
            log_decision_warning(
                "answered by a fallback model",
                caller=label,
                model=name,
                position=index,
            )
        return response, name
    raise AssertionError("unreachable")  # pragma: no cover
