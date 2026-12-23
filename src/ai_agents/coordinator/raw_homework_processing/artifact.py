"""Question-tree artifacts prepared for coordinator and later marking tasks."""

from uuid import uuid4

from pydantic import Field, JsonValue, model_validator

from ..state import Contract, TaskIssue


class QuestionNode(Contract):
    """One question or subquestion; parent text remains shared context."""

    question_id: str = Field(default_factory=lambda: str(uuid4()), min_length=1)
    label: str = Field(min_length=1)
    question_text: str = ""
    question_image_ids: list[str] = Field(default_factory=list)
    marking_answers: list[str] = Field(default_factory=list)
    marking_guidance_ids: list[str] = Field(default_factory=list)
    marking_image_ids: list[str] = Field(default_factory=list)
    # Detailed source-reference fields will be agreed separately.
    source_refs: list[dict[str, JsonValue]] = Field(default_factory=list)
    children: list["QuestionNode"] = Field(default_factory=list)


class RawHomeworkArtifact(Contract):
    """Selected questions and the material catalogs their IDs refer to.

    Image entries hold durable source metadata, not image bytes or temporary
    signed URLs. Guidance applying to several nodes is stored once and its ID
    is attached to each applicable node.
    """

    questions: list[QuestionNode] = Field(default_factory=list)
    images: dict[str, dict[str, JsonValue]] = Field(default_factory=dict)
    marking_guidance: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_references(self) -> "RawHomeworkArtifact":
        seen: set[str] = set()

        def check(node: QuestionNode) -> None:
            # A repeated label such as 'a' is valid under different parents;
            # question_id must identify exactly one node across the whole tree.
            if node.question_id in seen:
                raise ValueError(f"Duplicate question_id: {node.question_id}")
            seen.add(node.question_id)

            # A syntactically valid model response may still invent a reference.
            # Reject dangling IDs before another task tries to use the artifact.
            for image_id in [*node.question_image_ids, *node.marking_image_ids]:
                if image_id not in self.images:
                    raise ValueError(f"Unknown image ID: {image_id}")
            for guidance_id in node.marking_guidance_ids:
                if guidance_id not in self.marking_guidance:
                    raise ValueError(f"Unknown marking guidance ID: {guidance_id}")
            for child in node.children:
                check(child)

        for question in self.questions:
            check(question)
        return self


class RawHomeworkExtraction(Contract):
    """Model output before issues are placed into the task's severity lists."""

    artifact: RawHomeworkArtifact
    issues: list[TaskIssue] = Field(default_factory=list)
