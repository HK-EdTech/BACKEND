"""Offline API and checkpoint-continuity checks for homework assistant messages."""

import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from fastapi import FastAPI, Request
from httpx import ASGITransport, AsyncClient
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import InMemorySaver

from src.ai_agents.coordinator.graph import build_coordinator_graph
from src.ai_agents.coordinator.nodes.respond import respond
from src.ai_agents.coordinator.runtime import build_runtime_graph
from src.ai_agents.coordinator.agent_configuration import HOMEWORK_MARKING
from src.ai_agents.coordinator.state import Task
from src.modules.scan_and_mark.homework_assistant_controller import (
    get_homework_assistant_service,
    router,
)
from src.modules.scan_and_mark.homework_assistant_service import HomeworkAssistantService


class HomeworkAssistantTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.teacher_id = "5a32ca73-354b-4ad8-bcc5-8e10631c2a29"
        self.conversation_id = "5a32ca73-354b-4ad8-bcc5-8e10631c2a30"
        self.path = f"/homework-assistant/conversations/{self.conversation_id}/messages"
        self.db = SimpleNamespace(homework=SimpleNamespace(
            find_first=AsyncMock(return_value=SimpleNamespace(id="homework-1")),
        ))
        self.saved = {
            "tasks": [{"task_id": "existing-task"}],
            "coordinator_decision": None,
        }
        self.saved["timeline"] = [
            {"id": "previous-question", "kind": "message", "message": HumanMessage(id="previous-question", content="Previous question")},
            {"id": "previous-execution", "kind": "task_started", "task_id": "existing-task", "label": "Running: Previous task"},
            {"id": "previous-reply", "kind": "message", "message": AIMessage(id="previous-reply", content="Previous reply")},
        ]
        self.graph = SimpleNamespace(
            aget_state=AsyncMock(return_value=SimpleNamespace(values=self.saved, next=())),
            ainvoke=AsyncMock(return_value={
                **self.saved,
                "timeline": [
                    *self.saved["timeline"],
                    {"id": "new-reply", "kind": "message", "message": AIMessage(id="new-reply", content="New reply")},
                ],
            }),
        )
        self.app = FastAPI()
        self.app.include_router(router)
        self.app.state.homework_marking_graph = self.graph
        self.app.dependency_overrides[get_homework_assistant_service] = (
            lambda: HomeworkAssistantService(self.db)
        )
        self.identity = {"sub": self.teacher_id}

        # Supply an authenticated identity without calling the real auth service.
        @self.app.middleware("http")
        async def auth(request: Request, call_next):
            request.state.user = self.identity
            return await call_next(request)

        self.client = AsyncClient(transport=ASGITransport(app=self.app), base_url="http://test")

    async def asyncTearDown(self):
        await self.client.aclose()

    def decode_events(self, response):
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.headers["content-type"].startswith("text/event-stream"))
        events = []
        for frame in response.text.strip().split("\n\n"):
            name, data = frame.splitlines()
            events.append((name.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
        return events

    async def test_get_conversation_restores_timeline_without_executing(self):
        for next_nodes in ((), ("execute_task",)):
            with self.subTest(next_nodes=next_nodes):
                self.graph.aget_state.return_value.next = next_nodes
                response = await self.client.get(self.path.removesuffix("/messages"))
                self.assertEqual(response.status_code, 200, response.text)
                data = response.json()
                self.assertEqual(set(data), {"conversation_id", "timeline", "tasks"})
                self.assertEqual(data["conversation_id"], self.conversation_id)
                self.assertEqual(data["timeline"][0]["message"]["type"], "human")
                self.assertEqual(data["timeline"][-1]["message"]["content"], "Previous reply")
                self.assertEqual(data["tasks"], self.saved["tasks"])
        self.graph.ainvoke.assert_not_awaited()

    async def test_stream_sends_changed_visible_state_and_complete_reply(self):
        async def stream(state, **kwargs):
            first = {**self.saved, **state}
            yield first
            yield {**first, "coordinator_decision": {"private": "proposal"}}
            reply = AIMessage(id="stream-reply", content="A complete reply.\nSecond line.")
            yield {**first, "timeline": [
                *first["timeline"], {"id": reply.id, "kind": "message", "message": reply},
            ]}

        self.graph.astream = Mock(side_effect=stream)
        events = self.decode_events(await self.client.post(
            self.path + "/stream", json={"message": "Explain the result"},
        ))
        self.assertEqual([name for name, _ in events], ["state", "state", "done"])
        self.assertEqual(events[0][1]["timeline"][-1]["message"]["content"], "Explain the result")
        self.assertEqual(events[1][1]["timeline"][-1]["message"]["content"], "A complete reply.\nSecond line.")
        for _, data in events[:-1]:
            self.assertEqual(set(data), {"conversation_id", "timeline", "tasks"})
        self.graph.astream.assert_called_once()
        self.assertEqual(self.graph.astream.call_args.kwargs, {
            "config": {"configurable": {"thread_id": self.conversation_id}}, "stream_mode": "values",
        })
        self.graph.ainvoke.assert_not_awaited()

    async def test_stream_preflight_failures_remain_http_errors(self):
        self.graph.astream = Mock()
        for scenario, expected in (
            ("missing", 404), ("empty", 409), ("unfinished", 409), ("identity", 403), ("blank", 422),
        ):
            with self.subTest(scenario=scenario):
                self.db.homework.find_first.return_value = None if scenario == "missing" else SimpleNamespace(id="homework-1")
                self.graph.aget_state.return_value = SimpleNamespace(
                    values={} if scenario == "empty" else self.saved,
                    next=("execute_task",) if scenario == "unfinished" else (),
                )
                self.identity["sub"] = "debug-user" if scenario == "identity" else self.teacher_id
                response = await self.client.post(self.path + "/stream", json={
                    "message": " " if scenario == "blank" else "Hello",
                })
                self.assertEqual(response.status_code, expected, response.text)
                self.assertTrue(response.headers["content-type"].startswith("application/json"))
        self.graph.astream.assert_not_called()
        self.graph.ainvoke.assert_not_awaited()

    async def test_stream_failure_emits_error_without_done_or_provider_details(self):
        async def stream(state, **kwargs):
            yield {**self.saved, **state}
            raise RuntimeError("Private provider details")

        self.graph.astream = Mock(side_effect=stream)
        with patch("src.modules.scan_and_mark.homework_assistant_service.logger.exception") as log:
            events = self.decode_events(await self.client.post(
                self.path + "/stream", json={"message": "Hello"},
            ))
        self.assertEqual([name for name, _ in events], ["state", "error"])
        self.assertEqual(events[-1][1]["conversation_id"], self.conversation_id)
        self.assertNotIn("Private provider details", str(events))
        log.assert_called_once()

    async def test_real_graph_stream_exposes_running_task_before_final_reply(self):
        task = Task(task_type="raw_homework_processing", title="Homework materials")
        caller = AsyncMock(side_effect=[
            ({"action": "dispatch", "task_id": task.task_id}, {"ok": True}),
            ({"action": "respond", "response": "Raw processing is not implemented yet."}, {"ok": True}),
        ])
        graph = build_runtime_graph(
            lambda tier: caller, checkpointer=InMemorySaver(), configuration=HOMEWORK_MARKING,
        )
        config = {"configurable": {"thread_id": self.conversation_id}}
        await graph.aupdate_state(config, {
            "timeline": self.saved["timeline"], "tasks": [task.model_dump(mode="json")],
            "coordinator_decision": None,
        }, as_node="respond")
        events = await HomeworkAssistantService(self.db).stream_message(
            self.conversation_id, self.teacher_id, "Run the task", homework_marking_graph=graph,
        )
        async for event in events:
            if event["event"] == "state" and event["data"]["tasks"][0]["status"] == "running":
                self.assertEqual(caller.await_count, 1)
                self.assertEqual(event["data"]["timeline"][-1]["kind"], "task_started")
                self.assertEqual((await graph.aget_state(config)).values["tasks"][0]["status"], "running")
                break
        else:
            self.fail("No running-task event was delivered")
        remaining = [event async for event in events]
        self.assertEqual(remaining[-1]["event"], "done")
        final = remaining[-2]["data"]
        self.assertEqual(final["timeline"][-1]["message"].content, "Raw processing is not implemented yet.")
        self.assertEqual(final["tasks"][0]["status"], "result_ready")
        self.assertFalse((await graph.aget_state(config)).next)

    async def test_message_reuses_thread_and_sends_only_new_message(self):
        response = await self.client.post(self.path, json={"message": "  Explain the result  "})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {
            "conversation_id": self.conversation_id,
            "response": "New reply", "tasks": self.saved["tasks"],
        })
        self.db.homework.find_first.assert_awaited_once_with(where={
            "conversation_id": self.conversation_id, "teacher_id": self.teacher_id,
        })
        self.graph.aget_state.assert_awaited_once_with({
            "configurable": {"thread_id": self.conversation_id},
        })
        self.graph.ainvoke.assert_awaited_once()
        invocation = self.graph.ainvoke.call_args
        self.assertEqual(set(invocation.args[0]), {"timeline"})
        timeline = invocation.args[0]["timeline"]
        message = timeline[-1]["message"]
        self.assertIsInstance(message, HumanMessage)
        self.assertEqual(message.content, "Explain the result")
        self.assertEqual(timeline[:-1], self.saved["timeline"])
        self.assertEqual(timeline[-1], {
            "id": message.id, "kind": "message", "message": message,
        })
        self.assertEqual(len(self.saved["timeline"]), 3)
        self.assertEqual(invocation.kwargs, {
            "config": {"configurable": {"thread_id": self.conversation_id}},
        })

    async def test_activity_only_result_has_no_conversation_response(self):
        self.graph.ainvoke.return_value = {
            "timeline": [self.saved["timeline"][1]], "tasks": self.saved["tasks"],
        }
        response = await self.client.post(self.path, json={"message": "Explain the result"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIsNone(response.json()["response"])

    async def test_rejects_invalid_body_before_database_or_graph_access(self):
        for body in ({}, {"message": "   "}, {"message": 42},
                     {"message": "Hello", "initial_task_type": "raw_homework_processing"}):
            with self.subTest(body=body):
                response = await self.client.post(self.path, json=body)
                self.assertEqual(response.status_code, 422, response.text)
        self.db.homework.find_first.assert_not_awaited()
        self.graph.aget_state.assert_not_awaited()
        self.graph.ainvoke.assert_not_awaited()

    async def test_rejects_malformed_conversation_id(self):
        response = await self.client.post(
            "/homework-assistant/conversations/not-a-uuid/messages", json={"message": "Hello"},
        )
        self.assertEqual(response.status_code, 422)
        self.db.homework.find_first.assert_not_awaited()
        self.graph.aget_state.assert_not_awaited()

    async def test_rejects_invalid_teacher_identity(self):
        for teacher_id in ("debug-user", None):
            with self.subTest(teacher_id=teacher_id):
                self.identity["sub"] = teacher_id
                response = await self.client.post(self.path, json={"message": "Hello"})
                self.assertEqual(response.status_code, 403)
        self.db.homework.find_first.assert_not_awaited()
        self.graph.aget_state.assert_not_awaited()
        self.graph.ainvoke.assert_not_awaited()

    async def test_missing_or_unowned_conversation_does_not_read_checkpoint(self):
        self.db.homework.find_first.return_value = None
        response = await self.client.post(self.path, json={"message": "Hello"})
        self.assertEqual(response.status_code, 404)
        self.graph.aget_state.assert_not_awaited()
        self.graph.ainvoke.assert_not_awaited()

    async def test_empty_or_unfinished_conversation_does_not_invoke_graph(self):
        for scenario, snapshot in (
            ("empty", SimpleNamespace(values={}, next=())),
            ("unfinished", SimpleNamespace(values=self.saved, next=("execute_task",))),
        ):
            with self.subTest(scenario=scenario):
                self.graph.aget_state.return_value = snapshot
                response = await self.client.post(self.path, json={"message": "Hello"})
                self.assertEqual(response.status_code, 409, response.text)
        self.graph.ainvoke.assert_not_awaited()

    async def test_follow_up_preserves_checkpointed_messages_and_tasks(self):
        coordinator_inputs = []

        def coordinate(state):
            coordinator_inputs.append(state)
            return {"coordinator_decision": {
                "proposal": {"action": "respond", "response": f"Reply to: {state['timeline'][-1]['message'].content}"},
                "validation_error": {"errors": [], "correction_attempts": 0},
            }}

        def unexpected_task_action(state, config):
            raise AssertionError("A follow-up message must enter the coordinator")

        graph = build_coordinator_graph(
            initial_dispatch=unexpected_task_action,
            coordinator=coordinate,
            validate_decision=lambda state: {},
            create_task=unexpected_task_action,
            dispatch_task=unexpected_task_action,
            execute_task=unexpected_task_action,
            complete_task=unexpected_task_action,
            respond=respond,
            checkpointer=InMemorySaver(),
        )
        config = {"configurable": {"thread_id": self.conversation_id}}
        previous_question = HumanMessage(id="previous-question", content="Previous question")
        await graph.ainvoke({
            "timeline": [
                {"id": previous_question.id, "kind": "message", "message": previous_question},
            ],
            "tasks": self.saved["tasks"], "coordinator_decision": None,
        }, config=config)
        self.app.state.homework_marking_graph = graph
        response = await self.client.post(self.path, json={"message": "Explain the result"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["response"], "Reply to: Explain the result")
        snapshot = await graph.aget_state(config)
        self.assertEqual(snapshot.values["tasks"], self.saved["tasks"])
        self.assertEqual([entry["message"].content for entry in snapshot.values["timeline"]], [
            "Previous question", "Reply to: Previous question",
            "Explain the result", "Reply to: Explain the result",
        ])
        self.assertTrue(all(
            entry["id"] == entry["message"].id for entry in snapshot.values["timeline"]
        ))
        self.assertEqual(len(coordinator_inputs), 2)
        self.assertFalse(snapshot.next)
