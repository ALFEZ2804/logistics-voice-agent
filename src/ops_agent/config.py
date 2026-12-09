"""Configuración tipada desde el entorno.

`LiveKitSettings` contiene solo la configuración que necesita la web para emitir tokens.
`Settings` la amplía con las credenciales de los proveedores de voz que necesita el worker.
Así, la web puede arrancar con solo credenciales LiveKit.
"""

from __future__ import annotations

from pydantic import AliasChoices, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Default de latencia baja (verificado activo: 200K ctx, el Claude más rápido). Se puede
# sobreescribir con CLAUDE_MODEL (p. ej. claude-sonnet-5) sin tocar código.
DEFAULT_CLAUDE_MODEL = "claude-haiku-4-5"
DEFAULT_LIVEKIT_AGENT_NAME = "assistant-22db"


class LiveKitSettings(BaseSettings):
    """Credenciales mínimas para que la web emita tokens y despache un agente."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    livekit_url: str | None = None
    livekit_api_key: SecretStr | None = None
    livekit_api_secret: SecretStr | None = None
    livekit_agent_name: str = DEFAULT_LIVEKIT_AGENT_NAME

    @field_validator("livekit_agent_name", mode="before")
    @classmethod
    def _agent_name_default_if_blank(cls, value: object) -> object:
        """Un destino vacío se trata como el nombre de agente predeterminado."""
        if isinstance(value, str) and not value.strip():
            return DEFAULT_LIVEKIT_AGENT_NAME
        return value

    @field_validator("livekit_url", "livekit_api_key", "livekit_api_secret", mode="before")
    @classmethod
    def _blank_livekit_to_none(cls, value: object) -> object:
        """Normaliza valores LiveKit vacíos para que se detecten como ausentes."""
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @property
    def livekit_ready(self) -> bool:
        """True solo cuando URL, API key y secreto están configurados."""
        return (
            self.livekit_url is not None
            and self.livekit_api_key is not None
            and self.livekit_api_secret is not None
        )


class Settings(LiveKitSettings):
    """Configuración completa del worker de voz y sus herramientas."""

    # --- STT: Deepgram -------------------------------------------------------------
    deepgram_api_key: SecretStr = Field(
        validation_alias=AliasChoices("DEEPGRAM_API_KEY", "DEEPGRAM_KEY"),
    )

    # --- LLM: Anthropic ------------------------------------------------------------
    anthropic_api_key: SecretStr
    claude_model: str = DEFAULT_CLAUDE_MODEL

    # --- TTS: ElevenLabs -----------------------------------------------------------
    elevenlabs_api_key: SecretStr
    elevenlabs_voice_id: str
    elevenlabs_model: str

    # --- Supabase (opcional, reservado; no usado por el MVP) -----------------------
    supabase_url: str | None = None
    supabase_key: SecretStr | None = None

    @field_validator("claude_model", mode="before")
    @classmethod
    def _model_default_if_blank(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return DEFAULT_CLAUDE_MODEL
        return value

    @field_validator("supabase_url", "supabase_key", mode="before")
    @classmethod
    def _blank_supabase_to_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value


class DemoSettings(LiveKitSettings):
    """Configuración mínima de la API documental, separada del worker de voz."""

    upstash_redis_rest_url: str | None = None
    upstash_redis_rest_token: SecretStr | None = None
    demo_redis_prefix: str = "voice-doc:v1:dev"

    @field_validator("upstash_redis_rest_url", mode="before")
    @classmethod
    def _redis_url_is_https(cls, value: object) -> object:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        if not isinstance(value, str) or not value.startswith("https://"):
            raise ValueError("UPSTASH_REDIS_REST_URL debe usar HTTPS")
        return value.rstrip("/")

    @field_validator("upstash_redis_rest_token", mode="before")
    @classmethod
    def _blank_redis_token_to_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value
