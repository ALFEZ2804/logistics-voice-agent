"""Unit: carga de config y redacción de secretos en logging.

Tests herméticos: se limpian todas las variables canónicas y se construye con
``Settings(_env_file=None)`` para no depender del `.env` real de la máquina. Cubren:
carga de nombres canónicos, mapeo dual de Deepgram (DEEPGRAM_API_KEY / DEEPGRAM_KEY),
default de CLAUDE_MODEL, degradación a console sin las LIVEKIT_*, y la redacción de
secretos del logging.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from ops_agent.config import DEFAULT_CLAUDE_MODEL, LiveKitSettings, Settings
from ops_agent.logging import redact_event
from ops_agent.models import Language

# Todas las variables que la config lee; se borran antes de cada test para aislar del
# entorno real de la máquina y del `.env` del proyecto.
_ALL_VARS = (
    "DEEPGRAM_API_KEY",
    "DEEPGRAM_KEY",
    "ANTHROPIC_API_KEY",
    "CLAUDE_MODEL",
    "ELEVENLABS_API_KEY",
    "ELEVENLABS_VOICE_ID",
    "ELEVENLABS_VOICE_ID_ES",
    "ELEVENLABS_MODEL_ES",
    "ELEVENLABS_MODEL",
    "LIVEKIT_URL",
    "LIVEKIT_API_KEY",
    "LIVEKIT_API_SECRET",
    "LIVEKIT_AGENT_NAME",
    "SUPABASE_URL",
    "SUPABASE_KEY",
    "UPSTASH_REDIS_REST_URL",
    "UPSTASH_REDIS_REST_TOKEN",
    "DEMO_REDIS_PREFIX",
)

# Mínimo para que la config valide (las tres claves requeridas + los campos de ElevenLabs).
_BASE_ENV = {
    "DEEPGRAM_API_KEY": "dg-canonical",
    "ANTHROPIC_API_KEY": "sk-ant-test",
    "ELEVENLABS_API_KEY": "el-test",
    "ELEVENLABS_VOICE_ID": "voice-123",
    "ELEVENLABS_MODEL": "eleven_flash_v2_5",
}


@pytest.fixture
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Borra todas las variables canónicas antes del test (aislamiento)."""
    for var in _ALL_VARS:
        monkeypatch.delenv(var, raising=False)


def _set(monkeypatch: pytest.MonkeyPatch, env: dict[str, str]) -> None:
    for key, value in env.items():
        monkeypatch.setenv(key, value)


def test_loads_canonical_names(clean_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    _set(monkeypatch, _BASE_ENV)
    settings = Settings(_env_file=None)  # type: ignore[call-arg]

    assert settings.deepgram_api_key.get_secret_value() == "dg-canonical"
    assert settings.anthropic_api_key.get_secret_value() == "sk-ant-test"
    assert settings.elevenlabs_api_key.get_secret_value() == "el-test"
    assert settings.elevenlabs_voice_id == "voice-123"
    assert settings.elevenlabs_model == "eleven_flash_v2_5"


def test_deepgram_fallback_to_karumi_name(clean_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    env = {k: v for k, v in _BASE_ENV.items() if k != "DEEPGRAM_API_KEY"}
    env["DEEPGRAM_KEY"] = "dg-from-karumi"
    _set(monkeypatch, env)

    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.deepgram_api_key.get_secret_value() == "dg-from-karumi"


def test_deepgram_canonical_wins_over_fallback(
    clean_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set(monkeypatch, {**_BASE_ENV, "DEEPGRAM_KEY": "dg-from-karumi"})
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.deepgram_api_key.get_secret_value() == "dg-canonical"


def test_claude_model_default_when_absent(clean_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    _set(monkeypatch, _BASE_ENV)
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.claude_model == DEFAULT_CLAUDE_MODEL


def test_claude_model_default_when_blank(clean_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    _set(monkeypatch, {**_BASE_ENV, "CLAUDE_MODEL": "   "})
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.claude_model == DEFAULT_CLAUDE_MODEL


def test_claude_model_override_is_honored(clean_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    _set(monkeypatch, {**_BASE_ENV, "CLAUDE_MODEL": "claude-sonnet-5"})
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.claude_model == "claude-sonnet-5"


def test_degrades_to_console_without_livekit(
    clean_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set(monkeypatch, _BASE_ENV)
    settings = Settings(_env_file=None)  # type: ignore[call-arg]

    assert settings.livekit_url is None
    assert settings.livekit_api_key is None
    assert settings.livekit_api_secret is None
    assert settings.livekit_ready is False


def test_web_settings_require_only_livekit_credentials(
    clean_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set(
        monkeypatch,
        {
            "LIVEKIT_URL": "wss://example.livekit.cloud",
            "LIVEKIT_API_KEY": "lk-key",
            "LIVEKIT_API_SECRET": "lk-secret",
        },
    )
    settings = LiveKitSettings(_env_file=None)  # type: ignore[call-arg]

    assert settings.livekit_ready is True
    assert settings.livekit_agent_name == "ops-documents"


def test_livekit_agent_name_defaults_to_ops_agent(
    clean_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set(monkeypatch, _BASE_ENV)
    settings = Settings(_env_file=None)  # type: ignore[call-arg]

    assert settings.livekit_agent_name == "ops-documents"


def test_livekit_agent_name_blank_uses_default(
    clean_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set(monkeypatch, {**_BASE_ENV, "LIVEKIT_AGENT_NAME": "  "})
    settings = Settings(_env_file=None)  # type: ignore[call-arg]

    assert settings.livekit_agent_name == "ops-documents"


def test_livekit_agent_name_can_be_overridden(
    clean_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set(monkeypatch, {**_BASE_ENV, "LIVEKIT_AGENT_NAME": "ops-documents"})
    settings = Settings(_env_file=None)  # type: ignore[call-arg]

    assert settings.livekit_agent_name == "ops-documents"


def test_livekit_ready_when_all_present(clean_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    _set(
        monkeypatch,
        {
            **_BASE_ENV,
            "LIVEKIT_URL": "wss://example.livekit.cloud",
            "LIVEKIT_API_KEY": "lk-key",
            "LIVEKIT_API_SECRET": "lk-secret",
        },
    )
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.livekit_ready is True
    assert settings.livekit_url == "wss://example.livekit.cloud"


def test_document_voice_profile_keeps_english_and_uses_peninsular_spanish(
    clean_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set(monkeypatch, _BASE_ENV)
    cfg = Settings(_env_file=None)  # type: ignore[call-arg]
    assert cfg.voice_for(Language.EN).voice_id == _BASE_ENV["ELEVENLABS_VOICE_ID"]
    assert cfg.voice_for(None) == cfg.voice_for(Language.EN)
    es = cfg.voice_for(Language.ES)
    assert (es.voice_id, es.model, es.stt_language, es.tts_language) == (
        "3xATW5paiEuC6JI5e3fg",
        "eleven_flash_v2_5",
        "es",
        "es",
    )


def test_blank_livekit_values_degrade(clean_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    _set(
        monkeypatch,
        {**_BASE_ENV, "LIVEKIT_URL": "", "LIVEKIT_API_KEY": "  ", "LIVEKIT_API_SECRET": ""},
    )
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.livekit_url is None
    assert settings.livekit_ready is False


def test_missing_required_key_fails_loud(clean_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    env = {k: v for k, v in _BASE_ENV.items() if k != "ANTHROPIC_API_KEY"}
    _set(monkeypatch, env)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)  # type: ignore[call-arg]


def test_repr_does_not_leak_secrets(clean_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    _set(monkeypatch, _BASE_ENV)
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert "dg-canonical" not in repr(settings)
    assert "sk-ant-test" not in repr(settings)


# --- Redacción de secretos en logging ------------------------------------------------


def test_redacts_by_field_name() -> None:
    redacted = redact_event({"deepgram_api_key": "dg-canonical", "turn_id": 3})
    assert redacted["deepgram_api_key"] == "«redacted»"
    assert redacted["turn_id"] == 3  # los no-secretos se conservan


def test_redacts_secretstr_values() -> None:
    from pydantic import SecretStr

    redacted = redact_event({"payload": SecretStr("hidden")})
    assert redacted["payload"] == "«redacted»"
    assert "hidden" not in str(redacted)


def test_isolated_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    from ops_agent.config import DocumentSettings

    monkeypatch.setenv("OPS_LOCAL", "1")
    monkeypatch.setenv("SUPABASE_SECRET_KEY", "local")
    monkeypatch.setenv("SUPABASE_PUBLISHABLE_KEY", "local")
    monkeypatch.setenv("LIVEKIT_AGENT_NAME", "ops-dev-test")
    monkeypatch.setenv("SUPABASE_URL", "https://remote.invalid")
    with pytest.raises(ValueError):
        DocumentSettings(_env_file=None)  # type: ignore[call-arg]
    monkeypatch.setenv("SUPABASE_URL", "http://127.0.0.1:56321")
    assert DocumentSettings(_env_file=None).livekit_agent_name == "ops-dev-test"  # type: ignore[call-arg]


async def test_build_session_uses_smooth_consistent_voice_options(
    clean_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    from livekit.agents.types import NOT_GIVEN
    from livekit.plugins import anthropic, elevenlabs

    from ops_agent.agent import _build_session

    # Evitar que AgentSession dispare llamadas de red de prewarm en un test offline.
    monkeypatch.setattr(anthropic.LLM, "prewarm", lambda self, *, loop=None: None)
    _set(monkeypatch, _BASE_ENV)
    settings = Settings(_env_file=None)  # type: ignore[call-arg]

    es_session = _build_session(settings, None, document=True, language=Language.ES)
    en_session = _build_session(settings, None, document=True, language=Language.EN)
    try:
        assert isinstance(es_session.tts, elevenlabs.TTS)
        es_opts = es_session.tts._opts
        assert es_opts.encoding == "pcm_24000"
        assert es_opts.auto_mode is True
        assert es_opts.chunk_length_schedule is NOT_GIVEN
        assert isinstance(es_opts.voice_settings, elevenlabs.VoiceSettings)
        assert es_opts.voice_settings.stability == 0.70
        assert es_opts.voice_settings.similarity_boost == 0.80
        assert es_opts.voice_settings.style == 0.0
        assert es_opts.voice_settings.use_speaker_boost is True
        assert es_opts.apply_text_normalization == "on"
        assert es_opts.preferred_alignment == "original"
        assert es_opts.enable_logging is False

        endpointing = es_session.options.endpointing
        assert endpointing["min_delay"] == 0.65

        interruption = es_session.options.interruption
        assert interruption["mode"] == "vad"
        assert interruption["min_words"] == 2
        assert interruption["min_duration"] == 0.75
        assert interruption["false_interruption_timeout"] is None
        assert interruption["resume_false_interruption"] is False

        assert isinstance(en_session.tts, elevenlabs.TTS)
        en_opts = en_session.tts._opts
        assert en_opts.encoding == "pcm_24000"
        assert en_opts.auto_mode is True
        assert en_opts.apply_text_normalization == "off"
        assert en_opts.preferred_alignment is NOT_GIVEN
    finally:
        for sess in (es_session, en_session):
            if isinstance(sess.llm, anthropic.LLM):
                await sess.llm.aclose()
            if isinstance(sess.tts, elevenlabs.TTS):
                await sess.tts.aclose()
            if sess.stt is not None:
                await sess.stt.aclose()
