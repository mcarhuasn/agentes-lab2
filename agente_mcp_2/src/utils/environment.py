"""
environment.py — Variables de entorno del proyecto.

Mantiene las variables originales sin cambios.
Agrega variables de configuración para los guardrails.
"""
from decouple import config

# ---------------------------------------------------------------------------
# Variables originales — sin cambios
# ---------------------------------------------------------------------------

OPENAI_API_KEY: str = config("OPENAI_API_KEY")
OPENAI_MODEL: str = config("OPENAI_MODEL")

DATABASE_URL: str = config("DATABASE_URL")
HISTORY_LIMIT: int = config("HISTORY_LIMIT", default=10, cast=int)

QDRANT_URL: str | None = config("QDRANT_URL", default=None)
QDRANT_API_KEY: str | None = config("QDRANT_API_KEY", default=None)
QDRANT_COLLECTION_NAME: str = config("QDRANT_COLLECTION_NAME", default="academy")

NEON_API_KEY: str | None = config("NEON_API_KEY", default=None)

LANGSMITH_API_KEY: str | None = config("LANGSMITH_API_KEY", default=None)
LANGSMITH_PROJECT: str = config("LANGSMITH_PROJECT", default="agente-mcp-2-tarea-03")
LANGSMITH_ENDPOINT: str = config("LANGSMITH_ENDPOINT", default="https://api.smith.langchain.com")


# ---------------------------------------------------------------------------
# Variables de guardrails — NUEVAS
# ---------------------------------------------------------------------------

# Modelo juez para topic_fence y jailbreak_detection (más barato que gpt-4o)
GUARDRAIL_JUDGE_MODEL: str = config("GUARDRAIL_JUDGE_MODEL", default="gpt-4o-mini")

# Threshold de toxicidad (0.0–1.0). Valores más bajos = más estricto.
GUARDRAIL_TOXICITY_THRESHOLD: float = config(
    "GUARDRAIL_TOXICITY_THRESHOLD", default=0.7, cast=float
)

# Longitud mínima y máxima del output del agente (en caracteres)
GUARDRAIL_OUTPUT_MIN_LENGTH: int = config(
    "GUARDRAIL_OUTPUT_MIN_LENGTH", default=5, cast=int
)
GUARDRAIL_OUTPUT_MAX_LENGTH: int = config(
    "GUARDRAIL_OUTPUT_MAX_LENGTH", default=4000, cast=int
)

# Rate limiting: requests por minuto por IP
GUARDRAIL_RATE_LIMIT_RPM: int = config(
    "GUARDRAIL_RATE_LIMIT_RPM", default=5, cast=int
)

# Ruta del archivo de audit log
GUARDRAIL_AUDIT_LOG_PATH: str = config(
    "GUARDRAIL_AUDIT_LOG_PATH", default="audit.log"
)
