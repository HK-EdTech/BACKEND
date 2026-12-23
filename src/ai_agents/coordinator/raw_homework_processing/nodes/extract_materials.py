"""Prepare a question-tree artifact through the existing tiered LLM factory."""

import json
import logging
from collections.abc import Callable
from dataclasses import asdict

import httpx
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig, RunnableLambda

from ....llm import LLMCaller, Tier
from ...agent_configuration import TaskStatus
from ...state import Task
from ...task_definitions import RAW_HOMEWORK_PROCESSING, RAW_HOMEWORK_PROCESSING_TASK
from ..artifact import RawHomeworkExtraction
from ..materials import load_materials
from ..prompts import RAW_HOMEWORK_INPUT_TEMPLATE, RAW_HOMEWORK_SYSTEM_PROMPT


logger = logging.getLogger(__name__)


def build_extract_materials(
    llm_factory: Callable[[Tier], LLMCaller], *, tier: Tier = "thinking",
):
    catalog = {issue.code: issue for issue in RAW_HOMEWORK_PROCESSING_TASK.issue_types}

    async def extract_materials(state: dict, config: RunnableConfig) -> dict:
        task = Task.model_validate(state["task"])
        if task.task_type != RAW_HOMEWORK_PROCESSING or task.status != TaskStatus.RUNNING:
            raise ValueError("Raw homework extraction requires a running raw_homework_processing task")

        async def prepare(value: dict, config: RunnableConfig) -> dict:
            # Work on a separate task copy; intermediate images never enter state.
            current = Task.model_validate(value["task"])
            information = current.inputs.get("extra_information", {})
            if not isinstance(information, dict):
                raise ValueError("extra_information must be an object")
            text_fields = {}
            for name in ("question_text", "marking_guidance", "marking_answers", "question_filter"):
                text_fields[name] = information.get(name, "")
                if not isinstance(text_fields[name], str):
                    raise ValueError(f"{name} must be text")

            async with httpx.AsyncClient() as client:
                prepared = await load_materials(current.inputs, client=client)

            homework_information = {
                name: current.inputs.get(name)
                for name in ("homework_id", "title", "subject", "level", "homework_type", "classes")
            }
            prompt = RAW_HOMEWORK_INPUT_TEMPLATE.format(
                homework_information=json.dumps(homework_information, ensure_ascii=False),
                **text_fields,
                teacher_guidance=json.dumps(current.guidance, ensure_ascii=False),
                image_manifest=json.dumps(prepared.manifest, ensure_ascii=False),
                issue_catalog=json.dumps([asdict(issue) for issue in catalog.values()], ensure_ascii=False),
                output_schema=json.dumps(RawHomeworkExtraction.model_json_schema(), ensure_ascii=False),
            )
            content = [{"type": "text", "text": prompt}]
            if current.result is not None or current.has_issues:
                # Revisions need the previous artifact/IDs and outstanding issues,
                # not just the latest guidance in isolation.
                previous = {
                    "previous_artifact": current.result,
                    "previous_issues": [
                        issue.model_dump(mode="json")
                        for issues in (current.mild_issues, current.moderate_issues, current.severe_issues)
                        for issue in issues
                    ],
                }
                content.append({"type": "text", "text": "Previous task data (JSON):\n" + json.dumps(previous, ensure_ascii=False)})
            for image in prepared.images:
                # Label each attachment immediately before its image so the model
                # can reliably connect the image content to the manifest entry.
                content.append({"type": "text", "text": f"Image ID: {image.image_id}; role: {image.role}"})
                content.append({"type": "image_url", "image_url": {"url": image.data_url}})

            value, call = await llm_factory(tier)(
                [SystemMessage(content=RAW_HOMEWORK_SYSTEM_PROMPT), HumanMessage(content=content)],
                "extract_raw_homework_materials",
                response_format="json",
                config=config,
            )
            if not call["ok"]:
                raise RuntimeError("The raw homework extraction model call failed")

            result = RawHomeworkExtraction.model_validate(value)
            # The model cannot establish provenance by inventing its own catalog.
            # Require the returned image metadata to match the actual attachments.
            if result.artifact.images != prepared.manifest:
                raise ValueError("Returned image manifest differs from the supplied materials")
            if not result.artifact.questions and not result.issues:
                raise ValueError("Extraction returned neither questions nor registered issues")
            seen = set()
            for issue in result.issues:
                if issue.code not in catalog:
                    raise ValueError(f"Unknown raw homework issue code: {issue.code}")
                if issue.issue_id in seen:
                    raise ValueError(f"Duplicate issue_id: {issue.issue_id}")
                seen.add(issue.issue_id)
            return result.model_dump(mode="json")

        try:
            # Keep a failed child trace even though this node returns a task error
            # so the parent coordinator can explain the failed processing attempt.
            value = await RunnableLambda(prepare, name="prepare_raw_homework_artifact").ainvoke(
                {"task": task.model_dump(mode="json")}, config=config,
            )
            extraction = RawHomeworkExtraction.model_validate(value)
        except Exception:
            logger.exception("Raw homework extraction failed for task %s", task.task_id)
            task.status = TaskStatus.RESULT_READY
            task.error = "raw_homework_processing_failed"
            # Preserve a previous artifact and issues if a revision attempt fails.
            return {"task": task.model_dump(mode="json")}

        task.result = extraction.artifact.model_dump(mode="json")
        task.mild_issues = []
        task.moderate_issues = []
        task.severe_issues = []
        for issue in extraction.issues:
            getattr(task, f"{catalog[issue.code].severity}_issues").append(issue)
        task.error = None
        task.status = TaskStatus.RESULT_READY
        return {"task": task.model_dump(mode="json")}

    return extract_materials
