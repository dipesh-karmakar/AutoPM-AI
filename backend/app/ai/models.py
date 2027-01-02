"""Shared LangChain model, embedding and document adapter construction."""

from dataclasses import asdict
from typing import Any, Callable

import httpx
import ollama
from langchain_core.document_loaders import BaseLoader
from langchain_core.documents import Document as LangChainDocument
from langchain_core.embeddings import Embeddings
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.retrievers import BaseRetriever
from langchain_anthropic import ChatAnthropic
from langchain_openai import ChatOpenAI
from langchain_ollama import ChatOllama
from langchain_text_splitters import TextSplitter

from app.ai_operations import run_cancellable
from app.ollama_service import OLLAMA_URL
from app.online_ai_service import PROVIDERS, configs_in_use

PROMPT = ChatPromptTemplate.from_messages([("system", "{system_prompt}"), ("human", "{content}")])


class AutoPMChatModel(BaseChatModel):
    """LangChain adapter for provider calls that need AutoPM error/cancel policy."""

    send: Callable[[str, str], str]

    @property
    def _llm_type(self) -> str:
        return "autopm"

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        system, human = messages
        answer = self.send(system.content, human.content)
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=answer))])


def local_chat_model(model: str, max_tokens: int, response_format: dict | None = None) -> ChatOllama:
    return ChatOllama(
        model=model, base_url=OLLAMA_URL, temperature=0, num_ctx=8192, num_predict=max_tokens,
        reasoning=False, format=response_format,
        client_kwargs={"timeout": httpx.Timeout(600, connect=10), "trust_env": False},
    )


def tool_chat_model(model: str, max_tokens: int) -> BaseChatModel:
    """Build the shared model adapter used by graph nodes with tool calling."""
    if not model.startswith("online/"):
        return local_chat_model(model, max_tokens)
    _, provider, model_id = model.split("/", 2)
    url = PROVIDERS[provider][1]
    key = configs_in_use()[provider]["key"]
    if provider == "anthropic":
        return ChatAnthropic(
            model=model_id, api_key=key, base_url=url.removesuffix("/v1/messages"),
            max_tokens=max_tokens, max_retries=0, timeout=600,
        )
    options = {}
    if provider != "openai":
        options["extra_body"] = {"max_tokens": max_tokens}
    else:
        options["max_completion_tokens"] = max_tokens
    if provider == "openai" and model_id == "gpt-6-luna":
        options["reasoning_effort"] = "none"
    elif provider == "gemini" and model_id == "gemini-helium":
        options["reasoning_effort"] = "minimal"
    return ChatOpenAI(
        model=model_id, api_key=key, base_url=url.removesuffix("/chat/completions"),
        max_retries=0, timeout=600, use_responses_api=False,
        http_async_client=httpx.AsyncClient(
            trust_env=False, timeout=httpx.Timeout(600, connect=10),
        ), **options,
    )


def run_local_chat(model: ChatOllama, system_prompt: str, content: str) -> str:
    chain = PROMPT | model
    try:
        result = run_cancellable(lambda: chain.ainvoke({"system_prompt": system_prompt, "content": content}))
    except (ollama.ResponseError, ConnectionError) as error:
        raise httpx.HTTPError(str(error)) from error
    if not isinstance(result.content, str):
        raise ValueError("Ollama returned a non-text answer")
    return result.content.strip()


def run_chat(send: Callable[[str, str], str], system_prompt: str, content: str) -> str:
    """Compatibility helper for a provider-specific two-argument send function."""
    chain = PROMPT | AutoPMChatModel(send=send)
    result = chain.invoke({"system_prompt": system_prompt, "content": content})
    return result.content.strip()


class ProjectEmbeddings(Embeddings):
    def __init__(self, embed: Callable[[list[str], str], list[list[float]]]):
        self.embed = embed

    def embed_documents(self, texts):
        return self.embed(texts, "document")

    def embed_query(self, text):
        return self.embed([text], "query")[0]

    def embed_queries(self, texts):
        return self.embed(texts, "query")


class ProjectDocumentLoader(BaseLoader):
    def __init__(self, load_pages: Callable[[], list[tuple[int | None, str]]]):
        self.load_pages = load_pages

    def lazy_load(self):
        for page_number, text in self.load_pages():
            yield LangChainDocument(page_content=text, metadata={"page_number": page_number})


class ProjectTextSplitter(TextSplitter):
    """Heading-aware chunks; stored WBS source references depend on these boundaries."""

    def __init__(self, split: Callable[[str], list[str]]):
        super().__init__(chunk_overlap=0)
        self.split = split

    def split_text(self, text):
        return self.split(text)


class PassageRetriever(BaseRetriever):
    search: Callable[[str], list[Any]]

    def _get_relevant_documents(self, query, *, run_manager) -> list[LangChainDocument]:
        return [
            LangChainDocument(page_content=passage.text, metadata=asdict(passage))
            for passage in self.search(query)
        ]
