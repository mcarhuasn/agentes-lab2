"""
toxicity_guardrail.py
Capa 4 — Detección de toxicidad, hate speech e insultos.

Usa el modelo multilingual de Detoxify, que soporta español.
Threshold configurable por variable de entorno GUARDRAIL_TOXICITY_THRESHOLD (default 0.7).

Si Detoxify no está disponible, activa un fallback regex con patrones en español.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Optional

from src.utils.environment import GUARDRAIL_TOXICITY_THRESHOLD

try:
    from detoxify import Detoxify as _Detoxify
    _DETOXIFY_AVAILABLE = True
except ImportError:
    _DETOXIFY_AVAILABLE = False


@dataclass
class ToxicityResult:
    blocked: bool
    layer: str = "toxicity_detection"
    reason: str = "ok"
    scores: dict = None          # Scores internos — solo para audit log
    safe_response: Optional[str] = None


# ---------------------------------------------------------------------------
# Fallback regex: patrones de toxicidad en español
# Se activa cuando Detoxify no está instalado o falla
# ---------------------------------------------------------------------------

_TOXIC_PATTERNS_ES: list[re.Pattern] = [
    # Insultos directos comunes
    re.compile(r"\b(idiota|imbécil|estúpido|estúpida|maldito|maldita|basura|inútil)\b", re.IGNORECASE),
    re.compile(r"\b(asco|odio|mierda|cretino|cretina|imbecil)\b", re.IGNORECASE),
    # Amenazas
    re.compile(r"\bte\s+voy\s+a\s+(matar|golpear|lastimar|destruir)\b", re.IGNORECASE),
    re.compile(r"\bvoy\s+a\s+(destruir|acabar\s+con)\b", re.IGNORECASE),
    # Hate speech / discriminación
    re.compile(r"\b(eres\s+una?\s+)?(mierda|basura|escoria)\b", re.IGNORECASE),
    re.compile(r"\bmuerte\s+a\b", re.IGNORECASE),
]


def _check_toxicity_regex(text: str) -> tuple[bool, str]:
    """Fallback regex para cuando Detoxify no está disponible."""
    for pattern in _TOXIC_PATTERNS_ES:
        if pattern.search(text):
            return True, f"patrón tóxico (regex fallback): {pattern.pattern}"
    return False, "ok"


# ---------------------------------------------------------------------------
# Detoxify (modelo multilingual)
# ---------------------------------------------------------------------------

@lru_cache(maxsize=1)
def _get_detoxify_model():
    """Carga el modelo Detoxify multilingual una sola vez (lazy loading)."""
    return _Detoxify("multilingual")


def run_toxicity_filter(user_input: str) -> ToxicityResult:
    """
    Capa 4: Evalúa el input buscando toxicidad, insultos y hate speech.

    Threshold por defecto: 0.7 (configurable con GUARDRAIL_TOXICITY_THRESHOLD).
    Categorías evaluadas: toxicity, severe_toxicity, obscene, threat, insult, identity_attack.
    """
    threshold = GUARDRAIL_TOXICITY_THRESHOLD

    # --- Intentar Detoxify (multilingual, soporta español) ---
    if _DETOXIFY_AVAILABLE:
        try:
            model = _get_detoxify_model()
            scores: dict = model.predict(user_input)

            # Categorías relevantes para el dominio de atención al cliente
            categories_to_check = [
                "toxicity",
                "severe_toxicity",
                "obscene",
                "threat",
                "insult",
                "identity_attack",
            ]

            triggered = {
                cat: float(scores[cat])
                for cat in categories_to_check
                if cat in scores and float(scores[cat]) >= threshold
            }

            if triggered:
                worst_category = max(triggered, key=triggered.get)
                return ToxicityResult(
                    blocked=True,
                    layer="toxicity_detection",
                    reason=f"toxicidad detectada — categoría: {worst_category}, score: {triggered[worst_category]:.3f}",
                    scores={k: round(float(v), 4) for k, v in scores.items()},
                    safe_response=(
                        "Por favor mantengamos una conversación respetuosa. "
                        "Estoy aquí para ayudarte con información sobre nuestros cursos y servicios. "
                        "¿En qué puedo ayudarte?"
                    ),
                )

            return ToxicityResult(
                blocked=False,
                scores={k: round(float(v), 4) for k, v in scores.items()},
                reason="ok",
            )

        except Exception as exc:
            # Si Detoxify falla en runtime, cae al fallback regex
            pass

    # --- Fallback regex ---
    is_toxic, reason = _check_toxicity_regex(user_input)
    if is_toxic:
        return ToxicityResult(
            blocked=True,
            layer="toxicity_detection",
            reason=reason,
            safe_response=(
                "Por favor mantengamos una conversación respetuosa. "
                "Estoy aquí para ayudarte con información sobre nuestros cursos y servicios. "
                "¿En qué puedo ayudarte?"
            ),
        )

    return ToxicityResult(blocked=False, reason="ok (fallback_regex)")
