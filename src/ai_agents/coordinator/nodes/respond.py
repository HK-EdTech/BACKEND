"""Add the coordinator's response to the shared conversation."""

from uuid import uuid4

from langchain_core.messages import AIMessage

from ..state import CoordinatorState


def respond(state: CoordinatorState) -> dict:
    proposal = state["coordinator_decision"]["proposal"]

    # Validation has ensured that respond contains nonblank text.
    message = AIMessage(id=str(uuid4()), content=proposal["response"])

    return {
        "timeline": [
            *state.get("timeline", []),
            {
                "id": message.id,
                "kind": "message",
                "message": message,
            },
        ],
    }
