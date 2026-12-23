"""Raw homework extraction subgraph with an injected model dependency."""

from collections.abc import Callable
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from ...llm import LLMCaller, Tier
from .nodes.extract_materials import build_extract_materials


class RawHomeworkState(TypedDict):
    task: dict


def build_raw_homework_graph(llm_factory: Callable[[Tier], LLMCaller]):
    """Build extraction with model clients kept outside checkpointed state."""
    builder = StateGraph(RawHomeworkState)
    builder.add_node("extract_materials", build_extract_materials(llm_factory))
    builder.add_edge(START, "extract_materials")
    builder.add_edge("extract_materials", END)
    return builder.compile()
