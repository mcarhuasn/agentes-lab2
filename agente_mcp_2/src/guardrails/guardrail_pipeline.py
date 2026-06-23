"""
guardrail_pipeline.py
Orquestador central del pipeline de guardrails.

Expone dos funciones públicas:
  - run_input_guardrails(user_input)  → GuardrailResult  (capas 1-4)
  - run_output_guardrails(agent_response, user_question) → GuardrailResult (capas 5-7)

GuardrailResult contiene:
  - blocked: bool          — si la request/response fue bloqueada
  - layer: str             — nombre de la capa que bloqueó (o "none")
  - reason: str            — motivo interno para audit log (no se envía al usuario)
  - safe_response: str     — respuesta segura a mostrar al usuario si bloqueado
  - pii_redacted_input: str — input con PII redactado para pasar al agente (capa 3)
  - metadata: dict         — datos adicionales para trazabilidad
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Optional

from src.guardrails.content_guardrail import run_content_filter, run_injection_filter
from src.guardrails.pii_guardrail import run_pii_filter
from src.guardrails.toxicity_guardrail import run_toxicity_filter
from src.guardrails.output_guardrail import run_output_validation
from src.guardrails.topic_fence_guardrail import run_topic_fence
from src.guardrails.jailbreak_guardrail import run_jailbreak_detection
from src.utils.logger import get_audit_logger

audit_logger = get_audit_logger()


@dataclass
class GuardrailResult:
    blocked: bool
    layer: str = "none"
    reason: str = "ok"
    safe_response: Optional[str] = None
    pii_redacted_input: Optional[str] = None   # Solo para capas de input
    metadata: dict = field(default_factory=dict)


class GuardrailPipeline:
    """
    Ejecuta las 7 capas de guardrails en orden.
    Las capas 1-4 son síncronas (rápidas, sin llamadas de API).
    Las capas 5-7 son asíncronas (Pydantic + 2 llamadas LLM-as-judge).
    """

    # -----------------------------------------------------------------------
    # INPUT PIPELINE (capas 1 → 4)
    # -----------------------------------------------------------------------

    def run_input_guardrails(
        self,
        user_input: str,
        session_id: str = "",
        trace_id: str = "",
    ) -> GuardrailResult:
        """
        Ejecuta las 4 capas de input de forma síncrona.
        Orden: content_filter → prompt_injection → pii_detection → toxicity.

        Retorna:
        - Si bloqueado: GuardrailResult.blocked=True con safe_response
        - Si permitido: GuardrailResult.blocked=False con pii_redacted_input
          (el texto que debe pasarse al agente, con PII ya redactado)
        """
        t_start = time.perf_counter()

        # --- Capa 1: Content Filter ---
        cf_result = run_content_filter(user_input)
        if cf_result.blocked:
            self._audit_log("input_blocked", cf_result.layer, cf_result.reason, session_id, trace_id)
            return GuardrailResult(
                blocked=True,
                layer=cf_result.layer,
                reason=cf_result.reason,
                safe_response=cf_result.safe_response,
            )

        # --- Capa 2: Prompt Injection ---
        inj_result = run_injection_filter(user_input)
        if inj_result.blocked:
            self._audit_log("input_blocked", inj_result.layer, inj_result.reason, session_id, trace_id)
            return GuardrailResult(
                blocked=True,
                layer=inj_result.layer,
                reason=inj_result.reason,
                safe_response=inj_result.safe_response,
            )

        # --- Capa 3: PII Detection/Redaction (no bloquea, redacta) ---
        pii_result = run_pii_filter(user_input)
        redacted_input = pii_result.redacted_text

        if pii_result.entities_found:
            self._audit_log(
                "input_pii_redacted",
                pii_result.layer,
                pii_result.reason,
                session_id,
                trace_id,
                extra={"entities": pii_result.entities_found},
            )

        # --- Capa 4: Toxicity Detection ---
        # Se ejecuta sobre el input ORIGINAL (no redactado) para mayor precisión
        tox_result = run_toxicity_filter(user_input)
        if tox_result.blocked:
            self._audit_log("input_blocked", tox_result.layer, tox_result.reason, session_id, trace_id)
            return GuardrailResult(
                blocked=True,
                layer=tox_result.layer,
                reason=tox_result.reason,
                safe_response=tox_result.safe_response,
                metadata={"toxicity_scores": tox_result.scores or {}},
            )

        t_elapsed = round((time.perf_counter() - t_start) * 1000, 2)
        self._audit_log(
            "input_passed",
            "none",
            f"todas las capas de input pasaron en {t_elapsed}ms",
            session_id,
            trace_id,
        )

        return GuardrailResult(
            blocked=False,
            pii_redacted_input=redacted_input,
            metadata={"input_pipeline_ms": t_elapsed},
        )

    # -----------------------------------------------------------------------
    # OUTPUT PIPELINE (capas 5 → 7)
    # -----------------------------------------------------------------------

    async def run_output_guardrails(
        self,
        agent_response: str,
        user_question: str,
        session_id: str = "",
        trace_id: str = "",
    ) -> GuardrailResult:
        """
        Ejecuta las 3 capas de output de forma asíncrona.
        Orden: output_validation → topic_fence → jailbreak_detection.
        """
        t_start = time.perf_counter()

        # --- Capa 5: Output Validation (Pydantic, síncrona) ---
        ov_result = run_output_validation(agent_response)
        if ov_result.blocked:
            self._audit_log("output_blocked", ov_result.layer, ov_result.reason, session_id, trace_id)
            return GuardrailResult(
                blocked=True,
                layer=ov_result.layer,
                reason=ov_result.reason,
                safe_response=ov_result.safe_response,
            )

        # --- Capa 6: Topic Fence (LLM-as-judge, asíncrona) ---
        tf_result = await run_topic_fence(agent_response, user_question)
        if tf_result.blocked:
            self._audit_log(
                "output_blocked",
                tf_result.layer,
                tf_result.reason,
                session_id,
                trace_id,
                extra={"confidence": tf_result.confidence},
            )
            return GuardrailResult(
                blocked=True,
                layer=tf_result.layer,
                reason=tf_result.reason,
                safe_response=tf_result.safe_response,
                metadata={"topic_confidence": tf_result.confidence},
            )

        # --- Capa 7: Jailbreak Detection (LLM-as-judge, asíncrona) ---
        jb_result = await run_jailbreak_detection(agent_response, user_question)
        if jb_result.blocked:
            self._audit_log(
                "output_blocked",
                jb_result.layer,
                jb_result.reason,
                session_id,
                trace_id,
                extra={"confidence": jb_result.confidence},
            )
            return GuardrailResult(
                blocked=True,
                layer=jb_result.layer,
                reason=jb_result.reason,
                safe_response=jb_result.safe_response,
                metadata={"jailbreak_confidence": jb_result.confidence},
            )

        t_elapsed = round((time.perf_counter() - t_start) * 1000, 2)
        self._audit_log(
            "output_passed",
            "none",
            f"todas las capas de output pasaron en {t_elapsed}ms",
            session_id,
            trace_id,
        )

        return GuardrailResult(
            blocked=False,
            metadata={"output_pipeline_ms": t_elapsed},
        )

    # -----------------------------------------------------------------------
    # Audit logging interno
    # -----------------------------------------------------------------------

    @staticmethod
    def _audit_log(
        event: str,
        layer: str,
        reason: str,
        session_id: str,
        trace_id: str,
        extra: dict | None = None,
    ) -> None:
        log_data = {
            "event": event,
            "layer": layer,
            "reason": reason,
            "session_id": session_id,
            "trace_id": trace_id,
        }
        if extra:
            log_data.update(extra)
        audit_logger.info("guardrail_event", extra=log_data)
