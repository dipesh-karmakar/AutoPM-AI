"""LangGraph workflow for WBS extraction, assembly and dependency linking."""

from typing import Callable, TypedDict

from langgraph.graph import END, START, StateGraph

from app.ai.contracts import WorkflowContext
from app.ai.checkpointing import compile_graph


class WBSState(TypedDict, total=False):
    start: int
    items: list[dict]
    packages: list[dict]
    dependency_start: int


def run_wbs_graph(
    extract_scope: Callable, assemble: Callable, link_dependencies: Callable, batch_count: int, embed_batch_size: int,
    workflow_context: WorkflowContext | None = None,
) -> list[dict]:
    graph = StateGraph(WBSState)
    graph.add_node("extract_scope", extract_scope)
    graph.add_node("assemble", assemble)
    graph.add_node("link_dependencies", link_dependencies)
    graph.add_conditional_edges(
        START, lambda state: "extract_scope" if batch_count else "assemble", ["extract_scope", "assemble"]
    )
    graph.add_conditional_edges(
        "extract_scope", lambda state: "extract_scope" if state["start"] < batch_count else "assemble",
        ["extract_scope", "assemble"],
    )

    def more_dependencies(state):
        return "link_dependencies" if state["dependency_start"] < len(state["packages"]) else END

    graph.add_conditional_edges("assemble", more_dependencies, ["link_dependencies", END])
    graph.add_conditional_edges("link_dependencies", more_dependencies, ["link_dependencies", END])
    context = workflow_context or WorkflowContext(
        name="wbs_generation", prompt_keys=("wbs_scope_items", "wbs_dependencies"),
    )
    result = compile_graph(graph).invoke(
        {"start": 0},
        context.runnable_config(recursion_limit=batch_count // embed_batch_size + 10000),
    )
    return result["items"]
