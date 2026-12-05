"""Resolve the model endpoint without exposing credentials in results or logs."""

from dataclasses import dataclass, field
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from .store import LOCAL


DEEPSEEK_URL = "https://api.deepseek.com"
DEEPSEEK_MODEL = "deepseek-flash"
DEEPSEEK_KEY_FILE = LOCAL / "deepseek-api-key"
LOCAL_URL = "http://127.0.0.1:8080/v1"


@dataclass(frozen=True)
class Provider:
    base_url: str
    model: str
    kind: str
    api_key: str | None = field(default=None, repr=False)
    object_mode: bool = False

    @property
    def chat_url(self):
        return self.base_url + "/chat/completions"

    @property
    def headers(self):
        return {"Authorization": "Bearer " + self.api_key} if self.api_key else {}

    @property
    def request_options(self):
        # A DeepSeek authorization header is intended for the configured API.
        options = {"headers": self.headers}
        if self.kind == "deepseek":
            options["allow_redirects"] = False
        return options

    def payload_options(self, *, json_object=False, json_schema=None):
        options = {"reasoning_effort": "none"} if self.kind == "deepseek" else {}
        if json_object or json_schema is not None and (self.kind == "deepseek" or self.object_mode):
            options["response_format"] = {"type": "json_object"}
        elif json_schema is not None:
            options["response_format"] = {"type": "json_schema", "json_schema": json_schema}
        return options


def setting(name):
    return os.getenv(name, "").strip() or None


def validated_key(key):
    token = key.strip()
    if not token or len(token) > 512 or not token.isascii() or not all(33 <= ord(c) <= 126 for c in token):
        raise ValueError("DeepSeek API Key 格式无效。")
    return token


def save_deepseek_key(key, path=None):
    """Atomically save a key using the operating system's private temp-file permissions."""
    token = validated_key(key)
    destination = DEEPSEEK_KEY_FILE if path is None else Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with NamedTemporaryFile(mode="w", encoding="ascii", dir=destination.parent, prefix=".deepseek-",
                                delete=False) as stream:
            temp = Path(stream.name)
            stream.write(token + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, destination)
        temp = None
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def saved_key(path):
    try:
        return validated_key(path.read_text(encoding="ascii"))
    except FileNotFoundError:
        return None
    except (OSError, UnicodeError) as exc:
        raise ValueError("无法读取本地 DeepSeek API Key。") from exc


def resolve_provider(key_path=None):
    endpoint = (setting("FINRAG_BASE_URL") or "").rstrip("/")
    model = setting("FINRAG_MODEL")
    generic_key = setting("FINRAG_API_KEY")
    provider = setting("FINRAG_PROVIDER")
    if provider not in (None, "compatible", "deepseek"):
        raise ValueError("FINRAG_PROVIDER 须为 compatible 或 deepseek。")

    deepseek_endpoint = endpoint in {DEEPSEEK_URL, DEEPSEEK_URL + "/v1", DEEPSEEK_URL + "/beta"}
    object_mode = setting("FINRAG_JSON_MODE") == "object"
    if provider == "compatible" or (
        provider is None and not deepseek_endpoint and (endpoint or model or generic_key)
    ):
        return Provider(endpoint or LOCAL_URL, model or "local", "compatible", generic_key, object_mode)

    use_deepseek = provider == "deepseek" or deepseek_endpoint
    dedicated_key = setting("DEEPSEEK_API_KEY")
    if not dedicated_key and use_deepseek and (not endpoint or deepseek_endpoint):
        dedicated_key = generic_key
    if not dedicated_key:
        dedicated_key = saved_key(DEEPSEEK_KEY_FILE if key_path is None else Path(key_path))
    if dedicated_key:
        selected_model = setting("DEEPSEEK_MODEL") or (model if use_deepseek and (not endpoint or deepseek_endpoint) else None)
        return Provider(endpoint if deepseek_endpoint else DEEPSEEK_URL, selected_model or DEEPSEEK_MODEL,
                        "deepseek", validated_key(dedicated_key), object_mode=True)
    if use_deepseek:
        raise ValueError("尚未配置 DeepSeek API Key。请打开工作台的 DeepSeek 设置或设置 DEEPSEEK_API_KEY。")
    return Provider(LOCAL_URL, "local", "compatible", object_mode=object_mode)
