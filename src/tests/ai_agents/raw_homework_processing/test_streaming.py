"""Offline checks for initial-processing streaming and conversation replay."""

import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from fastapi import FastAPI, Request
from httpx import ASGITransport, AsyncClient
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver

from src.ai_agents.coordinator.agent_configuration import HOMEWORK_MARKING, TaskStatus
from src.ai_agents.coordinator.runtime import build_runtime_graph
from src.ai_agents.coordinator.state import Task
from src.modules.scan_and_mark.raw_homework_processing_controller import (
    get_raw_homework_processing_service,
    router,
)
from src.modules.scan_and_mark.raw_homework_processing_service import RawHomeworkProcessingService
from src.tests.ai_agents.raw_homework_processing import test_infrastructure as infrastructure


class RawHomeworkStreamingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.teacher_id = "5a32ca73-354b-4ad8-bcc5-8e10631c2a29"
        self.db, self.homework, _, self.graph = infrastructure.InfrastructureTests().homework_fixture()
        self.homework.id = "5a32ca73-354b-4ad8-bcc5-8e10631c2a32"

        async def save_id(**kwargs):
            self.homework.conversation_id = kwargs["data"]["conversation_id"]
            return 1

        self.db.homework.update_many.side_effect = save_id
        self.service = RawHomeworkProcessingService(self.db)
        self.app = FastAPI()
        self.app.include_router(router)
        self.app.state.homework_marking_graph = self.graph
        self.app.dependency_overrides[get_raw_homework_processing_service] = lambda: self.service
        self.identity = {"sub": self.teacher_id}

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

    async def test_initial_running_state_arrives_before_coordinator_response(self):
        caller = AsyncMock(return_value=(
            {"action": "respond", "response": "Raw processing is not implemented yet."}, {"ok": True},
        ))
        graph = build_runtime_graph(
            lambda tier: caller, checkpointer=InMemorySaver(), configuration=HOMEWORK_MARKING,
        )
        events = await self.service.stream_process(
            self.homework.id, self.teacher_id, homework_marking_graph=graph,
        )
        self.assertIsNotNone(self.homework.conversation_id)
        caller.assert_not_awaited()
        async for event in events:
            tasks = event["data"].get("tasks", [])
            if tasks and tasks[0]["status"] == "running":
                caller.assert_not_awaited()
                self.assertEqual(event["data"]["timeline"][-1]["kind"], "task_started")
                break
        else:
            self.fail("No initial running-task event was delivered")
        remaining = [event async for event in events]
        self.assertEqual(remaining[-1]["event"], "done")
        final = remaining[-2]["data"]
        self.assertEqual(final["timeline"][-1]["message"].content, "Raw processing is not implemented yet.")
        self.assertEqual(final["tasks"][0]["inputs"]["submissions"], [{"id": "submission-1"}])
        caller.assert_awaited_once()
        replay = [event async for event in await self.service.stream_process(
            self.homework.id, self.teacher_id, homework_marking_graph=graph,
        )]
        self.assertEqual([event["event"] for event in replay], ["state", "done"])
        self.assertEqual(replay[0]["data"], final)
        caller.assert_awaited_once()
        self.db.homework.update_many.assert_awaited_once()

    async def test_stream_api_encodes_events_and_replays_without_rerunning(self):
        async def stream(state, *, config, stream_mode):
            self.assertEqual(stream_mode, "values")
            self.assertEqual(config["configurable"]["initial_task_type"], "raw_homework_processing")
            self.assertEqual(config["configurable"]["initial_task_inputs"]["submissions"], [{"id": "submission-1"}])
            yield state
            task = Task(task_type="raw_homework_processing", title="Homework materials", status="running")
            activity = {"id": "execution-1", "kind": "task_started", "task_id": task.task_id, "label": "Running: Homework materials"}
            yield {"timeline": [activity], "tasks": [task.model_dump(mode="json")]}
            task.status = TaskStatus.RESULT_READY
            reply = AIMessage(id="reply-1", content="請確認。\nComplete reply.")
            final = {"timeline": [activity, {"id": reply.id, "kind": "message", "message": reply}], "tasks": [task.model_dump(mode="json")]}
            yield final
            self.graph.aget_state.return_value = SimpleNamespace(values=final, next=())

        self.graph.astream = Mock(side_effect=stream)
        first = self.decode_events(await self.client.post(
            "/raw-homework/process/stream", json={"homework_id": self.homework.id},
        ))
        self.assertEqual([name for name, _ in first], ["state", "state", "state", "done"])
        self.assertEqual(first[1][1]["tasks"][0]["status"], "running")
        self.assertEqual(first[-2][1]["timeline"][-1]["message"]["content"], "請確認。\nComplete reply.")
        self.assertTrue(all(data["conversation_id"] == self.homework.conversation_id for _, data in first))
        replay = self.decode_events(await self.client.post(
            "/raw-homework/process/stream", json={"homework_id": self.homework.id},
        ))
        self.assertEqual([name for name, _ in replay], ["state", "done"])
        self.assertEqual(replay[0][1], first[-2][1])
        self.graph.astream.assert_called_once()
        self.graph.ainvoke.assert_not_awaited()
        self.db.homework.update_many.assert_awaited_once()

    async def test_stream_reuses_winning_conversation_after_competing_assignment(self):
        winner_id = "5a32ca73-354b-4ad8-bcc5-8e10631c2a33"

        async def competing_assignment(**kwargs):
            self.homework.conversation_id = winner_id
            return 0

        self.db.homework.update_many.side_effect = competing_assignment
        self.graph.astream = Mock()
        events = [event async for event in await self.service.stream_process(
            self.homework.id, self.teacher_id, homework_marking_graph=self.graph,
        )]
        self.assertEqual([event["event"] for event in events], ["state", "done"])
        self.assertEqual(events[0]["data"]["conversation_id"], winner_id)
        self.assertEqual(self.db.homework.find_first.await_count, 2)
        self.graph.astream.assert_not_called()
        self.graph.ainvoke.assert_not_awaited()

    async def test_preflight_failures_remain_http_errors(self):
        for scenario, expected in (
            ("missing", 404), ("identity", 403), ("submissions", 422),
            ("upload", 409), ("unfinished", 409), ("empty", 409), ("uuid", 422),
        ):
            with self.subTest(scenario=scenario):
                db, homework, document, graph = infrastructure.InfrastructureTests().homework_fixture()
                homework.id = self.homework.id
                graph.astream = Mock()
                if scenario == "missing":
                    db.homework.find_first.return_value = None
                elif scenario == "submissions":
                    homework.homework_submission_onetime = []
                elif scenario == "upload":
                    document.status = "uploading"
                elif scenario in ("unfinished", "empty"):
                    homework.conversation_id = "5a32ca73-354b-4ad8-bcc5-8e10631c2a33"
                    graph.aget_state.return_value = SimpleNamespace(
                        values={} if scenario == "empty" else {"timeline": [], "tasks": []},
                        next=("execute_task",) if scenario == "unfinished" else (),
                    )
                self.service = RawHomeworkProcessingService(db)
                self.app.state.homework_marking_graph = graph
                self.identity["sub"] = "debug-user" if scenario == "identity" else self.teacher_id
                response = await self.client.post("/raw-homework/process/stream", json={
                    "homework_id": "bad" if scenario == "uuid" else homework.id,
                })
                self.assertEqual(response.status_code, expected, response.text)
                self.assertTrue(response.headers["content-type"].startswith("application/json"))
                graph.astream.assert_not_called()
                graph.ainvoke.assert_not_awaited()
                db.homework.update_many.assert_not_awaited()

    async def test_execution_failure_emits_error_and_preserves_assigned_id(self):
        async def stream(state, **kwargs):
            yield state
            raise RuntimeError("Private provider details")

        self.graph.astream = Mock(side_effect=stream)
        with patch("src.modules.scan_and_mark.raw_homework_processing_service.logger.exception") as log:
            events = self.decode_events(await self.client.post(
                "/raw-homework/process/stream", json={"homework_id": self.homework.id},
            ))
        self.assertEqual([name for name, _ in events], ["state", "error"])
        self.assertEqual(events[-1][1]["conversation_id"], self.homework.conversation_id)
        self.assertIsNotNone(self.homework.conversation_id)
        self.assertNotIn("Private provider details", str(events))
        self.db.homework.update_many.assert_awaited_once()
        log.assert_called_once()
