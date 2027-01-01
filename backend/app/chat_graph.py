"""LangGraph flow for document questions: rewrite, retrieve, answer."""

from typing import Any, Callable, TypedDict

from langgraph.graph import END, START, StateGraph


class ChatState(TypedDict, total=False):
    question: str
    history: list[dict]
    search_question: str
    passages: list[Any]
    answer: str
    sources: list[Any]
    citation_status: str


def answer_with_graph(
    question: str, history: list[dict], rewrite: Callable, retrieve: Callable, generate: Callable
) -> tuple[str, list[Any], str]:
    def rewrite_node(state):
        return {"search_question": rewrite(state["question"], state["history"])}

    def retrieve_node(state):
        return {"passages": retrieve(state["search_question"])}

    def generate_node(state):
        answer, sources, status = generate(state["search_question"], state["passages"])
        return {"answer": answer, "sources": sources, "citation_status": status}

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
    result = graph.compile().invoke({"question": question, "history": history})
    return result["answer"], result["sources"], result["citation_status"]
