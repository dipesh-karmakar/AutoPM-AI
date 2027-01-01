"""Saved chat memory, kept per user and project, as a LangChain message history."""

from langchain_core.chat_history import BaseChatMessageHistory
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from sqlalchemy.orm import Session

from app.models import ChatTurn

KEPT_TURNS = 50


class ProjectChatHistory(BaseChatMessageHistory):
    def __init__(self, db: Session, user_id: str, project_id: str, kind: str):
        self.db = db
        self.owner = {"user_id": user_id, "project_id": project_id, "kind": kind}

    def turns(self, limit: int = KEPT_TURNS) -> list[ChatTurn]:
        rows = self.db.query(ChatTurn).filter_by(**self.owner).order_by(ChatTurn.created_at.desc()).limit(limit)
        return list(reversed(rows.all()))

    @property
    def messages(self) -> list[BaseMessage]:
        return [message for turn in self.turns(6) for message in (
            HumanMessage(turn.question), AIMessage(turn.answer[:1500])
        )]

    def add_turn(self, question: str, answer: str, sources: list[dict], citation_status: str) -> None:
        """Adds without committing, so the caller decides whether the request succeeded."""
        self.db.add(ChatTurn(**self.owner, question=question, answer=answer,
                             sources=sources, citation_status=citation_status))

    def add_messages(self, messages: list[BaseMessage]) -> None:
        for question, answer in zip(messages[::2], messages[1::2], strict=True):
            self.add_turn(str(question.content), str(answer.content), [], "uncited")

    def clear(self) -> None:
        self.db.query(ChatTurn).filter_by(**self.owner).delete()


def forget_document(db: Session, project_id: str, document_id: str) -> None:
    """Removes saved answers that may repeat text from a deleted document."""
    for turn in db.query(ChatTurn).filter_by(project_id=project_id).all():
        cited = {source["document_id"] for source in turn.sources}
        if turn.kind == "agent" or document_id in cited or turn.citation_status in {"uncited", "invalid"}:
            db.delete(turn)
