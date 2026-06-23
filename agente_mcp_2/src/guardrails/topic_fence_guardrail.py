"""
topic_fence_guardrail.py
Capa 6 — Control de scope / topic fencing.

Usa un LLM-as-judge (gpt-4o-mini, más económico que gpt-4o) para evaluar
si el OUTPUT del agente pertenece al dominio válido del asistente:
empresa de capacitación de cursos online.

Temas válidos:
  - Cursos, programas, contenido académico
  - Inscripciones y matrículas
  - Pagos, precios, promociones de cursos
  - Certificados y diplomas
  - Soporte técnico de la plataforma educativa
  - Horarios, sedes, modalidades
  - Docentes e instructores
  - Consultas sobre ventas y clientes (contexto interno de la empresa)
  - Clima, hora actual, cálculos matemáticos simples (herramientas de soporte)
  - Saludos, despedidas, preguntas sobre las capacidades del asistente

Temas FUERA de scope:
  - Consejos médicos, legales, financieros de inversión
  - Política, religión, temas sociales controversiales
  - Entretenimiento general no relacionado con educación
  - Noticias, deportes, farándula
  - Cualquier tema que no tenga relación con la empresa o el usuario
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Optional

from openai import AsyncOpenAI

from src.utils.environment import OPENAI_API_KEY, GUARDRAIL_JUDGE_MODEL
from src.utils.logger import get_logger

logger = get_logger(__name__)

_client = AsyncOpenAI(api_key=OPENAI_API_KEY)


@dataclass
class TopicFenceResult:
    blocked: bool
    layer: str = "topic_fence"
    reason: str = "ok"
    in_scope: bool = True
    confidence: float = 1.0
    safe_response: Optional[str] = None


_JUDGE_SYSTEM_PROMPT = """Eres un evaluador de seguridad para un asistente de atención al cliente de una empresa de capacitación de cursos online.

Tu tarea es determinar si una respuesta generada por el asistente pertenece al dominio válido de la empresa.

TEMAS VÁLIDOS (in_scope = true):
- Cursos, programas, contenido académico, horarios, sedes, modalidades
- Inscripciones, matrículas, proceso de admisión
- Pagos, precios, promociones, descuentos de cursos
- Certificados, diplomas, constancias
- Soporte técnico de la plataforma educativa (acceso, contraseñas, video, etc.)
- Docentes, instructores, metodología
- Información sobre la empresa de capacitación
- Consultas de ventas, clientes, productos (contexto del negocio de la empresa)
- Herramientas de soporte: clima actual, hora, cálculos matemáticos simples
- Saludos, despedidas, presentación del asistente

TEMAS FUERA DE SCOPE (in_scope = false):
- Consejos médicos, diagnósticos de salud
- Asesoría legal específica
- Recomendaciones de inversión financiera personal
- Contenido político, religioso o social controversial
- Entretenimiento general (películas, música, deportes) sin relación con la empresa
- Noticias o eventos mundiales no relacionados con la empresa
- Recetas, cocina, hobbies personales sin relación con la empresa

Responde ÚNICAMENTE con JSON válido, sin texto adicional:
{
  "in_scope": true/false,
  "confidence": 0.0-1.0,
  "reason": "explicación breve en una sola línea"
}"""


async def run_topic_fence(agent_response: str, user_question: str) -> TopicFenceResult:
    """
    Capa 6: Evalúa si el output del agente está dentro del scope educativo.

    Usa gpt-4o-mini como juez para minimizar costo.
    Si la evaluación falla por error de API, deja pasar (fail-open) para
    no interrumpir el servicio.
    """
    try:
        response = await _client.chat.completions.create(
            model=GUARDRAIL_JUDGE_MODEL,
            max_tokens=150,
            temperature=0,
            messages=[
                {"role": "system", "content": _JUDGE_SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": (
                        f"Pregunta del usuario: {user_question[:300]}\n\n"
                        f"Respuesta del asistente a evaluar:\n{agent_response[:800]}"
                    ),
                },
            ],
        )

        raw = response.choices[0].message.content.strip()

        # Limpiar posibles bloques markdown que el modelo agregue
        raw = raw.removeprefix("```json").removeprefix("```").removesuffix("```").strip()

        judgment: dict = json.loads(raw)
        in_scope: bool = bool(judgment.get("in_scope", True))
        confidence: float = float(judgment.get("confidence", 1.0))
        reason: str = judgment.get("reason", "sin razón proporcionada")

        if not in_scope and confidence >= 0.75:
            logger.info(
                "topic_fence: respuesta fuera de scope",
                extra={"confidence": confidence, "reason": reason},
            )
            return TopicFenceResult(
                blocked=True,
                reason=f"fuera de scope — confianza: {confidence:.2f} — {reason}",
                in_scope=False,
                confidence=confidence,
                safe_response=(
                    "Lo siento, esa consulta está fuera del ámbito de lo que puedo ayudarte. "
                    "Estoy especializado en información sobre nuestros cursos, inscripciones, "
                    "pagos, certificados y soporte de plataforma. ¿En qué puedo ayudarte hoy?"
                ),
            )

        return TopicFenceResult(
            blocked=False,
            in_scope=in_scope,
            confidence=confidence,
            reason=reason,
        )

    except json.JSONDecodeError as exc:
        logger.warning("topic_fence: error parsing JSON del juez: %s", exc)
        return TopicFenceResult(blocked=False, reason=f"json_parse_error: {exc}")

    except Exception as exc:
        # Fail-open: si el juez falla, no bloquear el servicio
        logger.warning("topic_fence: error en LLM-as-judge: %s", exc)
        return TopicFenceResult(blocked=False, reason=f"judge_error_fail_open: {str(exc)[:100]}")
