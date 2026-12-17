"""Privacy rules that code can enforce. Hard rule: NO CLOUD AI, EVER.

Robin's only brains are Apple's on-device model and local Ollama models. No hosted LLM, not even as an option.
"""

import os
import re
from importlib.metadata import distributions
from urllib.parse import urlsplit

# SDKs for hosted LLMs. None of these may ever be installed in Robin's environment.
CLOUD_LLM_PACKAGES = {
    "openai", "anthropic", "groq", "google-generativeai", "google-genai", "google-cloud-aiplatform", "vertexai",
    "mistralai", "cohere", "litellm", "together", "fireworks-ai", "replicate", "openrouter", "ai21", "boto3",
    "huggingface-hub", "langchain-openai", "langchain-anthropic", "langchain-google-genai", "perplexity",
    "deepseek", "xai", "voyageai",
}
# Telemetry / analytics SDKs: none allowed either.
TELEMETRY_PACKAGES = {"posthog", "sentry-sdk", "mixpanel", "amplitude-analytics", "analytics-python", "segment-analytics-python",
                      "datadog", "ddtrace", "bugsnag", "rollbar", "newrelic", "opentelemetry-sdk",
                      "opentelemetry-exporter-otlp", "statsig"}

# Ollama "cloud" models run on ollama.com servers even though Robin talks to localhost. Never allowed.
_CLOUD_MODEL = re.compile(r"(?:^|[:\-])cloud\b|-cloud$|:cloud", re.I)

LOOPBACK = {"127.0.0.1", "localhost", "::1"}

# Opt-out switches for libraries that might phone home (belt and braces: none are expected to).
PRIVACY_ENV = {
    "DO_NOT_TRACK": "1",
    "OTEL_SDK_DISABLED": "true",
    "OTEL_TRACES_EXPORTER": "none",
    "OTEL_METRICS_EXPORTER": "none",
    "OTEL_LOGS_EXPORTER": "none",
    "HF_HUB_DISABLE_TELEMETRY": "1",
    "HF_HUB_OFFLINE": "1",
    "ANONYMIZED_TELEMETRY": "False",
}


class PrivacyViolation(Exception):
    pass


def apply_privacy_env() -> None:
    for k, v in PRIVACY_ENV.items():
        os.environ.setdefault(k, v)


def installed_packages() -> set[str]:
    return {(d.metadata["Name"] or "").lower().replace("_", "-") for d in distributions()}


def forbidden_packages() -> dict[str, list[str]]:
    pkgs = installed_packages()
    return {"cloud_llm": sorted(pkgs & CLOUD_LLM_PACKAGES), "telemetry": sorted(pkgs & TELEMETRY_PACKAGES)}


def is_cloud_model(name: str) -> bool:
    return bool(_CLOUD_MODEL.search(name or ""))


def is_loopback_url(url: str) -> bool:
    host = (urlsplit(url if "://" in url else f"http://{url}").hostname or "").lower()
    return host in LOOPBACK


# Apple's on-device model only. OS 27 added a server model class (Private Cloud Compute): never allowed, like the
# Ollama :cloud models. Checked three ways: the setting, the helper's /health answer, and the helper's source.
APPLE_ON_DEVICE = {"on-device", "ondevice", "default", "system", "core", "core-advanced", "afm"}
_PCC = re.compile(r"private.?cloud|\bpcc\b|cloud|server|remote", re.I)
_PCC_CODE = re.compile(r"PrivateCloudCompute")


def check_apple_model(name: str) -> None:
    n = (name or "on-device").strip().lower()
    if _PCC.search(n) or n not in APPLE_ON_DEVICE:
        raise PrivacyViolation(f"Apple model '{name}' is not the on-device model (Private Cloud Compute runs on "
                               "Apple's servers): not allowed. Use ROBIN_APPLE_MODEL=on-device")


def check_apple_health(h: dict | None) -> None:
    """The helper must say it runs the ON-DEVICE model (never Private Cloud Compute)."""
    if not isinstance(h, dict):
        return
    if h.get("pcc") or h.get("on_device") is False or _PCC.search(str(h.get("variant") or "")):
        raise PrivacyViolation("the Apple helper reports a non-on-device model (Private Cloud Compute): refused")


def check_apple_source(text: str) -> None:
    """The helper's Swift source must never use the Private Cloud Compute model (comments may mention it)."""
    code = "\n".join(line.split("//", 1)[0] for line in text.splitlines())
    if _PCC_CODE.search(code):
        raise PrivacyViolation("apple/RobinAppleHelper.swift uses Private Cloud Compute: refused (on-device only)")


def check_brain_settings(brain: str, model: str, ollama_host: str, apple_model: str = "on-device",
                         hybrid: bool = False) -> None:
    """Refuse any setup where the brain could leave the Mac."""
    if brain not in ("ollama", "apple"):
        raise PrivacyViolation(f"unknown brain '{brain}': only 'ollama' (local) and 'apple' (on-device) exist")
    if brain == "apple" or hybrid:
        check_apple_model(apple_model)
    if brain == "ollama":
        if not is_loopback_url(ollama_host):
            raise PrivacyViolation(f"OLLAMA_HOST must be on this Mac (127.0.0.1/localhost), not {ollama_host}")
        if is_cloud_model(model):
            raise PrivacyViolation(f"'{model}' is an Ollama cloud model (runs on remote servers): not allowed")
