"""LLM fallback list ("LLM table"): an ordered list of chat models.

Why: on 21 Oct 2026 the live smoke test reached Google but the model answered
503 "high demand". One busy model must not stop the agent. With a fallback
list, a call that fails with a TEMPORARY problem on one model is retried at
once on the next model in the list.

Rules (kept deliberately simple and predictable):

- The list is ordered. Index 0 is the primary model; the rest are backups.
- Switch to the next model only when the failure is temporary
  (``retryable=True``: rate limit 429, timeout, provider/server error such as
  503, network) or the model name does not exist / was retired (404). Those
  are problems another model can solve.
- Do NOT switch on a bad API key, a permission error, an invalid request, or
  output that does not fit the schema. Those are configuration or prompt
  problems; switching would only hide them.
- If every model fails, the LAST error is raised unchanged, so the runtime's
  existing retry-with-backoff (WP1) still applies.
- Every answer reports which model actually produced it, so decision records
  are honest about the model used.

The list is provider-neutral: entries can mix providers (for example a Gemini
model with an OpenAI model as the last resort). Nothing here is specific to
Gemini.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Sequence

if TYPE_CHECKING:
    from langchain_core.language_models.chat_models import BaseChatModel


def model_label(model: Any) -> str:
    """A short, key-free name for a chat model (used in logs and records)."""
    return str(
        getattr(model, "model_name", None)
        or getattr(model, "model", None)
        or type(model).__name__
    )


@dataclass(frozen=True)
class NamedChatModel:
    """One row of the fallback table: a display name and the model client."""

    name: str
    model: Any  # BaseChatModel (Any so tests can use fakes)


class ModelFallbackList:
    """Ordered chat models: ``entries[0]`` is primary, the rest are backups."""

    def __init__(self, entries: Sequence[NamedChatModel | tuple[str, Any]]):
        normalised: list[NamedChatModel] = []
        seen: set[str] = set()
        for entry in entries:
            if isinstance(entry, tuple):
                entry = NamedChatModel(name=entry[0], model=entry[1])
            if not isinstance(entry, NamedChatModel):
                raise TypeError("entries must be NamedChatModel or (name, model) tuples")
            if entry.name in seen:
                continue  # the same model twice adds nothing
            seen.add(entry.name)
            normalised.append(entry)
        if not normalised:
            raise ValueError("ModelFallbackList needs at least one model")
        self.entries: tuple[NamedChatModel, ...] = tuple(normalised)

    @property
    def primary(self) -> NamedChatModel:
        return self.entries[0]

    @property
    def names(self) -> list[str]:
        return [entry.name for entry in self.entries]

    # Lets existing code that reads model.model_name keep working.
    @property
    def model_name(self) -> str:
        return self.primary.name

    def __len__(self) -> int:
        return len(self.entries)

    def __repr__(self) -> str:  # never includes keys
        return f"ModelFallbackList({self.names})"


def model_entries(model: Any) -> list[NamedChatModel]:
    """Turn a single chat model or a ModelFallbackList into table rows."""
    if isinstance(model, ModelFallbackList):
        return list(model.entries)
    return [NamedChatModel(name=model_label(model), model=model)]


def build_chains(prompt: Any, model: Any, schema: type) -> list[tuple[str, Any]]:
    """``prompt | model.with_structured_output(schema)`` for every row."""
    return [
        (entry.name, prompt | entry.model.with_structured_output(schema))
        for entry in model_entries(model)
    ]
