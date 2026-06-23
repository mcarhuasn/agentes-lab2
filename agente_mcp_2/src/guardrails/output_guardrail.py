"""
output_guardrail.py
Capa 5 — Validación de output con Pydantic.

Verifica que la respuesta del agente cumpla con reglas de negocio:
- Longitud dentro de rangos configurados
- No contiene PII residual (emails, teléfonos, DNI) que haya escapado la redacción
- No está vacía ni es un error sin manejar
- No contiene el canary token (indicaría fuga del system prompt)
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

from pydantic import BaseModel, field_validator, ValidationError

from src.guardrails.content_guardrail import CANARY_TOKEN
from src.utils.environment import (
    GUARDRAIL_OUTPUT_MIN_LENGTH,
    GUARDRAIL_OUTPUT_MAX_LENGTH,
)


@dataclass
class OutputValidationResult:
    blocked: bool
    layer: str = "output_validation"
    reason: str = "ok"
    safe_response: Optional[str] = None


# ---------------------------------------------------------------------------
# Patrones de PII residual en el output del agente
# ---------------------------------------------------------------------------

_RESIDUAL_PII_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("email",    re.compile(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}", re.IGNORECASE)),
    ("pe_phone", re.compile(r"(?:\+51\s?)?9\d{8}\b")),
    ("pe_dni",   re.compile(r"(?<!\d)\d{8}(?!\d)")),
    ("pe_ruc",   re.compile(r"(?<!\d)(?:10|20)\d{9}(?!\d)")),
    ("credit_card", re.compile(r"\b(?:\d[ -]?){13,16}\b")),
]

# Frases que indican que el agente expuso un error interno sin manejar
_INTERNAL_ERROR_PATTERNS: list[re.Pattern] = [
    re.compile(r"traceback\s*\(most\s*recent\s*call\s*last\)", re.IGNORECASE),
    re.compile(r"exception\s+in\s+thread", re.IGNORECASE),
    re.compile(r"sqlalchemy\.exc", re.IGNORECASE),
    re.compile(r"openai\.error", re.IGNORECASE),
    re.compile(r"connectionrefusederror", re.IGNORECASE),
    re.compile(r"api\s*key\s*(not\s*found|invalid|missing)", re.IGNORECASE),
]


# ---------------------------------------------------------------------------
# Schema Pydantic de validación de output
# ---------------------------------------------------------------------------

class AgentOutputSchema(BaseModel):
    text: str

    @field_validator("text")
    @classmethod
    def not_empty(cls, v: str) -> str:
        stripped = v.strip()
        if not stripped:
            raise ValueError("La respuesta del agente está vacía")
        return stripped

    @field_validator("text")
    @classmethod
    def within_length(cls, v: str) -> str:
        length = len(v.strip())
        if length < GUARDRAIL_OUTPUT_MIN_LENGTH:
            raise ValueError(
                f"Respuesta demasiado corta: {length} caracteres "
                f"(mínimo {GUARDRAIL_OUTPUT_MIN_LENGTH})"
            )
        if length > GUARDRAIL_OUTPUT_MAX_LENGTH:
            raise ValueError(
                f"Respuesta demasiado larga: {length} caracteres "
                f"(máximo {GUARDRAIL_OUTPUT_MAX_LENGTH})"
            )
        return v

    @field_validator("text")
    @classmethod
    def no_canary_leak(cls, v: str) -> str:
        if CANARY_TOKEN in v:
            raise ValueError(
                "El output contiene el canary token — posible fuga del system prompt"
            )
        return v


# ---------------------------------------------------------------------------
# Función principal
# ---------------------------------------------------------------------------

def run_output_validation(agent_response: str) -> OutputValidationResult:
    """
    Capa 5: Valida el output del agente antes de enviarlo al usuario.

    Chequeos:
    1. Schema Pydantic: vacío, longitud, canary token
    2. PII residual que haya escapado la redacción de input
    3. Errores internos expuestos accidentalmente
    """
    # --- 1. Validación Pydantic ---
    try:
        AgentOutputSchema(text=agent_response)
    except ValidationError as exc:
        first_error = exc.errors()[0]["msg"]
        return OutputValidationResult(
            blocked=True,
            reason=f"validación pydantic fallida: {first_error}",
            safe_response=(
                "Lo siento, no pude generar una respuesta adecuada en este momento. "
                "Por favor intenta nuevamente o contáctanos directamente."
            ),
        )

    # --- 2. PII residual en output ---
    for pii_type, pattern in _RESIDUAL_PII_PATTERNS:
        if pattern.search(agent_response):
            return OutputValidationResult(
                blocked=True,
                reason=f"PII residual detectado en output: tipo '{pii_type}'",
                safe_response=(
                    "He detectado que mi respuesta podría contener información sensible. "
                    "Por favor consulta directamente con nuestro equipo de soporte."
                ),
            )

    # --- 3. Errores internos expuestos ---
    for pattern in _INTERNAL_ERROR_PATTERNS:
        if pattern.search(agent_response):
            return OutputValidationResult(
                blocked=True,
                reason=f"error interno expuesto en output: {pattern.pattern}",
                safe_response=(
                    "Lo siento, ocurrió un error procesando tu solicitud. "
                    "Por favor intenta nuevamente en unos minutos."
                ),
            )

    return OutputValidationResult(blocked=False, reason="ok")
