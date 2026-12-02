"""LLM fallback table: switch models only on problems another model can fix.

All models here are labelled test doubles (no real provider is called).
"""

import os
import unittest
from unittest.mock import patch

from langchain_core.exceptions import (
    ModelAPIError,
    ModelAuthenticationError,
    ModelNotFoundError,
    ModelRateLimitError,
)

from agents.models import AgentDefinition
from decision_engine.errors import (
    DecisionModelInvocationError,
    DecisionModelOutputError,
    DecisionModelRateLimitError,
)
from decision_engine.factory import DecisionEngineFactory
from decision_engine.model.configuration import (
    DecisionModelConfiguration,
    ProviderConfigurationError,
    parse_fallback_models,
)
from decision_engine.model.fallback import ModelFallbackList, model_entries
from decision_engine.model.provider import create_chat_models
from decision_engine.models.decision import DecisionBatch, TaskDecision
from decision_engine.models.task import MarketplaceTask
from decision_engine.task_reading.catalogue import CapabilityCatalogue
from decision_engine.task_reading.models import (
    TaskRequirementsAnswer,
    TaskRequirementsBatch,
)
from tests.fake_models import FakeStructuredChatModel

NOW = 1_800_000_000.0
CATALOGUE = CapabilityCatalogue({"analyze_text": "Word and character statistics."})


def _task():
    return MarketplaceTask(
        task_id="t1", description="Count the words.", bounty_amount=10.0
    )


def _read(_prompt):
    return TaskRequirementsBatch(tasks=[TaskRequirementsAnswer(
        task_id="t1", required_capabilities=["analyze_text"],
        unsupported_requirements=[], reasoning="text stats",
    )])


def _judge(_prompt):
    return DecisionBatch(decisions=[TaskDecision(
        task_id="t1", match_score=0.9, suitable=True, reasoning="fits",
    )])


def _failing(error):
    def respond(_prompt):
        raise error
    return respond


def _good():
    return FakeStructuredChatModel(
        by_schema={TaskRequirementsBatch: _read, DecisionBatch: _judge}
    )


def _bad(error):
    return FakeStructuredChatModel(respond=_failing(error))


def _engine(table):
    factory = DecisionEngineFactory(table, capability_catalogue=CATALOGUE)
    engine = factory.create(AgentDefinition(
        agent_id="a1", name="A", capability_manifest=["analyze_text"]
    ))
    engine._clock = lambda: NOW
    return factory, engine


class FallbackTableTests(unittest.IsolatedAsyncioTestCase):
    async def test_busy_primary_falls_back_to_next_model(self):
        busy = _bad(ModelAPIError("503 high demand"))
        backup = _good()
        factory, engine = _engine(ModelFallbackList([("primary", busy), ("backup", backup)]))

        results = await engine.evaluate_tasks([_task()])

        self.assertTrue(results[0].suitable)
        self.assertEqual(factory.task_reader.last_model_used, "backup")
        self.assertEqual(engine.last_model_used, "backup")
        record = engine.history.recent()[-1]
        self.assertEqual(record.metadata["model"], "backup")

    async def test_rate_limit_and_retired_model_also_switch(self):
        for error in (ModelRateLimitError("429"), ModelNotFoundError("404 model")):
            with self.subTest(error=type(error).__name__):
                table = ModelFallbackList([("p", _bad(error)), ("b", _good())])
                _, engine = _engine(table)
                results = await engine.evaluate_tasks([_task()])
                self.assertTrue(results[0].suitable)
                self.assertEqual(engine.last_model_used, "b")

    async def test_bad_key_does_not_switch(self):
        backup = _good()
        table = ModelFallbackList([
            ("p", _bad(ModelAuthenticationError("401"))), ("b", backup)
        ])
        _, engine = _engine(table)
        with self.assertRaises(DecisionModelInvocationError) as caught:
            await engine.evaluate_tasks([_task()])
        self.assertFalse(caught.exception.retryable)
        self.assertEqual(backup.call_count, 0)

    async def test_schema_invalid_output_does_not_switch(self):
        backup = _good()
        wrong_type = FakeStructuredChatModel(respond=lambda _p: "not a batch")
        _, engine = _engine(ModelFallbackList([("p", wrong_type), ("b", backup)]))
        with self.assertRaises(DecisionModelOutputError):
            await engine.evaluate_tasks([_task()])
        self.assertEqual(backup.call_count, 0)

    async def test_all_models_busy_raises_last_retryable_error(self):
        table = ModelFallbackList([
            ("p", _bad(ModelAPIError("503"))),
            ("b", _bad(ModelRateLimitError("429"))),
        ])
        _, engine = _engine(table)
        with self.assertRaises(DecisionModelRateLimitError) as caught:
            await engine.evaluate_tasks([_task()])
        # Retryable, so the runtime keeps the agent ACTIVE and backs off.
        self.assertTrue(caught.exception.retryable)

    async def test_healthy_primary_never_touches_backups(self):
        backup = _good()
        _, engine = _engine(ModelFallbackList([("p", _good()), ("b", backup)]))
        await engine.evaluate_tasks([_task()])
        self.assertEqual(backup.call_count, 0)
        self.assertEqual(engine.last_model_used, "p")

    def test_single_model_still_works_without_table(self):
        model = _good()
        self.assertEqual(len(model_entries(model)), 1)


class FallbackConfigurationTests(unittest.TestCase):
    def test_parse_same_and_mixed_providers(self):
        parsed = parse_fallback_models(
            " gemini-3.5-flash , openai:gpt-4o-mini,,", "gemini"
        )
        self.assertEqual(
            parsed, [("gemini", "gemini-3.5-flash"), ("openai", "gpt-4o-mini")]
        )

    def test_parse_rejects_unknown_provider_and_empty_model(self):
        with self.assertRaisesRegex(ProviderConfigurationError, "unsupported provider"):
            parse_fallback_models("mystery:m1", "gemini")
        with self.assertRaisesRegex(ProviderConfigurationError, "no model name"):
            parse_fallback_models("openai:", "gemini")

    def test_environment_builds_table_with_names(self):
        values = {
            "DECISION_LLM_PROVIDER": "gemini",
            "GOOGLE_API_KEY": "test-key-not-real",
            "DECISION_LLM_MODEL": "gemini-3.8-flash",
            "DECISION_LLM_FALLBACK_MODELS": "gemini-3.5-flash,gemini-3.8-flash",
        }
        with patch.dict(os.environ, values, clear=True):
            table = create_chat_models(DecisionModelConfiguration.from_env())
        self.assertIsInstance(table, ModelFallbackList)
        # The duplicate of the primary is dropped.
        self.assertEqual(
            table.names, ["gemini:gemini-3.8-flash", "gemini:gemini-3.5-flash"]
        )
        self.assertNotIn("test-key", repr(table))

    def test_other_provider_needs_its_own_key(self):
        values = {
            "DECISION_LLM_PROVIDER": "gemini",
            "GOOGLE_API_KEY": "test-key-not-real",
            "DECISION_LLM_FALLBACK_MODELS": "openai:gpt-4o-mini",
        }
        with patch.dict(os.environ, values, clear=True):
            with self.assertRaisesRegex(ProviderConfigurationError, "OPENAI_API_KEY"):
                create_chat_models(DecisionModelConfiguration.from_env())

    def test_no_fallback_setting_returns_single_model(self):
        values = {"DECISION_LLM_PROVIDER": "gemini", "GOOGLE_API_KEY": "k"}
        with patch.dict(os.environ, values, clear=True):
            model = create_chat_models(DecisionModelConfiguration.from_env())
        self.assertNotIsInstance(model, ModelFallbackList)


if __name__ == "__main__":
    unittest.main()
