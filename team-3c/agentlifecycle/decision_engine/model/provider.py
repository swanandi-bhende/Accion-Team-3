"""LangChain provider abstraction and concrete provider factory (OpenAI, Gemini).

Everything outside this module only sees a LangChain ``BaseChatModel``, so
switching providers never touches the Decision Engine itself.
"""

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING

import os
from dataclasses import replace

from .configuration import (
    FALLBACK_ENV_VAR,
    PROVIDERS,
    DecisionModelConfiguration,
    ProviderConfigurationError,
    api_key_from_env,
    parse_fallback_models,
    supported_providers,
)
from .fallback import ModelFallbackList, NamedChatModel

if TYPE_CHECKING:
    from langchain_core.language_models.chat_models import BaseChatModel


class ProviderDependencyError(RuntimeError):
    """Raised when the selected provider's integration package is unavailable."""


class DecisionModelProvider(ABC):
    @abstractmethod
    def get_model(self) -> "BaseChatModel":
        raise NotImplementedError


class ConfiguredDecisionModelProvider(DecisionModelProvider):
    """Provider wrapper retained for the existing dependency-injection design."""

    def __init__(self, model: "BaseChatModel"):
        self._model = model

    def get_model(self) -> "BaseChatModel":
        return self._model


def create_chat_model(
    configuration: DecisionModelConfiguration | None = None,
) -> "BaseChatModel":
    """Create the configured LangChain chat model without making an API call.

    When no configuration is passed, settings are loaded from environment
    variables. A successful return means the client was constructed, not that
    credentials/network access have been verified; use a real provider smoke
    test for that verification.
    """
    if configuration is None:
        configuration = DecisionModelConfiguration.from_env()

    if not isinstance(configuration, DecisionModelConfiguration):
        raise ProviderConfigurationError(
            "configuration must be a DecisionModelConfiguration instance."
        )
    if not configuration.enabled:
        raise ProviderConfigurationError(
            "Decision model configuration is disabled. Load valid settings with "
            "DecisionModelConfiguration.from_env() or explicitly enable a configuration."
        )
    provider = (configuration.provider or "openai").lower()
    if provider not in PROVIDERS:
        raise ProviderConfigurationError(
            f"Unsupported model provider: {configuration.provider!r}. "
            f"Supported providers: {supported_providers()}."
        )
    if not configuration.api_key:
        raise ProviderConfigurationError(
            "No API key is configured. Use DecisionModelConfiguration.from_env()."
        )
    if not configuration.model_name:
        raise ProviderConfigurationError("No model name is configured.")
    if configuration.timeout_seconds <= 0:
        raise ProviderConfigurationError("timeout_seconds must be greater than zero.")
    if configuration.max_retries < 0:
        raise ProviderConfigurationError("max_retries must be non-negative.")

    kwargs = {
        "model": configuration.model_name,
        "api_key": configuration.api_key,
        "timeout": configuration.timeout_seconds,
        "max_retries": configuration.max_retries,
    }
    # Only send a temperature when one is configured; otherwise the
    # provider's own (recommended) default applies.
    if configuration.temperature is not None:
        kwargs["temperature"] = configuration.temperature

    if provider == "gemini":
        try:
            from langchain_google_genai import ChatGoogleGenerativeAI
        except ImportError as exc:
            raise ProviderDependencyError(
                "The langchain-google-genai package is not installed. Install "
                "dependencies from agentlifecycle/requirements.txt."
            ) from exc
        return ChatGoogleGenerativeAI(**kwargs)

    try:
        from langchain_openai import ChatOpenAI
    except ImportError as exc:
        raise ProviderDependencyError(
            "The langchain-openai package is not installed. Install dependencies from "
            "agentlifecycle/requirements.txt."
        ) from exc
    if provider == "ollama":
        base_url = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434/v1").strip()
        kwargs["base_url"] = base_url or "http://localhost:11434/v1"
    return ChatOpenAI(**kwargs)


def create_provider(
    configuration: DecisionModelConfiguration | None = None,
) -> ConfiguredDecisionModelProvider:
    """Create the project's existing provider wrapper around the real model."""
    return ConfiguredDecisionModelProvider(create_chat_model(configuration))


def create_chat_models(
    configuration: DecisionModelConfiguration | None = None,
    *,
    fallback_models: str | None = None,
):
    """Create the primary model plus the LLM fallback table.

    ``fallback_models`` uses the format of DECISION_LLM_FALLBACK_MODELS (see
    configuration.parse_fallback_models); when None, that environment
    variable is read. Each fallback entry reuses the primary's timeout,
    retries and temperature setting; a different provider uses that
    provider's own key variable and default temperature.

    Returns a single chat model when there are no backups (unchanged
    behaviour), otherwise a ModelFallbackList. No network call is made.
    """
    if configuration is None:
        configuration = DecisionModelConfiguration.from_env()
    primary = create_chat_model(configuration)
    primary_provider = (configuration.provider or "openai").lower()

    raw = os.getenv(FALLBACK_ENV_VAR, "") if fallback_models is None else fallback_models
    entries = [
        NamedChatModel(
            name=f"{primary_provider}:{configuration.model_name}", model=primary
        )
    ]
    for provider, model_name in parse_fallback_models(raw, primary_provider):
        if provider == primary_provider:
            backup_config = replace(configuration, model_name=model_name)
        else:
            backup_config = replace(
                configuration,
                provider=provider,
                model_name=model_name,
                api_key=api_key_from_env(provider),
                temperature=PROVIDERS[provider].default_temperature,
            )
        entries.append(
            NamedChatModel(
                name=f"{provider}:{model_name}",
                model=create_chat_model(backup_config),
            )
        )
    table = ModelFallbackList(entries)
    if len(table) == 1:
        return primary
    return table
