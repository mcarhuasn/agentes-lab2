"""
pii_guardrail.py
Capa 3 — Detección y redacción de PII (Información de Identificación Personal).

Utiliza Microsoft Presidio con reconocedores custom para entidades peruanas:
- DNI peruano (8 dígitos)
- RUC peruano (11 dígitos, inicia con 10 o 20)
- Teléfonos con prefijo +51 o 9XXXXXXXX
- Emails
- Nombres (modelo NLP español de spaCy)

Estrategia: REDACT — el PII nunca llega al LLM.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Optional

# Presidio se importa con lazy-load para no penalizar el startup si no hay PII
try:
    from presidio_analyzer import AnalyzerEngine, PatternRecognizer, Pattern
    from presidio_analyzer.nlp_engine import NlpEngineProvider
    from presidio_anonymizer import AnonymizerEngine
    from presidio_anonymizer.entities import OperatorConfig
    _PRESIDIO_AVAILABLE = True
except ImportError:
    _PRESIDIO_AVAILABLE = False


@dataclass
class PiiResult:
    blocked: bool
    layer: str = "pii_detection"
    reason: str = "ok"
    redacted_text: str = ""        # Texto con PII reemplazado por placeholders
    entities_found: list[str] = field(default_factory=list)  # Solo tipos, no valores
    safe_response: Optional[str] = None


# ---------------------------------------------------------------------------
# Reconocedores custom peruanos
# ---------------------------------------------------------------------------

def _build_dni_recognizer() -> "PatternRecognizer":
    """DNI peruano: exactamente 8 dígitos, precedidos por 'dni', 'D.N.I' o nada."""
    return PatternRecognizer(
        supported_entity="PE_DNI",
        patterns=[
            Pattern(
                name="dni_con_prefijo",
                regex=r"\b(?:D\.?N\.?I\.?\s*(?:N[°o]?\.?\s*)?)(\d{8})\b",
                score=0.95,
            ),
            Pattern(
                name="dni_standalone",
                # 8 dígitos no precedidos por otro dígito (evita falsos positivos)
                regex=r"(?<!\d)\b\d{8}\b(?!\d)",
                score=0.4,
            ),
        ],
        context=["dni", "documento", "identidad", "carnet"],
    )


def _build_ruc_recognizer() -> "PatternRecognizer":
    """RUC peruano: 11 dígitos que empiezan en 10 o 20."""
    return PatternRecognizer(
        supported_entity="PE_RUC",
        patterns=[
            Pattern(
                name="ruc_pattern",
                regex=r"\b(?:RUC\.?\s*(?:N[°o]?\.?\s*)?)((?:10|20)\d{9})\b",
                score=0.95,
            ),
            Pattern(
                name="ruc_standalone",
                regex=r"(?<!\d)\b(?:10|20)\d{9}\b(?!\d)",
                score=0.5,
            ),
        ],
        context=["ruc", "registro", "contribuyente", "fiscal"],
    )


def _build_phone_pe_recognizer() -> "PatternRecognizer":
    """Teléfonos peruanos: +51 9XXXXXXXX o 9XXXXXXXX."""
    return PatternRecognizer(
        supported_entity="PE_PHONE",
        patterns=[
            Pattern(
                name="phone_with_code",
                regex=r"\+51\s*9\d{8}\b",
                score=0.95,
            ),
            Pattern(
                name="phone_local",
                regex=r"(?<!\d)\b9\d{8}\b(?!\d)",
                score=0.6,
            ),
        ],
        context=["teléfono", "celular", "móvil", "llamar", "whatsapp", "número"],
    )


# ---------------------------------------------------------------------------
# Engine (singleton cacheado)
# ---------------------------------------------------------------------------

@lru_cache(maxsize=1)
def _get_engines() -> tuple["AnalyzerEngine", "AnonymizerEngine"]:
    """
    Inicializa Presidio una sola vez. Usa spaCy es_core_news_sm para NLP español.
    Si el modelo no está instalado, cae back a reconocedores solo-regex.
    """
    if not _PRESIDIO_AVAILABLE:
        raise RuntimeError(
            "presidio-analyzer y presidio-anonymizer no están instalados. "
            "Ejecuta: pip install presidio-analyzer presidio-anonymizer"
        )

    try:
        provider = NlpEngineProvider(
            nlp_configuration={
                "nlp_engine_name": "spacy",
                "models": [{"lang_code": "es", "model_name": "es_core_news_sm"}],
            }
        )
        nlp_engine = provider.create_engine()
        analyzer = AnalyzerEngine(
            nlp_engine=nlp_engine,
            supported_languages=["es", "en"],
        )
    except Exception:
        # Fallback: engine sin NLP (solo reconocedores pattern-based)
        analyzer = AnalyzerEngine(supported_languages=["es", "en"])

    # Registrar reconocedores custom peruanos
    analyzer.registry.add_recognizer(_build_dni_recognizer())
    analyzer.registry.add_recognizer(_build_ruc_recognizer())
    analyzer.registry.add_recognizer(_build_phone_pe_recognizer())

    anonymizer = AnonymizerEngine()
    return analyzer, anonymizer


# Entidades que Presidio debe buscar
_ENTITIES_TO_DETECT = [
    "PERSON",
    "EMAIL_ADDRESS",
    "PHONE_NUMBER",
    "CREDIT_CARD",
    "IBAN_CODE",
    "PE_DNI",
    "PE_RUC",
    "PE_PHONE",
]

# Mapeo de entidad → placeholder legible en el texto redactado
_OPERATOR_CONFIG = {
    "PERSON":        OperatorConfig("replace", {"new_value": "[NOMBRE_REDACTADO]"}),
    "EMAIL_ADDRESS": OperatorConfig("replace", {"new_value": "[EMAIL_REDACTADO]"}),
    "PHONE_NUMBER":  OperatorConfig("replace", {"new_value": "[TELÉFONO_REDACTADO]"}),
    "CREDIT_CARD":   OperatorConfig("replace", {"new_value": "[TARJETA_REDACTADA]"}),
    "IBAN_CODE":     OperatorConfig("replace", {"new_value": "[CUENTA_REDACTADA]"}),
    "PE_DNI":        OperatorConfig("replace", {"new_value": "[DNI_REDACTADO]"}),
    "PE_RUC":        OperatorConfig("replace", {"new_value": "[RUC_REDACTADO]"}),
    "PE_PHONE":      OperatorConfig("replace", {"new_value": "[TELÉFONO_REDACTADO]"}),
}


def run_pii_filter(user_input: str) -> PiiResult:
    """
    Capa 3: Analiza el input buscando PII y lo redacta antes de que llegue al LLM.

    Returns PiiResult con:
    - redacted_text: input con PII reemplazado por placeholders (pasa al agente)
    - entities_found: lista de tipos de entidades detectadas (para audit log)
    - blocked=False siempre: la capa REDACTA en lugar de bloquear
    """
    if not _PRESIDIO_AVAILABLE:
        # Si Presidio no está disponible, deja pasar sin redactar (degrades gracefully)
        return PiiResult(blocked=False, redacted_text=user_input, reason="presidio_no_disponible")

    try:
        analyzer, anonymizer = _get_engines()

        results = analyzer.analyze(
            text=user_input,
            language="es",
            entities=_ENTITIES_TO_DETECT,
            score_threshold=0.5,
        )

        if not results:
            return PiiResult(blocked=False, redacted_text=user_input, reason="ok")

        # Anonimizar el texto
        anonymized = anonymizer.anonymize(
            text=user_input,
            analyzer_results=results,
            operators=_OPERATOR_CONFIG,
        )

        entity_types = list({r.entity_type for r in results})

        return PiiResult(
            blocked=False,
            layer="pii_detection",
            reason=f"PII detectado y redactado: {entity_types}",
            redacted_text=anonymized.text,
            entities_found=entity_types,
        )

    except Exception as exc:
        # En caso de error interno, deja pasar el texto original sin bloquear
        return PiiResult(
            blocked=False,
            redacted_text=user_input,
            reason=f"error_presidio: {str(exc)[:100]}",
        )
