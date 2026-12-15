"""Check coordinator context construction without calling a model provider."""

import json
import unittest
from unittest.mock import AsyncMock

from langchain_core.messages import AIMessage, HumanMessage

from src.ai_agents.coordinator.nodes.coordinator import build_coordinator


class CoordinatorTimelineTests(unittest.IsolatedAsyncioTestCase):
    async def context_for(self, state):
        caller = AsyncMock(return_value=(
            {"action": "respond", "response": "Ready."}, {"ok": True},
        ))
        coordinator = build_coordinator(
            lambda tier: caller, task_registry={}, coordinator_instructions="Help the teacher.",
        )
        await coordinator(state, config={})
        caller.assert_awaited_once()
        return json.loads(caller.call_args.args[0][1].content)

    async def test_timeline_only_conversation_and_repeated_task_executions(self):
        question = HumanMessage(id="question-1", content="What did you run earlier?")
        reply = AIMessage(id="reply-1", content="I processed the materials.")
        state = {
            "tasks": [{"task_id": "task-A", "result": {"latest": "result"}}],
            "coordinator_decision": None,
            "timeline": [
                {"id": question.id, "kind": "message", "message": question},
                {"id": "execution-1", "kind": "task_started", "task_id": "task-A", "label": "First processing"},
                {"id": reply.id, "kind": "message", "message": reply},
                {"id": "execution-2", "kind": "task_started", "task_id": "task-A", "label": "Processing again"},
            ],
        }
        context = await self.context_for(state)
        self.assertEqual(context["timeline"], [
            {"id": question.id, "kind": "message", "message": {"role": "human", "content": question.content}},
            {"id": "execution-1", "kind": "task_started", "task_id": "task-A", "label": "First processing"},
            {"id": reply.id, "kind": "message", "message": {"role": "ai", "content": reply.content}},
            {"id": "execution-2", "kind": "task_started", "task_id": "task-A", "label": "Processing again"},
        ])
        self.assertNotIn("conversation", context)
        self.assertNotIn("execution_history", context)
        self.assertEqual(context["tasks"], state["tasks"])
        self.assertEqual(len(state["timeline"]), 4)

    async def test_model_context_uses_only_timeline_for_conversation(self):
        legacy = HumanMessage(id="question-1", content="Original wording")
        current = HumanMessage(id="question-1", content="Corrected wording")
        context = await self.context_for({
            "messages": [legacy], "tasks": [], "coordinator_decision": None,
            "timeline": [{"id": current.id, "kind": "message", "message": current}],
        })
        self.assertEqual(context["timeline"], [
            {"id": current.id, "kind": "message", "message": {"role": "human", "content": "Corrected wording"}},
        ])

    async def test_empty_timeline(self):
        context = await self.context_for({
            "timeline": [], "tasks": [], "coordinator_decision": None,
        })
        self.assertEqual(context["timeline"], [])

    async def test_native_message_metadata_is_not_added_to_model_context(self):
        reply = AIMessage(
            id="reply-1", content="Previous reply",
            response_metadata={"provider_detail": "not conversation content"},
            usage_metadata={"input_tokens": 2, "output_tokens": 3, "total_tokens": 5},
        )
        context = await self.context_for({
            "tasks": [], "coordinator_decision": None,
            "timeline": [{"id": reply.id, "kind": "message", "message": reply}],
        })
        self.assertEqual(context["timeline"], [
            {"id": reply.id, "kind": "message", "message": {"role": "ai", "content": "Previous reply"}},
        ])
        self.assertEqual(reply.response_metadata["provider_detail"], "not conversation content")
