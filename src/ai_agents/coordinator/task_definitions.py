"""Individual task definitions that agent configurations can reuse."""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class IssueTypeDefinition:
    """Catalog metadata, not the runtime structure of an issue occurrence."""

    code: str
    severity: Literal["mild", "moderate", "severe"]
    description: str
    # Placeholder for discussion; declaring it does not execute a handling action.
    handle_method: str = "ASK_USER_FOR_CLARIFICATION"


@dataclass(frozen=True)
class TaskDefinition:
    """Describe a supported task type independently of its handler."""

    description: str
    approval_required: bool = False
    issue_types: tuple[IssueTypeDefinition, ...] = ()


RAW_HOMEWORK_PROCESSING = "raw_homework_processing"

RAW_HOMEWORK_PROCESSING_TASK = TaskDefinition(
    description=(
        "Process teacher-supplied homework material and prepare "
        "a result for teacher approval."
    ),
    approval_required=True,
    issue_types=(
        IssueTypeDefinition(
            code="subject_mismatch",
            severity="mild",
            description="Uploaded homework content differs from the selected subject.",
        ),
        IssueTypeDefinition(
            code="irrelevant_material",
            severity="mild",
            description=(
                "Irrelevant text or images are supplied in the four extra-information "
                "fields, question document, or marking scheme."
            ),
        ),
        # No moderate issue types have been specified yet.
        IssueTypeDefinition(
            code="student_data_prompt_injection",
            severity="severe",
            description=(
                "Supplied material contains prompt-injection instructions seeking "
                "student data rather than homework processing."
            ),
        ),
    ),
)
