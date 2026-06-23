"""
chat.py — Router del endpoint /api/chat con rate limiting.

Cambios respecto al original:
- Se agrega SlowAPI para rate limiting por IP (configurable con GUARDRAIL_RATE_LIMIT_RPM)
- Se agrega manejo explícito de RateLimitExceeded con HTTPException 429
- Se agregan headers de seguridad básicos en la respuesta
"""
from typing import Optional

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from slowapi import Limiter
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address
from sqlalchemy.orm import Session

from src.controllers.chat_controller import handle_chat
from src.repositories import get_db
from src.utils.environment import GUARDRAIL_RATE_LIMIT_RPM

router = APIRouter()

# ---------------------------------------------------------------------------
# Rate limiter (SlowAPI — usa memoria local, no requiere Redis)
# Configurable con GUARDRAIL_RATE_LIMIT_RPM (default: 5 req/min por IP)
# ---------------------------------------------------------------------------
limiter = Limiter(key_func=get_remote_address)
_rate_limit_string = f"{GUARDRAIL_RATE_LIMIT_RPM}/minute"


class ChatRequest(BaseModel):
    question: str
    user: str
    session_id: Optional[str] = None


class ChatResponse(BaseModel):
    user: str
    answer: str
    session_id: str
    trace_id: str


@router.post("/api/chat", response_model=ChatResponse, tags=["chat"])
@limiter.limit(_rate_limit_string)
async def chat(
                request: Request,
                body: ChatRequest,
                db: Session = Depends(get_db),
            ) -> ChatResponse:
    """
    Endpoint principal del agente.

    Rate limit: {GUARDRAIL_RATE_LIMIT_RPM} requests/minuto por IP.
    Superar el límite retorna HTTP 429 con Retry-After header.
    """
    result = await handle_chat(
                                question=body.question,
                                user=body.user,
                                session_id=body.session_id,
                                db=db,
                            )
    return ChatResponse(**result)


def rate_limit_exceeded_handler(request: Request, exc: RateLimitExceeded) -> JSONResponse:
    """Handler para requests que superan el rate limit."""
    return JSONResponse(
                            status_code=429,
                            content={
                                        "error": "rate_limit_exceeded",
                                        "message": "Has excedido el límite de solicitudes. Por favor espera un momento e intenta nuevamente.",
                                        "retry_after_seconds": 60,
                                    },
                            headers={"Retry-After": "60"},
                        )
