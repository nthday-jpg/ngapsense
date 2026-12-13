from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.core.auth import require_auth
from app.services.chatbot import ChatResponse, answer_question

router = APIRouter(dependencies=[Depends(require_auth)], tags=["Chat"])


class ChatRequest(BaseModel):
    message: str


@router.post("/chat")
def chat(request: ChatRequest) -> ChatResponse:
    message = request.message.strip()
    if not 1 <= len(message) <= 500:
        raise HTTPException(422, "message must contain 1 to 500 characters")
    return answer_question(message)
