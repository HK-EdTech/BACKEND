"""Offline checks for infrastructure retained during the graph rebuild."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import UUID
from langchain_core.messages import AIMessage, HumanMessage
from fastapi import HTTPException
from ai_agents.llm import OpenRouterCaller
from src.modules.scan_and_mark.raw_homework_processing_service import RawHomeworkProcessingService

def response(text):
    return AIMessage(content=text, usage_metadata={"input_tokens": 2, "output_tokens": 3, "total_tokens": 5})

class InfrastructureTests(unittest.IsolatedAsyncioTestCase):
    def caller(self, replies):
        fake = AsyncMock()
        fake.ainvoke.side_effect = replies
        with patch("ai_agents.llm.build_chat_model", return_value=fake):
            caller = OpenRouterCaller("cheap", "unused", max_retries=2)
        return caller, fake

    async def test_text_and_explicit_format(self):
        caller, fake = self.caller([response("Review complete.")])
        messages = [HumanMessage(content="Review")]
        with self.assertRaises(TypeError):
            await caller(messages, "review")
        result, meta = await caller(messages, "review", response_format="text")
        self.assertEqual(result, "Review complete.")
        self.assertEqual(meta["usage"]["total_tokens"], 5)
        self.assertEqual(fake.ainvoke.call_args.args[0], messages)

    async def test_json_retry_counts_all_usage(self):
        caller, fake = self.caller([response("invalid"), response('{"arbitrary": [1, 2]}')])
        result, meta = await caller([], "review", response_format="json")
        self.assertEqual(result, {"arbitrary": [1, 2]})
        self.assertEqual(meta["attempts"], 2)
        self.assertEqual(meta["usage"]["total_tokens"], 10)
        self.assertTrue(meta["ok"])
        self.assertEqual(set(fake.ainvoke.call_args.kwargs), {"config"})

    async def test_failure_and_invalid_format(self):
        caller, fake = self.caller([RuntimeError("offline"), RuntimeError("offline")])
        with self.assertRaises(ValueError):
            await caller([], "review", response_format="xml")
        result, meta = await caller([], "review", response_format="text")
        self.assertIsNone(result)
        self.assertFalse(meta["ok"])
        self.assertEqual(meta["attempts"], 2)

    def homework_fixture(self):
        document = SimpleNamespace(
            id="document-1", file_name="questions.pdf", file_path="homework/questions.pdf",
            content_type="application/pdf", checksum="checksum", status="raw_homework_processing", err=None,
        )
        submission = SimpleNamespace(**{
            **vars(document), "id": "submission-1", "file_name": "submission.pdf",
            "file_path": "homework/submission.pdf", "student_name": "Student",
        })
        homework = SimpleNamespace(
            id="homework-1", title="Algebra", subject="Mathematics", level="Secondary 1",
            conversation_id=None,
            homework_type="onetime", classes=None, homework_classes=[],
            homework_submission_onetime=[submission], homework_submission_class=[],
            homework_question_document=document, marking_scheme=None,
            question_text="Solve x + 1 = 2", marking_guidance="Show working",
            marking_answers="x = 1", question_filter="1",
        )
        db = SimpleNamespace(homework=SimpleNamespace(
            find_first=AsyncMock(return_value=homework), update_many=AsyncMock(return_value=1),
        ))
        saved_state = {
            "timeline": [{
                "id": "reply-1", "kind": "message",
                "message": AIMessage(id="reply-1", content="Review is ready."),
            }],
            "tasks": [{"task_id": "task-1"}],
        }
        graph = SimpleNamespace(
            ainvoke=AsyncMock(return_value=saved_state),
            aget_state=AsyncMock(return_value=SimpleNamespace(values=saved_state, next=())),
        )
        return db, homework, document, graph

    async def test_service_loads_owned_homework_and_initial_graph_inputs(self):
        db, homework, document, graph = self.homework_fixture()
        teacher_id = "5a32ca73-354b-4ad8-bcc5-8e10631c2a29"
        with patch.dict("os.environ", {"SUPABASE_STORAGE_BUCKET_PATH": "storage/v1/object/upload/sign/homework"}):
            result = await RawHomeworkProcessingService(db).process(
                homework.id, teacher_id, homework_marking_graph=graph,
            )
        self.assertEqual(db.homework.find_first.call_args.kwargs["where"],
                         {"id": homework.id, "teacher_id": teacher_id})
        state = graph.ainvoke.call_args.args[0]
        self.assertEqual(state, {"timeline": [], "tasks": [], "coordinator_decision": None})
        runtime = graph.ainvoke.call_args.kwargs["config"]["configurable"]
        self.assertEqual(runtime["thread_id"], result["conversation_id"])
        self.assertEqual(str(UUID(result["conversation_id"])), result["conversation_id"])
        db.homework.update_many.assert_awaited_once_with(
            where={"id": homework.id, "teacher_id": teacher_id, "conversation_id": None},
            data={"conversation_id": result["conversation_id"]},
        )
        graph.aget_state.assert_not_awaited()
        self.assertEqual(runtime["initial_task_type"], "raw_homework_processing")
        inputs = runtime["initial_task_inputs"]
        self.assertEqual(inputs["question_document"]["file_path"], document.file_path)
        self.assertEqual(inputs["submissions"], [{"id": "submission-1"}])
        self.assertEqual(inputs["storage_bucket"], "homework")
        self.assertEqual(inputs["extra_information"]["question_text"], homework.question_text)
        self.assertIsNone(inputs["marking_scheme"])
        self.assertNotIn("image_bundle", runtime)
        self.assertEqual(result["response"], "Review is ready.")

    async def test_service_keeps_class_submission_ids_and_criteria_document_references(self):
        db, homework, document, graph = self.homework_fixture()
        homework.homework_submission_onetime = []
        homework.homework_submission_class = [SimpleNamespace(**{
            **vars(document), "id": "class-submission-1", "student_id": "student-1",
        })]
        homework.marking_scheme = SimpleNamespace(**{
            **vars(document), "id": "scheme-1", "file_name": "scheme.pdf",
            "file_path": "homework/scheme.pdf",
        })
        await RawHomeworkProcessingService(db).process(
            homework.id, "5a32ca73-354b-4ad8-bcc5-8e10631c2a29", homework_marking_graph=graph,
        )
        inputs = graph.ainvoke.call_args.kwargs["config"]["configurable"]["initial_task_inputs"]
        self.assertEqual(inputs["submissions"], [{"id": "class-submission-1"}])
        self.assertEqual(inputs["question_document"], RawHomeworkProcessingService._document(document))
        self.assertEqual(inputs["marking_scheme"], {
            "id": "scheme-1", "file_name": "scheme.pdf", "file_path": "homework/scheme.pdf",
            "content_type": "application/pdf", "checksum": "checksum",
        })

    async def test_service_reuses_saved_conversation_without_initial_processing(self):
        db, homework, document, graph = self.homework_fixture()
        homework.conversation_id = "5a32ca73-354b-4ad8-bcc5-8e10631c2a30"
        # Restoring saved work must not depend on the current upload state.
        document.status = "uploading"
        homework.homework_submission_onetime = []
        with patch("src.modules.scan_and_mark.raw_homework_processing_service.uuid4") as generate_id:
            result = await RawHomeworkProcessingService(db).process(
                homework.id, "5a32ca73-354b-4ad8-bcc5-8e10631c2a29", homework_marking_graph=graph,
            )
        self.assertEqual(result, {
            "conversation_id": homework.conversation_id,
            "response": "Review is ready.", "tasks": [{"task_id": "task-1"}],
        })
        graph.aget_state.assert_awaited_once_with({
            "configurable": {"thread_id": homework.conversation_id},
        })
        generate_id.assert_not_called()
        graph.ainvoke.assert_not_awaited()
        db.homework.update_many.assert_not_awaited()

    async def test_service_reuses_winning_conversation_after_competing_assignment(self):
        db, homework, _, graph = self.homework_fixture()
        winner_id = "5a32ca73-354b-4ad8-bcc5-8e10631c2a31"

        async def competing_assignment(**kwargs):
            homework.conversation_id = winner_id
            return 0

        db.homework.update_many.side_effect = competing_assignment
        result = await RawHomeworkProcessingService(db).process(
            homework.id, "5a32ca73-354b-4ad8-bcc5-8e10631c2a29", homework_marking_graph=graph,
        )
        self.assertEqual(result["conversation_id"], winner_id)
        self.assertEqual(db.homework.find_first.await_count, 2)
        graph.aget_state.assert_awaited_once_with({"configurable": {"thread_id": winner_id}})
        graph.ainvoke.assert_not_awaited()

    async def test_service_does_not_restart_empty_or_unfinished_conversations(self):
        for scenario in ("empty", "unfinished"):
            with self.subTest(scenario=scenario):
                db, homework, _, graph = self.homework_fixture()
                homework.conversation_id = "5a32ca73-354b-4ad8-bcc5-8e10631c2a30"
                if scenario == "empty":
                    graph.aget_state.return_value = SimpleNamespace(values={}, next=())
                else:
                    graph.aget_state.return_value.next = ("execute_task",)
                with self.assertRaises(HTTPException) as caught:
                    await RawHomeworkProcessingService(db).process(
                        homework.id, "5a32ca73-354b-4ad8-bcc5-8e10631c2a29", homework_marking_graph=graph,
                    )
                self.assertEqual(caught.exception.status_code, 409)
                graph.ainvoke.assert_not_awaited()
                db.homework.update_many.assert_not_awaited()

    async def test_service_keeps_conversation_id_after_initial_run_failure(self):
        db, homework, _, graph = self.homework_fixture()

        async def save_id(**kwargs):
            homework.conversation_id = kwargs["data"]["conversation_id"]
            return 1

        db.homework.update_many.side_effect = save_id
        graph.ainvoke.side_effect = RuntimeError("graph unavailable")
        graph.aget_state.return_value = SimpleNamespace(values={}, next=())
        service = RawHomeworkProcessingService(db)
        with self.assertRaisesRegex(RuntimeError, "graph unavailable"):
            await service.process(
                homework.id, "5a32ca73-354b-4ad8-bcc5-8e10631c2a29", homework_marking_graph=graph,
            )
        saved_id = homework.conversation_id
        self.assertIsNotNone(saved_id)
        with self.assertRaises(HTTPException) as caught:
            await service.process(
                homework.id, "5a32ca73-354b-4ad8-bcc5-8e10631c2a29", homework_marking_graph=graph,
            )
        self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(homework.conversation_id, saved_id)
        db.homework.update_many.assert_awaited_once()
        graph.ainvoke.assert_awaited_once()

    async def test_service_rejects_missing_or_unowned_homework(self):
        db, homework, _, graph = self.homework_fixture()
        db.homework.find_first.return_value = None
        with self.assertRaises(HTTPException) as caught:
            await RawHomeworkProcessingService(db).process(
                homework.id, "5a32ca73-354b-4ad8-bcc5-8e10631c2a29", homework_marking_graph=graph,
            )
        self.assertEqual(caught.exception.status_code, 404)
        graph.ainvoke.assert_not_awaited()
        graph.aget_state.assert_not_awaited()
        db.homework.update_many.assert_not_awaited()

    async def test_service_rejects_unfinished_documents_and_empty_submissions(self):
        for target in ("onetime_submission", "class_submission", "question_document", "marking_scheme"):
            for scenario in ("uploading", "failed", "missing_path"):
                with self.subTest(target=target, scenario=scenario):
                    db, homework, document, graph = self.homework_fixture()
                    if target == "onetime_submission":
                        record = homework.homework_submission_onetime[0]
                    elif target == "class_submission":
                        record = homework.homework_submission_onetime.pop()
                        homework.homework_submission_class = [record]
                    elif target == "marking_scheme":
                        record = SimpleNamespace(**vars(document))
                        homework.marking_scheme = record
                    else:
                        record = document
                    if scenario == "failed":
                        record.err = "upload_failed"
                    elif scenario == "missing_path":
                        record.file_path = ""
                    else:
                        record.status = "uploading"
                    with self.assertRaises(HTTPException) as caught:
                        await RawHomeworkProcessingService(db).process(
                            homework.id, "5a32ca73-354b-4ad8-bcc5-8e10631c2a29", homework_marking_graph=graph,
                        )
                    self.assertEqual(caught.exception.status_code, 409)
                    graph.ainvoke.assert_not_awaited()
                    db.homework.update_many.assert_not_awaited()

        db, homework, _, graph = self.homework_fixture()
        homework.homework_submission_onetime = []
        with self.assertRaises(HTTPException) as caught:
            await RawHomeworkProcessingService(db).process(
                homework.id, "5a32ca73-354b-4ad8-bcc5-8e10631c2a29", homework_marking_graph=graph,
            )
        self.assertEqual(caught.exception.status_code, 422)
        graph.ainvoke.assert_not_awaited()
        db.homework.update_many.assert_not_awaited()

    async def test_service_rejects_debug_identity_without_database_access(self):
        db, homework, _, graph = self.homework_fixture()
        with self.assertRaises(HTTPException) as caught:
            await RawHomeworkProcessingService(db).process(
                homework.id, "debug-user", homework_marking_graph=graph,
            )
        self.assertEqual(caught.exception.status_code, 403)
        db.homework.find_first.assert_not_awaited()
        db.homework.update_many.assert_not_awaited()
        graph.aget_state.assert_not_awaited()
        graph.ainvoke.assert_not_awaited()
