"""LangGraph project agent: reads project data and proposes changes for the user to approve."""

import anthropic
import httpx
import ollama
import openai

from app.ai.graphs.project_agent import run_tool_agent
from app.ai.contracts import WorkflowContext
from app.ai.models import tool_chat_model
from app.ai.tools.project import project_tools
from app.ai_operations import check_cancelled, run_cancellable
from app.ai.prompts import prompt_text
from app.online_ai_service import PROVIDERS, OnlineAIError

MAX_OUTPUT_TOKENS = 1500
SYSTEM_PROMPT = prompt_text("project_agent")


chat_model = tool_chat_model


def call_model(model: str, tools: list, messages: list):
    check_cancelled()
    try:
        bound = chat_model(model).bind_tools(tools)
        return run_cancellable(lambda: bound.ainvoke(messages))
    except (openai.APIError, anthropic.APIError) as error:
        label = PROVIDERS[model.split("/")[1]][0]
        status = getattr(error, "status_code", None)
        reason = {401: " Check the API key and model access.", 403: " Check the API key and model access.",
                  429: " Check the provider's rate limits and billing."}.get(status, "")
        problem = f"rejected the request (HTTP {status})." if status else "could not be reached."
        raise OnlineAIError(f"{label} {problem}{reason}") from error
    except ollama.ResponseError as error:
        if "does not support tools" in str(error):
            raise ValueError("This local model cannot use tools. Choose a qwen or mistral model.") from error
        raise httpx.HTTPError(str(error)) from error
    except ConnectionError as error:
        raise httpx.HTTPError(str(error)) from error


def run_agent(
    message: str, history: list, model: str, tools: list,
    workflow_context: WorkflowContext | None = None,
) -> str:
    def invoke_model(messages):
        return call_model(model, tools, messages)

    return run_tool_agent(
        message, history, tools, invoke_model, SYSTEM_PROMPT, rethrow_errors=(OnlineAIError,),
        workflow_context=workflow_context,
    )
