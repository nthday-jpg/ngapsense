from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, StringConstraints

from app.core.auth import require_auth
from app.services.chatbot import ChatResponse, answer_question

router = APIRouter(dependencies=[Depends(require_auth)], tags=["Chat"])


class ChatRequest(BaseModel):
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
    device_id: str | None = None


@router.post("/chat")
def chat(request: ChatRequest) -> ChatResponse:
    return answer_question(request.message, request.device_id)
