from typing import Annotated

from fastapi import APIRouter, Body

from app.services.chatbot import answer_question

router = APIRouter()


@router.post("/chat")
def chat(message: Annotated[str, Body(embed=True)]) -> dict[str, str]:
    return {"answer": answer_question(message)}
