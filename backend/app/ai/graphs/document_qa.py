"""LangGraph flow for document questions: rewrite, retrieve, answer."""

from dataclasses import asdict
from typing import Any, Callable, TypedDict

from langgraph.graph import END, START, StateGraph

from app.ai.contracts import WorkflowContext
from app.ai.checkpointing import compile_graph
from app.knowledge_service import Passage


class ChatState(TypedDict, total=False):
    question: str
    history: list[dict]
    search_question: str
    passages: list[dict]
    answer: str
    sources: list[dict]
    citation_status: str


def answer_with_graph(
    question: str, history: list[dict], rewrite: Callable, retrieve: Callable, generate: Callable,
    workflow_context: WorkflowContext | None = None,
) -> tuple[str, list[Any], str]:
    def rewrite_node(state):
        return {"search_question": rewrite(state["question"], state["history"])}

    def retrieve_node(state):
        return {"passages": [asdict(passage) for passage in retrieve(state["search_question"])]}

    def generate_node(state):
        passages = [Passage(**passage) for passage in state["passages"]]
        answer, sources, status = generate(state["search_question"], passages)
        return {"answer": answer, "sources": [asdict(source) for source in sources], "citation_status": status}

    def no_matches_node(state):
        return {
            "answer": "No relevant document passages were found. Try different terms or check the uploaded documents.",
            "sources": [], "citation_status": "no_matches",
        }

    graph = StateGraph(ChatState)
    graph.add_node("rewrite", rewrite_node)
    graph.add_node("retrieve", retrieve_node)
    graph.add_node("generate", generate_node)
    graph.add_node("no_matches", no_matches_node)
    graph.add_edge(START, "rewrite")
    graph.add_edge("rewrite", "retrieve")
    graph.add_conditional_edges(
        "retrieve", lambda state: "generate" if state["passages"] else "no_matches", ["generate", "no_matches"]
    )
    graph.add_edge("generate", END)
    graph.add_edge("no_matches", END)
    context = workflow_context or WorkflowContext(
        name="document_qa", prompt_keys=("document_question_rewrite", "document_question_answer"),
    )
    result = compile_graph(graph).invoke(
        {"question": question, "history": history}, context.runnable_config(),
    )
    return (
        result["answer"], [Passage(**source) for source in result["sources"]], result["citation_status"],
    )
