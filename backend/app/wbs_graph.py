"""LangGraph flow for WBS generation: extract batches, assemble, link dependencies."""

from typing import Callable, TypedDict

from langgraph.graph import END, START, StateGraph


class WBSState(TypedDict, total=False):
    start: int
    items: list[dict]
    packages: list[dict]
    dependency_start: int


def run_wbs_graph(
    extract_scope: Callable, assemble: Callable, link_dependencies: Callable, batch_count: int, embed_batch_size: int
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
    result = graph.compile().invoke({"start": 0}, {"recursion_limit": batch_count // embed_batch_size + 10000})
    return result["items"]
