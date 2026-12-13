"""Configuración tipada desde el entorno.

`LiveKitSettings` contiene solo la configuración que necesita la web para emitir tokens.
`Settings` la amplía con las credenciales de los proveedores de voz que necesita el worker.
Así, la web puede arrancar con solo credenciales LiveKit.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Self

from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from .models import Language

# Default de latencia baja (verificado activo: 200K ctx, el Claude más rápido). Se puede
# sobreescribir con CLAUDE_MODEL (p. ej. claude-sonnet-5) sin tocar código.
DEFAULT_CLAUDE_MODEL = "claude-haiku-4-5"
DEFAULT_LIVEKIT_AGENT_NAME = "ops-documents"
# Álvaro, Cercano y claro, agente de voz (ElevenLabs Voice Library, es-peninsular).
DEFAULT_ELEVENLABS_VOICE_ID_ES = "3xATW5paiEuC6JI5e3fg"
DEFAULT_ELEVENLABS_MODEL_ES = "eleven_flash_v2_5"


@dataclass(frozen=True)
class VoiceProfile:
    voice_id: str
    model: str
    stt_language: str
    tts_language: str | None = None


class LiveKitSettings(BaseSettings):
    """Credenciales mínimas para que la web emita tokens y despache un agente."""

    model_config = SettingsConfigDict(
        env_file=None if os.getenv("OPS_LOCAL") == "1" else ".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        hide_input_in_errors=True,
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

    log_level: str = "INFO"

    @field_validator("log_level", mode="before")
    @classmethod
    def _log_level_default_if_blank(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return "INFO"
        return value.strip().upper() if isinstance(value, str) else value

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
    elevenlabs_voice_id_es: str = DEFAULT_ELEVENLABS_VOICE_ID_ES
    elevenlabs_model: str
    elevenlabs_model_es: str = DEFAULT_ELEVENLABS_MODEL_ES

    @field_validator("claude_model", mode="before")
    @classmethod
    def _model_default_if_blank(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return DEFAULT_CLAUDE_MODEL
        return value

    @field_validator("elevenlabs_voice_id_es", mode="before")
    @classmethod
    def _spanish_voice_default_if_blank(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return DEFAULT_ELEVENLABS_VOICE_ID_ES
        return value

    @field_validator("elevenlabs_model_es", mode="before")
    @classmethod
    def _spanish_model_default_if_blank(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return DEFAULT_ELEVENLABS_MODEL_ES
        return value

    def voice_for(self, language: Language | None) -> VoiceProfile:
        if language != Language.ES:
            return VoiceProfile(self.elevenlabs_voice_id, self.elevenlabs_model, "en")
        model = self.elevenlabs_model_es
        explicit = "es" if model in ("eleven_flash_v2_5", "eleven_turbo_v2_5") else None
        return VoiceProfile(self.elevenlabs_voice_id_es, model, "es", explicit)


class DocumentSettings(LiveKitSettings):
    """Configuración que puede cargar la web sin credenciales de voz."""

    supabase_url: str | None = None
    supabase_publishable_key: str | None = None
    supabase_secret_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    document_calls_enabled: bool = False
    document_demo_trace: bool = False
    document_uploads_enabled: bool = False
    document_ip_hmac_secret: SecretStr | None = None

    @model_validator(mode="after")
    def local_target(self) -> Self:
        if os.getenv("OPS_LOCAL") == "1" and (
            self.supabase_url != "http://127.0.0.1:56321"
            or not self.supabase_secret_key
            or not self.supabase_publishable_key
            or not self.livekit_agent_name.startswith("ops-dev-")
            or self.document_demo_trace
        ):
            raise ValueError("Se requiere Supabase local, claves locales y dispatch ops-dev-")
        return self

    @field_validator(
        "supabase_url",
        "supabase_publishable_key",
        "supabase_secret_key",
        "openai_api_key",
        "document_ip_hmac_secret",
        mode="before",
    )
    @classmethod
    def _blank_document_to_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value


__all__ = ["DocumentSettings", "LiveKitSettings", "Settings"]
