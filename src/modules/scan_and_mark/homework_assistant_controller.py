"""Read and continue existing homework assistant conversations."""

import json
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, StringConstraints

from ...database import prisma_client
from .homework_assistant_service import HomeworkAssistantService


router = APIRouter(prefix="/homework-assistant", tags=["Homework Assistant"])


class SendHomeworkAssistantMessageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


def get_homework_assistant_service() -> HomeworkAssistantService:
    return HomeworkAssistantService(prisma_client)


@router.get("/conversations/{conversation_id}")
async def get_conversation(
    conversation_id: UUID,
    request: Request,
    service: HomeworkAssistantService = Depends(get_homework_assistant_service),
):
    """Read the saved timeline and tasks without running the graph."""
    return await service.get_conversation(
        conversation_id=str(conversation_id),
        teacher_id=request.state.user.get("sub"),
        homework_marking_graph=request.app.state.homework_marking_graph,
    )


@router.post("/conversations/{conversation_id}/messages")
async def send_message(
    conversation_id: UUID,
    request: Request,
    body: SendHomeworkAssistantMessageRequest,
    service: HomeworkAssistantService = Depends(get_homework_assistant_service),
):
    """Continue a saved conversation without creating another initial task."""
    return await service.send_message(
        conversation_id=str(conversation_id),
        teacher_id=request.state.user.get("sub"),
        message=body.message,
        homework_marking_graph=request.app.state.homework_marking_graph,
    )


@router.post("/conversations/{conversation_id}/messages/stream")
async def stream_message(
    conversation_id: UUID,
    request: Request,
    body: SendHomeworkAssistantMessageRequest,
    service: HomeworkAssistantService = Depends(get_homework_assistant_service),
):
    """Stream timeline/task changes and complete replies, without token output."""
    # Await preparation before sending headers so access and state failures
    # retain their normal HTTP status instead of becoming stream events.
    events = await service.stream_message(
        conversation_id=str(conversation_id),
        teacher_id=request.state.user.get("sub"),
        message=body.message,
        homework_marking_graph=request.app.state.homework_marking_graph,
    )

    async def encode_events():
        async for event in events:
            data = json.dumps(jsonable_encoder(event["data"]), ensure_ascii=False)
            yield f"event: {event['event']}\ndata: {data}\n\n"

    return StreamingResponse(
        encode_events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
