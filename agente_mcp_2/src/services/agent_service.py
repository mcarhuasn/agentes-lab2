"""
agent_service.py — Servicio del agente con pipeline de guardrails integrado.

Cambios respecto al original:
- Se instancia GuardrailPipeline una vez por AgentService
- En chat(): run_input_guardrails() antes de invocar el agente
- En _run_agent(): el input que llega al agente es el pii_redacted_input + sandwich defense
- En chat(): run_output_guardrails() sobre la respuesta del agente antes de retornar
- Si cualquier guardrail bloquea, se retorna la safe_response sin llamar al agente
"""
import os
import time
import uuid
from pathlib import Path
from typing import List, Optional

from langchain.agents import create_agent
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from sqlalchemy.orm import Session

from src.services.prompt import INSTRUCTIONS, wrap_user_input
from src.repositories.history_repository import HistoryRepository
from src.repositories.models.history import History
from src.utils.environment import (
                                    HISTORY_LIMIT,
                                    OPENAI_API_KEY,
                                    OPENAI_MODEL,
                                    LANGSMITH_API_KEY,
                                    LANGSMITH_PROJECT,
                                    LANGSMITH_ENDPOINT,
                                )
from src.services.tools import LOCAL_TOOLS, get_all_tools
from src.utils.logger import get_logger
from src.guardrails.guardrail_pipeline import GuardrailPipeline

logger = get_logger(__name__)

os.environ["OPENAI_API_KEY"] = OPENAI_API_KEY

if LANGSMITH_API_KEY:
    os.environ["LANGSMITH_TRACING"] = "true"
    os.environ["LANGSMITH_API_KEY"] = LANGSMITH_API_KEY
    os.environ["LANGSMITH_PROJECT"] = LANGSMITH_PROJECT
    os.environ["LANGSMITH_ENDPOINT"] = LANGSMITH_ENDPOINT
    _langsmith_enabled = True
else:
    os.environ["LANGSMITH_TRACING"] = "false"
    _langsmith_enabled = False


_agent = create_agent(
                        model=f"openai:{OPENAI_MODEL}",
                        tools=LOCAL_TOOLS,
                        system_prompt=INSTRUCTIONS,
                    )

logger.info(
                "LangSmith tracing %s",
                f"ACTIVADO (proyecto: {LANGSMITH_PROJECT})" if _langsmith_enabled else "DESACTIVADO",
            )


def init_agent(tools: list) -> None:
    """Reinicializa el agente global con el conjunto de tools provisto."""
    global _agent
    
    _agent = create_agent(
                            model=f"openai:{OPENAI_MODEL}",
                            tools=tools,
                            system_prompt=INSTRUCTIONS,
                        )
    
    logger.info("Agente reinicializado con %d tool(s): %s", len(tools), [t.name for t in tools])


class AgentService:
    def __init__(self, db: Session) -> None:
        self._repo = HistoryRepository(db)
        self._guardrails = GuardrailPipeline()

    async def chat(self, question: str, user: str, session_id: Optional[str]) -> dict:
        is_new_session = not session_id
        
        if is_new_session:
            logger.info("Creando nueva sesión")
            session_id = str(uuid.uuid4())

        trace_id = str(uuid.uuid4())

        logger.info(
                        "Iniciando chat",
                        extra={"session_id": session_id, "trace_id": trace_id, "user": user},
                    )

        # ----------------------------------------------------------------
        # GUARDRAILS DE INPUT (capas 1-4) (NUEVO)
        # ----------------------------------------------------------------
        input_result = self._guardrails.run_input_guardrails(
                                                                user_input=question,
                                                                session_id=session_id,
                                                                trace_id=trace_id,
                                                            )

        if input_result.blocked:
            logger.info(
                            "Request bloqueada por guardrail de input",
                            extra={
                                        "session_id": session_id,
                                        "trace_id": trace_id,
                                        "guardrail_layer": input_result.layer,
                                    },
                        )
            return {
                        "user": user,
                        "answer": input_result.safe_response,
                        "session_id": session_id,
                        "trace_id": trace_id,
                    }

        # El input que llega al agente: PII redactado + sandwich defense
        safe_question = wrap_user_input(
                                            input_result.pii_redacted_input or question
                                        )

        # ----------------------------------------------------------------
        # Cargar historial
        # ----------------------------------------------------------------
        t0 = time.perf_counter()
        history_records = [] if is_new_session else self._repo.get_by_session_id(session_id, limit=HISTORY_LIMIT)
        t_history = time.perf_counter() - t0

        history_messages: List[BaseMessage] = []
        for record in history_records:
            history_messages.append(HumanMessage(content=record.question))
            history_messages.append(AIMessage(content=record.answer))

        # ----------------------------------------------------------------
        # Invocar agente (con el input seguro)
        # ----------------------------------------------------------------
        t0 = time.perf_counter()
        result = await self._run_agent(
                                            question=safe_question,
                                            session_id=session_id,
                                            trace_id=trace_id,
                                            user=user,
                                            history=history_messages,
                                        )
        t_agent = time.perf_counter() - t0

        # ----------------------------------------------------------------
        # GUARDRAILS DE OUTPUT (capas 5-7) (NUEVO)
        # ----------------------------------------------------------------
        output_result = await self._guardrails.run_output_guardrails(
                                                                        agent_response=result["answer"],
                                                                        user_question=question,          # Pregunta original para contexto del juez
                                                                        session_id=session_id,
                                                                        trace_id=trace_id,
                                                                    )

        final_answer = result["answer"]
        if output_result.blocked:
            logger.info(
                            "Respuesta bloqueada por guardrail de output",
                            extra={
                                        "session_id": session_id,
                                        "trace_id": trace_id,
                                        "guardrail_layer": output_result.layer,
                                    },
                        )
            final_answer = output_result.safe_response

        # ----------------------------------------------------------------
        # Guardar en historial
        # ----------------------------------------------------------------
        t0 = time.perf_counter()
        self._repo.save(
                            History(
                                        trace_id=trace_id,
                                        session_id=session_id,
                                        question=question,          # Guardamos la pregunta original (no redactada)
                                        answer=final_answer,
                                        input_tokens=result["input_tokens"],
                                        output_tokens=result["output_tokens"],
                                    )
                        )
        t_save = time.perf_counter() - t0

        logger.info(
                        "Chat finalizado",
                        extra={
                                "trace_id": trace_id,
                                "session_id": session_id,
                                "t_history_ms": round(t_history * 1000, 2),
                                "t_agent_ms": round(t_agent * 1000, 2),
                                "t_save_ms": round(t_save * 1000, 2),
                                "output_blocked": output_result.blocked,
                            },
                    )

        return {
                    "user": user,
                    "answer": final_answer,
                    "session_id": session_id,
                    "trace_id": trace_id,
                }

    async def _run_agent(
                            self,
                            question: str,
                            session_id: str,
                            trace_id: str,
                            user: str,
                            history: List[BaseMessage],
                        ) -> dict:
        
        messages: List[BaseMessage] = history + [HumanMessage(content=question)]

        run_config = {
                        "callbacks": [],
                        "run_id": uuid.UUID(trace_id),
                        "metadata": {
                                        "session_id": session_id,
                                        "trace_id": trace_id,
                                        "user": user,
                                    },
                        "tags": [user, session_id],
                    }

        logger.info(
                        "Invocando agente",
                        extra={"session_id": session_id, "trace_id": trace_id, "user": user},
                    )

        result = await _agent.ainvoke({"messages": messages}, config=run_config)

        last_message: AIMessage = result["messages"][-1]
        answer: str = last_message.content

        usage = getattr(last_message, "usage_metadata", None) or {}
        input_tokens: int = usage.get("input_tokens", 0)
        output_tokens: int = usage.get("output_tokens", 0)

        logger.info(
                        "Respuesta generada",
                        extra={
                                    "trace_id": trace_id,
                                    "input_tokens": input_tokens,
                                    "output_tokens": output_tokens,
                                },
                    )

        return {
                    "answer": answer,
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                }
