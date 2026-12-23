"""Offline integration checks for the compiled extraction subgraph."""

import unittest
from unittest.mock import AsyncMock, Mock, patch

from langgraph.checkpoint.memory import InMemorySaver

from src.ai_agents.coordinator.agent_configuration import HOMEWORK_MARKING, HOMEWORK_MARKING_TASK_REGISTRY
from src.ai_agents.coordinator.graph import build_coordinator_graph
from src.ai_agents.coordinator.nodes.complete_task import complete_task
from src.ai_agents.coordinator.nodes.coordinator import build_coordinator
from src.ai_agents.coordinator.nodes.create_task import create_task
from src.ai_agents.coordinator.nodes.dispatch_task import dispatch_task
from src.ai_agents.coordinator.nodes.execute_task import build_execute_task
from src.ai_agents.coordinator.nodes.initial_dispatch import build_initial_dispatch
from src.ai_agents.coordinator.nodes.respond import respond
from src.ai_agents.coordinator.nodes.task_validation import build_validation_node
from src.ai_agents.coordinator.raw_homework_processing.graph import build_raw_homework_graph
from src.ai_agents.coordinator.raw_homework_processing.materials import PreparedMaterials
from src.ai_agents.coordinator.state import Task


LOADER = "src.ai_agents.coordinator.raw_homework_processing.nodes.extract_materials.load_materials"


class RawHomeworkGraphTests(unittest.IsolatedAsyncioTestCase):
    def extraction(self):
        return {"artifact": {"questions": [{"label": "1", "question_text": "Calculate 2 + 3."}]}, "issues": []}

    async def test_injected_factory_runs_extraction(self):
        caller = AsyncMock(return_value=(self.extraction(), {"ok": True}))
        factory = Mock(return_value=caller)
        graph = build_raw_homework_graph(factory)
        task = Task(task_type="raw_homework_processing", title="Materials", status="running")
        with patch(LOADER, AsyncMock(return_value=PreparedMaterials([], {}))):
            output = await graph.ainvoke({"task": task.model_dump(mode="json")})
        self.assertEqual(output["task"]["status"], "result_ready")
        self.assertIsNone(output["task"]["error"])
        self.assertEqual(output["task"]["task_id"], task.task_id)
        self.assertEqual(output["task"]["result"]["questions"][0]["label"], "1")
        factory.assert_called_once_with("thinking")
        self.assertIn("extract_materials", graph.get_graph().nodes)
        self.assertNotIn("placeholder", graph.get_graph().nodes)

    async def test_extraction_returns_to_parent_and_is_checkpointed(self):
        extraction_caller = AsyncMock(return_value=(self.extraction(), {"ok": True}))
        coordinator_caller = AsyncMock(return_value=(
            {"action": "respond", "response": "The question is ready for your approval."}, {"ok": True},
        ))
        registry = HOMEWORK_MARKING_TASK_REGISTRY
        saver = InMemorySaver()
        graph = build_coordinator_graph(
            initial_dispatch=build_initial_dispatch(registry),
            coordinator=build_coordinator(
                lambda tier: coordinator_caller, task_registry=registry,
                coordinator_instructions=HOMEWORK_MARKING.coordinator_instructions,
            ),
            validate_decision=build_validation_node(registry),
            create_task=create_task,
            dispatch_task=dispatch_task,
            execute_task=build_execute_task({"raw_homework_processing": build_raw_homework_graph(lambda tier: extraction_caller)}),
            complete_task=complete_task,
            respond=respond,
            checkpointer=saver,
        )
        config = {"configurable": {
            "thread_id": "extraction-integration",
            "initial_task_type": "raw_homework_processing",
            "initial_task_inputs": {"homework_id": "homework-1"},
        }}
        with patch(LOADER, AsyncMock(return_value=PreparedMaterials([], {}))):
            updates = [update async for update in graph.astream(
                {"timeline": [], "tasks": [], "coordinator_decision": None}, config=config, stream_mode="values",
            )]
        self.assertTrue(any(update["tasks"] and update["tasks"][0]["status"] == "running" for update in updates))
        final = updates[-1]
        self.assertEqual(final["timeline"][-1]["message"].content, "The question is ready for your approval.")
        self.assertEqual(final["tasks"][0]["status"], "result_ready")
        self.assertIsNone(final["tasks"][0]["error"])
        saved = await graph.aget_state({"configurable": {"thread_id": "extraction-integration"}})
        self.assertEqual(saved.values["tasks"], final["tasks"])
        self.assertEqual(saved.next, ())
        context = coordinator_caller.call_args.args[0][1].content
        self.assertIn("Calculate 2 + 3.", context)
        self.assertNotIn("base64", str(saved.values["tasks"]))


if __name__ == "__main__":
    unittest.main()
