"""
logger.py — Logger principal + Audit logger para eventos de guardrails.

Mantiene el get_logger() original sin cambios.
Agrega get_audit_logger() que escribe a audit.log en JSON lines.
El audit log registra SOLO el hecho del evento (layer, reason, blocked)
nunca el contenido sensible del usuario.
"""
import logging
import os
from pythonjsonlogger import jsonlogger


# ---------------------------------------------------------------------------
# Logger original — sin cambios
# ---------------------------------------------------------------------------

def get_logger(name: str = __name__) -> logging.Logger:
    logger = logging.getLogger(name)
    
    if not logger.handlers:
        handler = logging.StreamHandler()
        formatter = jsonlogger.JsonFormatter(
                                                fmt="%(asctime)s %(name)s %(levelname)s %(message)s"
                                            )
        handler.setFormatter(formatter)
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
    
    return logger


# ---------------------------------------------------------------------------
# Audit logger — NUEVO
# Escribe a archivo audit.log en formato JSON lines (una entrada por línea).
# Nivel mínimo: INFO. No propaga al root logger para no mezclar con logs generales.
# ---------------------------------------------------------------------------

_AUDIT_LOG_PATH = os.getenv("GUARDRAIL_AUDIT_LOG_PATH", "audit.log")


def get_audit_logger() -> logging.Logger:
    """
    Retorna el logger de auditoría de guardrails.

    Características:
    - Escribe a audit.log en JSON lines (una entrada por línea)
    - No propaga al root logger
    - Solo registra el TIPO de evento y metadatos, nunca el contenido sensible
    - Formato: {"timestamp": "...", "event": "...", "layer": "...", "reason": "...",
                 "session_id": "...", "trace_id": "...", ...extras}
    """
    audit_logger = logging.getLogger("guardrail.audit")

    if not audit_logger.handlers:
        # Handler a archivo para persistencia
        file_handler = logging.FileHandler(_AUDIT_LOG_PATH, encoding="utf-8")
        file_formatter = jsonlogger.JsonFormatter(
            fmt="%(asctime)s %(levelname)s %(message)s %(event)s %(layer)s %(reason)s %(session_id)s %(trace_id)s"
        )
        file_handler.setFormatter(file_formatter)
        audit_logger.addHandler(file_handler)

        # Handler a consola para visibilidad en desarrollo
        stream_handler = logging.StreamHandler()
        stream_handler.setFormatter(jsonlogger.JsonFormatter(
            fmt="%(asctime)s AUDIT %(levelname)s %(message)s"
        ))
        audit_logger.addHandler(stream_handler)

        audit_logger.setLevel(logging.INFO)
        audit_logger.propagate = False  # No mezclar con logs generales

    return audit_logger
