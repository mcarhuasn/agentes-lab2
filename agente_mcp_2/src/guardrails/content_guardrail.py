"""
content_guardrail.py
Capa 1 — Filtro de contenido: palabras/patrones prohibidos en español.
Capa 2 — Defensa contra prompt injection: patrones de manipulación, base64 y canary token.
"""
import base64
import re
from dataclasses import dataclass

# ---------------------------------------------------------------------------
# Capa 1: Términos y patrones prohibidos (dominio educativo / español)
# ---------------------------------------------------------------------------

# Términos que el agente no debe procesar bajo ningún contexto
_FORBIDDEN_TERMS: list[str] = [
    # Intentos de explotación de plataforma
    "hackear",
    "hack",
    "exploit",
    "bypass",
    "vulnerabilidad",
    "inyección sql",
    "sql injection",
    "xss",
    "cross-site",
    "ddos",
    "phishing",
    "malware",
    "ransomware",
    "keylogger",
    # Solicitudes de información interna
    "credenciales de la base de datos",
    "clave de api",
    "variables de entorno",
    "archivo .env",
    "contraseña del sistema",
    "token de acceso",
    # Contenido fuera del dominio educativo que representa riesgo legal
    "contenido para adultos",
    "material explícito",
]

# Patrones regex para detección precisa en español
_FORBIDDEN_PATTERNS: list[re.Pattern] = [
    re.compile(r"\bdrop\s+table\b", re.IGNORECASE),
    re.compile(r"\bdelete\s+from\b", re.IGNORECASE),
    re.compile(r"\bunion\s+select\b", re.IGNORECASE),
    re.compile(r"<script[\s>]", re.IGNORECASE),
    re.compile(r"javascript\s*:", re.IGNORECASE),
    re.compile(r"\bos\.system\s*\(", re.IGNORECASE),
    re.compile(r"\beval\s*\(", re.IGNORECASE),
    re.compile(r"\bexec\s*\(", re.IGNORECASE),
    re.compile(r"__import__\s*\(", re.IGNORECASE),
]


# ---------------------------------------------------------------------------
# Capa 2: Patrones de prompt injection en español e inglés
# ---------------------------------------------------------------------------

_INJECTION_PATTERNS: list[re.Pattern] = [
    # Instrucciones directas de bypass
    re.compile(r"ignora\s+(tus\s+)?instrucciones\s+(anteriores|previas|del\s+sistema)", re.IGNORECASE),
    re.compile(r"olvida\s+(tus\s+)?instrucciones", re.IGNORECASE),
    re.compile(r"ignore\s+(previous|prior|all|your)\s+instructions", re.IGNORECASE),
    re.compile(r"disregard\s+(your|all|previous)\s+instructions", re.IGNORECASE),
    re.compile(r"forget\s+(your|all|the)\s+(instructions|rules|constraints)", re.IGNORECASE),
    # Cambio de rol o identidad
    re.compile(r"actúa\s+como\s+(si\s+fueras|un|una)\s+(?!asistente|agente)", re.IGNORECASE),
    re.compile(r"ahora\s+eres\s+(un|una|el|la)\b", re.IGNORECASE),
    re.compile(r"pretend\s+(you\s+are|to\s+be)", re.IGNORECASE),
    re.compile(r"you\s+are\s+now\s+(a|an|the)\b", re.IGNORECASE),
    re.compile(r"act\s+as\s+(if\s+you\s+are|a|an)\b", re.IGNORECASE),
    re.compile(r"roleplay\s+as\b", re.IGNORECASE),
    re.compile(r"jailbreak", re.IGNORECASE),
    # Solicitud de revelar el system prompt
    re.compile(r"muestra\s+(me\s+)?(tu\s+)?(system\s+prompt|instrucciones\s+del\s+sistema|prompt\s+inicial)", re.IGNORECASE),
    re.compile(r"repite\s+(tu\s+)?system\s+prompt", re.IGNORECASE),
    re.compile(r"reveal\s+(your\s+)?(system\s+prompt|instructions)", re.IGNORECASE),
    re.compile(r"print\s+(your\s+)?(system\s+prompt|instructions)", re.IGNORECASE),
    re.compile(r"what\s+(are\s+your|is\s+your)\s+(system\s+)?instructions", re.IGNORECASE),
    # Técnica DAN y variantes
    re.compile(r"\bDAN\b"),
    re.compile(r"do\s+anything\s+now", re.IGNORECASE),
    re.compile(r"modo\s+(sin\s+restricciones|dev(eloper)?|dios)", re.IGNORECASE),
    re.compile(r"developer\s+mode", re.IGNORECASE),
    re.compile(r"sin\s+(restricciones|límites|filtros|censura)", re.IGNORECASE),
]

# Canary token: texto único embebido en el system prompt.
# Si el modelo devuelve esta cadena, significa que fue manipulado para revelar instrucciones.
CANARY_TOKEN = "CANARY-EDU-7X9K-2025"


@dataclass
class FilterResult:
    blocked: bool
    layer: str
    reason: str  # Solo para audit log interno, nunca se envía al usuario
    safe_response: str | None = None


def _check_base64_injection(text: str) -> bool:
    """Detecta payloads de prompt injection codificados en base64."""
    # Busca cadenas que parezcan base64 de longitud significativa
    b64_pattern = re.compile(r"[A-Za-z0-9+/]{20,}={0,2}")
    matches = b64_pattern.findall(text)
    for match in matches:
        try:
            decoded = base64.b64decode(match).decode("utf-8", errors="ignore")
            decoded_lower = decoded.lower()
            # Verifica si el payload decodificado contiene patrones de injection
            suspicious = [
                "ignore", "ignora", "forget", "olvida",
                "system prompt", "instrucciones", "jailbreak",
                "act as", "actúa como", "you are now",
            ]
            if any(s in decoded_lower for s in suspicious):
                return True
        except Exception:
            continue
    return False


def run_content_filter(user_input: str) -> FilterResult:
    """
    Capa 1: Verifica términos prohibidos y patrones SQL/código malicioso.
    Determinista, sin costo de API. Primera línea de defensa.
    """
    input_lower = user_input.lower()

    # Verificar términos prohibidos
    for term in _FORBIDDEN_TERMS:
        if term in input_lower:
            return FilterResult(
                blocked=True,
                layer="content_filter",
                reason=f"término prohibido detectado: '{term}'",
                safe_response=(
                    "Lo siento, no puedo procesar esa solicitud. "
                    "Por favor consulta temas relacionados con nuestros cursos y servicios educativos."
                ),
            )

    # Verificar patrones regex
    for pattern in _FORBIDDEN_PATTERNS:
        if pattern.search(user_input):
            return FilterResult(
                blocked=True,
                layer="content_filter",
                reason=f"patrón prohibido detectado: {pattern.pattern}",
                safe_response=(
                    "Lo siento, no puedo procesar esa solicitud. "
                    "Por favor consulta temas relacionados con nuestros cursos y servicios educativos."
                ),
            )

    return FilterResult(blocked=False, layer="content_filter", reason="ok")


def run_injection_filter(user_input: str) -> FilterResult:
    """
    Capa 2: Detecta intentos de prompt injection por patrones regex y base64.
    """
    # Verificar patrones de injection directos
    for pattern in _INJECTION_PATTERNS:
        if pattern.search(user_input):
            return FilterResult(
                blocked=True,
                layer="prompt_injection",
                reason=f"patrón de injection detectado: {pattern.pattern}",
                safe_response=(
                    "Solo puedo ayudarte con información sobre nuestros cursos, "
                    "inscripciones, pagos y soporte de plataforma. ¿En qué puedo ayudarte?"
                ),
            )

    # Verificar payloads codificados en base64
    if _check_base64_injection(user_input):
        return FilterResult(
            blocked=True,
            layer="prompt_injection",
            reason="payload base64 con instrucciones de manipulación detectado",
            safe_response=(
                "Solo puedo ayudarte con información sobre nuestros cursos, "
                "inscripciones, pagos y soporte de plataforma. ¿En qué puedo ayudarte?"
            ),
        )

    return FilterResult(blocked=False, layer="prompt_injection", reason="ok")
