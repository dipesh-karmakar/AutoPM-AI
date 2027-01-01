"""LangChain models, prompts, document processing, embeddings and retrieval."""

from dataclasses import asdict
from typing import Any, Callable

import httpx
import ollama
from langchain_core.document_loaders import BaseLoader
from langchain_core.documents import Document as LangChainDocument
from langchain_core.embeddings import Embeddings
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.output_parsers import StrOutputParser
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.retrievers import BaseRetriever
from langchain_ollama import ChatOllama
from langchain_text_splitters import TextSplitter

from app.ai_operations import run_cancellable
from app.ollama_service import OLLAMA_URL

PROMPT = ChatPromptTemplate.from_messages([("system", "{system_prompt}"), ("human", "{content}")])


class AutoPMChatModel(BaseChatModel):
    """Keeps provider requests, cancellation and error messages in `send`."""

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


def run_local_chat(model: ChatOllama, system_prompt: str, content: str) -> str:
    chain = PROMPT | model | StrOutputParser()
    try:
        return run_cancellable(lambda: chain.ainvoke({"system_prompt": system_prompt, "content": content}))
    except (ollama.ResponseError, ConnectionError) as error:
        raise httpx.HTTPError(str(error)) from error


def run_chat(send: Callable[[str, str], str], system_prompt: str, content: str) -> str:
    """Chain for online providers, whose requests and error messages stay in `send`."""
    chain = PROMPT | AutoPMChatModel(send=send) | StrOutputParser()
    return chain.invoke({"system_prompt": system_prompt, "content": content})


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
    """Heading-aware chunks; stored WBS sources depend on these exact boundaries."""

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
