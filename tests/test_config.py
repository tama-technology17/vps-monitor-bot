"""Test parsing & validasi environment (.env)."""

from __future__ import annotations

import pytest

from bot.config import ConfigError, parse_settings


def base_env(**extra: str) -> dict[str, str]:
    env = {"BOT_TOKEN": "123:abc", "ADMIN_IDS": "111, 222"}
    env.update(extra)
    return env


def test_parse_settings_defaults():
    settings = parse_settings(base_env())
    assert settings.admin_ids == frozenset({111, 222})
    assert settings.timezone == "Asia/Jakarta"
    assert settings.metric_interval == 60
    assert settings.uptime_check_interval == 300
    assert settings.metric_retention_days == 7
    assert settings.ai_providers == ()
    assert settings.ai_enabled is False  # tidak ada API key
    assert settings.ai_log_max_lines == 80
    defaults = settings.default_settings()
    assert defaults["threshold_cpu"] == "85"
    assert defaults["report_hour"] == "7"
    assert defaults["alerts_enabled"] == "1"
    assert defaults["timezone"] == "Asia/Jakarta"


def test_missing_token_or_admins():
    with pytest.raises(ConfigError, match="BOT_TOKEN"):
        parse_settings({"ADMIN_IDS": "1"})
    with pytest.raises(ConfigError, match="ADMIN_IDS"):
        parse_settings({"BOT_TOKEN": "t"})
    with pytest.raises(ConfigError, match="bukan angka"):
        parse_settings({"BOT_TOKEN": "t", "ADMIN_IDS": "abc"})


def test_lists_merge_and_dedupe():
    settings = parse_settings(
        base_env(
            MONITORED_SERVICES="nginx, ssh ,nginx",
            CONTROLLABLE_SERVICES="nginx,postgresql",
            MONITORED_CONTAINERS="web, db",
            CONTROLLABLE_CONTAINERS="web",
            UPTIME_TARGETS="https://example.com, http://example.org/health",
        )
    )
    assert settings.monitored_services == ("nginx", "ssh", "postgresql")
    assert settings.controllable_services == ("nginx", "postgresql")
    assert settings.monitored_containers == ("web", "db")
    assert settings.controllable_containers == ("web",)
    assert settings.uptime_targets == ("https://example.com", "http://example.org/health")


@pytest.mark.parametrize(
    "extra",
    [
        {"MONITORED_SERVICES": "nginx;rm -rf /"},
        {"MONITORED_SERVICES": "-evil"},
        {"CONTROLLABLE_SERVICES": "a b"},
        {"MONITORED_CONTAINERS": "-bad"},
        {"MONITORED_CONTAINERS": "bad/name"},
        {"UPTIME_TARGETS": "example.com"},
        {"METRIC_INTERVAL": "5"},
        {"METRIC_INTERVAL": "abc"},
        {"METRIC_RETENTION_DAYS": "0"},
        {"AI_MAX_OUTPUT_TOKENS": "10"},
        {"RATE_LIMIT_AI": "0"},
    ],
)
def test_invalid_values_rejected(extra):
    with pytest.raises(ConfigError):
        parse_settings(base_env(**extra))


def test_provider_chain_order_and_vision():
    settings = parse_settings(
        base_env(
            NVIDIA_API_KEY="nv1",
            NVIDIA_VISION="true",
            GROQ_API_KEY="g1",
            OPENROUTER_API_KEY="or1",
            GEMINI_API_KEY="gm1",
            OPENROUTER_VISION="false",
        )
    )
    names = [p.name for p in settings.ai_providers]
    assert names == ["nvidia", "groq", "openrouter", "gemini"]
    by_name = {p.name: p for p in settings.ai_providers}
    assert by_name["nvidia"].model == "nvidia/nemotron-3.5-super-vl-120b-a12b"
    assert by_name["nvidia"].base_url == "https://integrate.api.nvidia.com/v1"
    assert by_name["nvidia"].vision is True
    assert by_name["groq"].vision is False
    assert by_name["openrouter"].vision is False
    assert by_name["gemini"].vision is True
    assert by_name["gemini"].base_url == "https://generativelanguage.googleapis.com/v1beta/openai"
    assert settings.ai_enabled is True


def test_only_configured_providers_enabled():
    settings = parse_settings(base_env(GROQ_API_KEY="g1"))
    assert [p.name for p in settings.ai_providers] == ["groq"]
    assert settings.ai_enabled is True


def test_ai_enabled_false_flag():
    settings = parse_settings(base_env(NVIDIA_API_KEY="nv1", AI_ENABLED="false"))
    assert len(settings.ai_providers) == 1
    assert settings.ai_enabled is False


def test_paths_and_docker_host():
    settings = parse_settings(base_env(DATA_DIR="/tmp/vpsdata", DOCKER_HOST="unix:///run/docker.sock"))
    assert str(settings.data_dir) == "/tmp/vpsdata"
    assert settings.docker_host == "unix:///run/docker.sock"
    # path relatif di-resolve terhadap folder proyek
    rel = parse_settings(base_env(DATA_DIR="mydata"))
    assert rel.data_dir.is_absolute()
    assert rel.data_dir.name == "mydata"
