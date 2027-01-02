"""Reusable LangGraph tool loop for project assistant workflows."""

from collections.abc import Callable

from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import StructuredTool
from langgraph.errors import GraphRecursionError
from langgraph.graph import END, START, MessagesState, StateGraph

from app.ai.contracts import WorkflowContext
from app.ai.checkpointing import compile_graph
from app.ai_operations import check_cancelled


def run_tool_agent(
    message: str,
    history: list,
    tools: list[StructuredTool],
    invoke_model: Callable,
    system_prompt: str,
    recursion_limit: int = 14,
    rethrow_errors: tuple[type[Exception], ...] = (),
    workflow_context: WorkflowContext | None = None,
) -> str:
    """Run the model/tool loop; tool implementations remain owned by domain services."""
    by_name = {tool.name: tool for tool in tools}

    def model_node(state):
        return {"messages": [invoke_model(state["messages"])]}

    def tools_node(state):
        results = []
        for call in state["messages"][-1].tool_calls:
            check_cancelled()
            tool = by_name.get(call["name"])
            try:
                content = tool.invoke(call["args"]) if tool else "Unknown tool."
            except ValueError as error:
                if isinstance(error, rethrow_errors):
                    raise
                content = f"Invalid tool input: {str(error)[:300]}"
            results.append(ToolMessage(content=content, tool_call_id=call["id"], name=call["name"]))
        return {"messages": results}

    graph = StateGraph(MessagesState)
    graph.add_node("model", model_node)
    graph.add_node("tools", tools_node)
    graph.add_edge(START, "model")
    graph.add_conditional_edges(
        "model", lambda state: "tools" if state["messages"][-1].tool_calls else END, ["tools", END]
    )
    graph.add_edge("tools", "model")
    messages = [SystemMessage(system_prompt), *history, HumanMessage(message)]
    try:
        context = workflow_context or WorkflowContext(name="project_agent", prompt_keys=("project_agent",))
        result = compile_graph(graph).invoke(
            {"messages": messages}, context.runnable_config(recursion_limit=recursion_limit),
        )
    except GraphRecursionError:
        return "I could not finish within the step limit. Try a more specific request."
    return result["messages"][-1].text.strip() or "The model returned an empty answer."
