"""Common text-completion entry point for AI workflow nodes."""

import httpx
import ollama
from langchain_core.output_parsers import StrOutputParser

from app.ai.models import AutoPMChatModel, PROMPT, local_chat_model
from app.ai_operations import run_cancellable
from app.config import settings
from app.online_ai_service import online_completion


def complete_text(
    system_prompt: str,
    content: str,
    model: str | None,
    max_tokens: int,
    response_format: dict | None = None,
) -> str:
    """Run a text task through the shared provider-aware LangChain chain."""
    if model and model.startswith("online/"):
        send = lambda system, user: online_completion(system, user, model, max_tokens, response_format)
        chain = PROMPT | AutoPMChatModel(send=send) | StrOutputParser()
        answer = chain.invoke({"system_prompt": system_prompt, "content": content})
    else:
        chat_model = local_chat_model(model or settings.ollama_model, max_tokens, response_format)
        chain = PROMPT | chat_model | StrOutputParser()
        try:
            answer = run_cancellable(
                lambda: chain.ainvoke({"system_prompt": system_prompt, "content": content})
            )
        except (ollama.ResponseError, ConnectionError) as error:
            raise httpx.HTTPError(str(error)) from error
    if not answer.strip():
        raise ValueError("The selected model returned an empty answer")
    return answer.strip()
