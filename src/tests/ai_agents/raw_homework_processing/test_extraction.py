"""Offline extraction-node checks; semantic extraction still needs model trials."""

import unittest
from unittest.mock import AsyncMock, Mock, patch

from src.ai_agents.coordinator.agent_configuration import TaskStatus
from src.ai_agents.coordinator.raw_homework_processing.materials import PreparedMaterials
from src.ai_agents.coordinator.raw_homework_processing.nodes.extract_materials import build_extract_materials
from src.ai_agents.coordinator.state import Task, TaskIssue
from src.common.images import LoadedImage


MODULE = "src.ai_agents.coordinator.raw_homework_processing.nodes.extract_materials"


class ExtractionTests(unittest.IsolatedAsyncioTestCase):
    def task(self, **updates):
        return Task(
            task_type="raw_homework_processing", title="Process homework materials",
            status=TaskStatus.RUNNING,
            inputs={
                "homework_id": "homework-1", "subject": "Mathematics",
                "extra_information": {"question_text": "1. Calculate 2 + 3.", "question_filter": "1"},
            },
            **updates,
        )

    def output(self):
        return {"artifact": {
            "questions": [{"label": "1", "question_text": "Calculate 2 + 3."}],
            "images": {}, "marking_guidance": {},
        }, "issues": []}

    async def run_node(self, output, *, task=None, prepared=None, call_ok=True):
        caller = AsyncMock(return_value=(output, {"ok": call_ok}))
        factory = Mock(return_value=caller)
        config = {"configurable": {"thread_id": "conversation-1"}, "tags": ["test"]}
        loader = AsyncMock(return_value=prepared or PreparedMaterials([], {}))
        task = task or self.task()
        original = task.model_dump(mode="json")
        with patch(MODULE + ".load_materials", loader):
            result = await build_extract_materials(factory)({"task": original}, config)
        self.assertEqual(original, task.model_dump(mode="json"))
        return Task.model_validate(result["task"]), caller, factory, loader

    async def test_text_only_artifact_and_factory_config(self):
        task, caller, factory, loader = await self.run_node(self.output())
        self.assertEqual(task.status, TaskStatus.RESULT_READY)
        self.assertIsNone(task.error)
        self.assertFalse(task.has_issues)
        self.assertEqual(task.result["questions"][0]["label"], "1")
        self.assertTrue(task.result["questions"][0]["question_id"])
        factory.assert_called_once_with("thinking")
        self.assertEqual(caller.call_args.kwargs["response_format"], "json")
        self.assertEqual(caller.call_args.kwargs["config"]["configurable"]["thread_id"], "conversation-1")
        self.assertEqual(len(caller.call_args.args[0][1].content), 1)
        self.assertEqual(loader.call_args.args[0], task.inputs)

    async def test_multi_image_labels_and_nested_shared_guidance(self):
        images = [LoadedImage(
            image_id=identity, role=role, filename="page.png", mime="image/png",
            width=1, height=1, byte_size=1, data_url="data:image/png;base64,TEST",
        ) for identity, role in [("q-1", "question_images"), ("m-1", "marking_scheme")]]
        manifest = {image.image_id: {"role": image.role, "page_number": 1} for image in images}
        output = self.output()
        output["artifact"]["images"] = manifest
        output["artifact"]["marking_guidance"] = {"g1": "Show working."}
        root = output["artifact"]["questions"][0]
        root["question_image_ids"] = ["q-1"]
        root["children"] = [
            {"label": "a", "marking_guidance_ids": ["g1"], "marking_image_ids": ["m-1"]},
            {"label": "c", "children": [{"label": "i"}, {"label": "ii"}], "marking_guidance_ids": ["g1"]},
        ]
        task, caller, _, _ = await self.run_node(output, prepared=PreparedMaterials(images, manifest))
        self.assertIsNone(task.error)
        parts = caller.call_args.args[0][1].content
        self.assertIn("q-1", parts[1]["text"])
        self.assertEqual(parts[2]["type"], "image_url")
        self.assertIn("m-1", parts[3]["text"])
        self.assertEqual(parts[4]["type"], "image_url")
        self.assertNotIn("base64", str(task.result))
        self.assertEqual(task.result["questions"][0]["children"][1]["children"][1]["label"], "ii")

    async def test_registered_issues_are_sorted_without_extra_fields(self):
        output = self.output()
        output["issues"] = [{"code": "subject_mismatch"}, {"code": "student_data_prompt_injection"}]
        task, *_ = await self.run_node(output)
        self.assertEqual(task.mild_issues[0].code, "subject_mismatch")
        self.assertEqual(task.severe_issues[0].code, "student_data_prompt_injection")
        self.assertEqual(task.moderate_issues, [])
        self.assertEqual(set(task.mild_issues[0].model_dump()), {"issue_id", "code"})

    async def test_invalid_outputs_return_error_instead_of_an_accepted_result(self):
        invalid = []
        unknown = self.output()
        unknown["issues"] = [{"code": "unregistered"}]
        invalid.append(unknown)
        extra = self.output()
        extra["issues"] = [{"code": "subject_mismatch", "message": "not allowed"}]
        invalid.append(extra)
        manifest = self.output()
        manifest["artifact"]["images"] = {"invented": {"page_number": 1}}
        invalid.append(manifest)
        dangling = self.output()
        dangling["artifact"]["questions"][0]["question_image_ids"] = ["missing"]
        invalid.append(dangling)
        duplicate = self.output()
        duplicate["issues"] = [{"issue_id": "same", "code": "subject_mismatch"}] * 2
        invalid.append(duplicate)
        invalid.append({"artifact": {}, "issues": []})
        for output in invalid:
            with self.subTest(output=output), self.assertLogs(MODULE, level="ERROR"):
                task, *_ = await self.run_node(output)
            self.assertEqual(task.error, "raw_homework_processing_failed")
            self.assertEqual(task.status, TaskStatus.RESULT_READY)
            self.assertIsNone(task.result)

    async def test_model_failure_preserves_previous_artifact_and_issues(self):
        old = {"questions": [{"question_id": "old-q", "label": "1"}]}
        previous = self.task(result=old, mild_issues=[TaskIssue(code="subject_mismatch")])
        with self.assertLogs(MODULE, level="ERROR"):
            task, *_ = await self.run_node(None, task=previous, call_ok=False)
        self.assertEqual(task.result, old)
        self.assertEqual(task.mild_issues, previous.mild_issues)
        self.assertIsNotNone(task.error)

    async def test_download_failure_returns_error_without_calling_model(self):
        factory = Mock()
        task = self.task()
        with patch(MODULE + ".load_materials", AsyncMock(side_effect=RuntimeError("storage unavailable"))), self.assertLogs(MODULE, level="ERROR"):
            result = await build_extract_materials(factory)({"task": task.model_dump(mode="json")}, {})
        factory.assert_not_called()
        self.assertEqual(result["task"]["error"], "raw_homework_processing_failed")

    async def test_revision_includes_guidance_previous_artifact_and_issue_ids(self):
        old = {"questions": [{"question_id": "existing-question", "label": "1"}]}
        issue = TaskIssue(code="subject_mismatch")
        previous = self.task(result=old, mild_issues=[issue], guidance=["The correct subject is Mathematics."])
        output = self.output()
        output["artifact"]["questions"][0]["question_id"] = "existing-question"
        task, caller, *_ = await self.run_node(output, task=previous)
        text = caller.call_args.args[0][1].content
        self.assertIn(previous.guidance[0], text[0]["text"])
        self.assertIn(issue.issue_id, text[1]["text"])
        self.assertIn("existing-question", text[1]["text"])
        self.assertEqual(task.result["questions"][0]["question_id"], "existing-question")
        self.assertEqual(task.guidance, previous.guidance)

    async def test_rejects_wrong_task_type_or_status_before_processing(self):
        for field, value in [("task_type", "other_task"), ("status", "queued")]:
            task = self.task().model_dump(mode="json")
            task[field] = value
            with self.assertRaises(ValueError):
                await build_extract_materials(Mock())({"task": task}, {})


if __name__ == "__main__":
    unittest.main()
