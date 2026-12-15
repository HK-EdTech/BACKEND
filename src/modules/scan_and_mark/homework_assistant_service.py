"""Read and continue owned homework conversations through the coordinator graph."""

import logging
from collections.abc import AsyncIterator
from uuid import UUID, uuid4

from fastapi import HTTPException
from langchain_core.messages import HumanMessage


logger = logging.getLogger(__name__)


class HomeworkAssistantService:
    def __init__(self, db):
        self.db = db

    async def _load_conversation(
        self,
        conversation_id: str,
        teacher_id: str,
        graph,
    ):
        try:
            UUID(teacher_id)
        except (ValueError, TypeError, AttributeError):
            raise HTTPException(status_code=403, detail="A valid teacher account is required")

        # A thread ID is not authorization: verify the linked homework owner
        # before reading or modifying its checkpointed conversation.
        homework = await self.db.homework.find_first(
            where={"conversation_id": conversation_id, "teacher_id": teacher_id},
        )
        if homework is None:
            raise HTTPException(status_code=404, detail="Conversation not found")

        config = {"configurable": {"thread_id": conversation_id}}
        snapshot = await graph.aget_state(config)
        if not snapshot.values:
            raise HTTPException(
                status_code=409,
                detail="Conversation has no saved graph state; initial processing must start first",
            )
        return snapshot

    async def get_conversation(
        self,
        conversation_id: str,
        teacher_id: str,
        *,
        homework_marking_graph,
    ) -> dict:
        snapshot = await self._load_conversation(conversation_id, teacher_id, homework_marking_graph)
        # Reading the latest checkpoint is allowed even when execution has not
        # finished. This method never starts or resumes graph execution.
        return {
            "conversation_id": conversation_id,
            "timeline": snapshot.values["timeline"],
            "tasks": snapshot.values["tasks"],
        }

    async def _prepare_message(
        self,
        conversation_id: str,
        teacher_id: str,
        message: str,
        *,
        homework_marking_graph,
    ) -> tuple[dict, dict]:
        message = message.strip()
        if not message:
            raise HTTPException(status_code=422, detail="Message must contain text")

        snapshot = await self._load_conversation(conversation_id, teacher_id, homework_marking_graph)
        if snapshot.next:
            raise HTTPException(
                status_code=409,
                detail="Conversation processing is still running or has unfinished execution",
            )

        timeline = snapshot.values["timeline"]
        human_message = HumanMessage(id=str(uuid4()), content=message)

        # Preserve the saved tasks and decision. Omitting the initial task
        # directive routes this turn to the coordinator.
        return (
            {"timeline": [
                *timeline,
                {"id": human_message.id, "kind": "message", "message": human_message},
            ]},
            {"configurable": {"thread_id": conversation_id}},
        )

    async def send_message(
        self,
        conversation_id: str,
        teacher_id: str,
        message: str,
        *,
        homework_marking_graph,
    ) -> dict:
        state, config = await self._prepare_message(
            conversation_id, teacher_id, message, homework_marking_graph=homework_marking_graph,
        )
        result = await homework_marking_graph.ainvoke(state, config=config)
        messages = [
            entry["message"] for entry in result["timeline"] if entry["kind"] == "message"
        ]
        return {
            "conversation_id": conversation_id,
            "response": messages[-1].content if messages else None,
            "tasks": result["tasks"],
        }

    async def stream_message(
        self,
        conversation_id: str,
        teacher_id: str,
        message: str,
        *,
        homework_marking_graph,
    ) -> AsyncIterator[dict]:
        state, config = await self._prepare_message(
            conversation_id, teacher_id, message, homework_marking_graph=homework_marking_graph,
        )

        async def events():
            previous = None
            try:
                async for update in homework_marking_graph.astream(
                    state, config=config, stream_mode="values",
                ):
                    # Publish application-visible state only. Coordinator
                    # proposals and validation-only updates stay internal.
                    data = {
                        "conversation_id": conversation_id,
                        "timeline": update["timeline"],
                        "tasks": update["tasks"],
                    }
                    if data != previous:
                        yield {"event": "state", "data": data}
                        previous = data
            except Exception:
                logger.exception("Homework assistant stream failed for conversation %s", conversation_id)
                yield {
                    "event": "error",
                    "data": {
                        "conversation_id": conversation_id,
                        "message": "Conversation processing failed. Reload the conversation to inspect its saved state.",
                    },
                }
                return
            yield {"event": "done", "data": {"conversation_id": conversation_id}}

        return events()
