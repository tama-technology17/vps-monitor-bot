"""Klien AI kompatibel OpenAI (NVIDIA NIM + fallback Groq/OpenRouter/Gemini) dengan tool calling."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Awaitable, Callable
from zoneinfo import ZoneInfo

import httpx

from bot.ai.prompts import SYSTEM_PROMPT
from bot.config import ProviderConfig
from bot.utils.formatting import redact, truncate

ToolExecutorFn = Callable[[str, dict[str, Any]], Awaitable[str]]

MAX_TOOL_ROUNDS = 4
MAX_TOOL_OUTPUT = 4000
MAX_CONTEXT_CHARS = 12000
# Model reasoning (mis. NVIDIA Nemotron) memakai sebagian `max_tokens` untuk
# `reasoning_content` sebelum menulis jawaban. Beri anggaran minimum & batas atas.
REASONING_MIN_TOKENS = 4096
MAX_TOKEN_CAP = 8192

logger = logging.getLogger(__name__)


@dataclass
class AIResult:
    text: str = ""
    provider: str = ""
    model: str = ""
    used_tools: bool = False
    tool_names: list[str] = field(default_factory=list)
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None and bool(self.text)


class ProviderError(RuntimeError):
    """Satu provider gagal; provider berikutnya akan dicoba."""


def _parse_args(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str) or not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
    except (ValueError, TypeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _extract_content(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                parts.append(str(item.get("text") or ""))
            elif isinstance(item, str):
                parts.append(item)
        return "\n".join(parts)
    return str(content)


class AIClient:
    """Rantai provider AI. `ask()` adalah pintu masuk utama untuk semua fitur AI."""

    def __init__(
        self,
        providers: list[ProviderConfig] | tuple[ProviderConfig, ...],
        *,
        timeout: float = 60.0,
        max_tokens: int = 1024,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.providers: list[ProviderConfig] = list(providers)
        self.timeout = timeout
        self.max_tokens = max_tokens
        self._http = http_client
        self._owns_http = http_client is None
        self._tools_ok: dict[tuple[str, str, str], bool] = {}
        self._reasoning_models: set[tuple[str, str, str]] = set()

    def _http_client(self) -> httpx.AsyncClient:
        if self._http is None:
            self._http = httpx.AsyncClient(timeout=httpx.Timeout(self.timeout, connect=10.0))
            self._owns_http = True
        return self._http

    async def aclose(self) -> None:
        if self._owns_http and self._http is not None:
            await self._http.aclose()
        self._http = None

    # ---------- pintu masuk utama ----------

    async def ask(
        self,
        *,
        user_text: str,
        history: list[dict[str, str]] | None = None,
        media_parts: list[dict[str, Any]] | None = None,
        tool_executor: ToolExecutorFn | None = None,
        tools: list[dict[str, Any]] | None = None,
        fallback_context: str = "",
        system_extra: str = "",
        max_tokens: int | None = None,
        allow_tools: bool = True,
        temperature: float = 0.3,
        tz: ZoneInfo | None = None,
    ) -> AIResult:
        if not self.providers:
            return AIResult(error="AI belum dikonfigurasi. Isi NVIDIA_API_KEY (atau API key provider lain) di .env.")

        now = datetime.now(tz) if tz is not None else datetime.now()
        system_sections = [SYSTEM_PROMPT, f"Waktu server: {now.strftime('%A, %d-%m-%Y %H:%M %Z')}."]
        if fallback_context.strip():
            system_sections.append(f"Data VPS nyata saat ini:\n{fallback_context.strip()}")
        if system_extra.strip():
            system_sections.append(system_extra.strip())
        messages: list[dict[str, Any]] = [{"role": "system", "content": "\n\n".join(system_sections)}]

        for item in (history or [])[-20:]:
            role = item.get("role")
            content = item.get("content")
            if role in ("user", "assistant") and isinstance(content, str) and content.strip():
                messages.append({"role": role, "content": truncate(content, 1500)})

        parts = list(media_parts or [])
        if parts:
            user_content: Any = [{"type": "text", "text": user_text}] + parts
        else:
            user_content = user_text
        messages.append({"role": "user", "content": user_content})

        has_image = any(isinstance(p, dict) and p.get("type") == "image_url" for p in parts)

        candidates = [p for p in self.providers if (not has_image or p.vision)]
        if not candidates:
            return AIResult(error="Tidak ada provider AI yang mendukung input gambar.")

        errors: list[str] = []
        for provider in candidates:
            try:
                return await self._run_provider(
                    provider,
                    messages,
                    tools=tools,
                    tool_executor=tool_executor,
                    allow_tools=allow_tools,
                    max_tokens=max_tokens or self.max_tokens,
                    temperature=temperature,
                )
            except ProviderError as exc:
                errors.append(f"{provider.name}: {exc}")
                logger.warning("Provider AI %s gagal: %s", provider.name, exc)
            except Exception as exc:  # pragma: no cover - jaring pengaman
                errors.append(f"{provider.name}: {type(exc).__name__}")
                logger.exception("Error tak terduga pada provider AI %s", provider.name)
        return AIResult(error="; ".join(errors)[:500] or "Semua provider AI gagal dihubungi.")

    # ---------- deteksi model reasoning & pesan error ----------

    def _detect_reasoning(
        self,
        key: tuple[str, str, str],
        data: dict[str, Any],
        message: dict[str, Any],
    ) -> bool:
        reasoning = message.get("reasoning_content")
        if isinstance(reasoning, str) and reasoning.strip():
            self._reasoning_models.add(key)
            return True
        usage = data.get("usage")
        if isinstance(usage, dict):
            details = usage.get("completion_tokens_details")
            if isinstance(details, dict) and (details.get("reasoning_tokens") or 0) > 0:
                self._reasoning_models.add(key)
                return True
        return False

    @staticmethod
    def _empty_content_error(choice: dict[str, Any], message: dict[str, Any]) -> ProviderError:
        finish = choice.get("finish_reason")
        if finish == "length":
            return ProviderError(
                "jawaban model kosong (finish_reason=length; model kehabisan token saat reasoning, "
                "naikkan AI_MAX_OUTPUT_TOKENS)"
            )
        refusal = message.get("refusal")
        if isinstance(refusal, str) and refusal.strip():
            return ProviderError(f"jawaban model kosong (model menolak: {refusal.strip()[:150]})")
        return ProviderError(f"jawaban model kosong (finish_reason={finish})")

    # ---------- satu provider dengan loop tool calling ----------

    async def _run_provider(
        self,
        provider: ProviderConfig,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None,
        tool_executor: ToolExecutorFn | None,
        allow_tools: bool,
        max_tokens: int,
        temperature: float,
    ) -> AIResult:
        key = (provider.name, provider.base_url, provider.model)
        use_tools = bool(allow_tools and tools and tool_executor and self._tools_ok.get(key, True))
        conversation: list[dict[str, Any]] = [dict(m) for m in messages]
        tool_names: list[str] = []
        token_budget = int(max_tokens)
        if key in self._reasoning_models:
            token_budget = max(token_budget, REASONING_MIN_TOKENS)

        for round_no in range(MAX_TOOL_ROUNDS + 1):
            if use_tools and self._tools_ok.get(key) is False:
                use_tools = False
            # Putaran terakhir tidak menawarkan tools agar model wajib menjawab
            # berdasarkan data yang sudah dikumpulkan.
            tools_active = bool(use_tools and round_no < MAX_TOOL_ROUNDS)

            while True:
                payload: dict[str, Any] = {
                    "model": provider.model,
                    "messages": conversation,
                    "max_tokens": int(token_budget),
                    "temperature": temperature,
                }
                if tools_active:
                    payload["tools"] = tools
                    payload["tool_choice"] = "auto"

                data = await self._post(provider, payload)
                choices = data.get("choices") or []
                choice = choices[0] if choices and isinstance(choices[0], dict) else {}
                message = choice.get("message") or {}
                if not isinstance(message, dict):
                    message = {}
                calls = message.get("tool_calls") or []

                if calls and tools_active and tool_executor is not None:
                    normalized: list[dict[str, Any]] = []
                    for idx, call in enumerate(calls):
                        if not isinstance(call, dict):
                            continue
                        fn = call.get("function") or {}
                        arguments = fn.get("arguments")
                        if not isinstance(arguments, str):
                            arguments = json.dumps(arguments if arguments is not None else {}, ensure_ascii=False)
                        normalized.append(
                            {
                                "id": str(call.get("id") or f"call_{round_no}_{idx}"),
                                "type": "function",
                                "function": {"name": str(fn.get("name") or ""), "arguments": arguments},
                            }
                        )
                    if normalized:
                        conversation.append(
                            {"role": "assistant", "content": message.get("content") or "", "tool_calls": normalized}
                        )
                        for call in normalized:
                            fn = call["function"]
                            args = _parse_args(fn["arguments"])
                            try:
                                output = await tool_executor(fn["name"], args)
                            except Exception as exc:
                                logger.warning("Tool %s error: %s", fn["name"], exc)
                                output = f"Tool {fn['name']} gagal dijalankan: {type(exc).__name__}"
                            output_text = truncate(redact(str(output or "")), MAX_TOOL_OUTPUT) or "(data kosong)"
                            tool_names.append(fn["name"])
                            conversation.append(
                                {"role": "tool", "tool_call_id": call["id"], "name": fn["name"], "content": output_text}
                            )
                        # Putaran tool pada model reasoning biasanya diikuti reasoning
                        # panjang saat menyusun jawaban akhir → siapkan anggaran lebih.
                        if self._detect_reasoning(key, data, message):
                            token_budget = max(token_budget, REASONING_MIN_TOKENS)
                        break  # lanjut ke putaran tool berikutnya

                content = _extract_content(message.get("content")).strip()
                if content:
                    self._detect_reasoning(key, data, message)
                    return AIResult(
                        text=content,
                        provider=provider.name,
                        model=provider.model,
                        used_tools=bool(tool_names),
                        tool_names=tool_names,
                    )

                # Konten kosong: pada model reasoning, token bisa habis dipakai untuk
                # `reasoning_content` sebelum jawaban sempat ditulis. Ulangi dengan
                # anggaran token lebih besar (hingga MAX_TOKEN_CAP).
                if choice.get("finish_reason") == "length" and token_budget < MAX_TOKEN_CAP:
                    bumped = min(max(token_budget * 2, REASONING_MIN_TOKENS), MAX_TOKEN_CAP)
                    if bumped > token_budget:
                        token_budget = bumped
                        self._reasoning_models.add(key)
                        logger.info(
                            "Provider %s: jawaban kosong karena batas token (finish_reason=length); "
                            "mengulang dengan max_tokens=%d",
                            provider.name,
                            token_budget,
                        )
                        continue

                raise self._empty_content_error(choice, message)

        raise ProviderError("jawaban model kosong")

    async def _post(
        self,
        provider: ProviderConfig,
        payload: dict[str, Any],
        *,
        allow_tool_retry: bool = True,
    ) -> dict[str, Any]:
        key = (provider.name, provider.base_url, provider.model)
        url = f"{provider.base_url.rstrip('/')}/chat/completions"
        headers = {
            "Authorization": f"Bearer {provider.api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        if provider.name == "openrouter":
            headers["X-Title"] = "VPS Monitor Bot"
        try:
            response = await self._http_client().post(url, json=payload, headers=headers)
        except httpx.TimeoutException as exc:
            raise ProviderError("timeout") from exc
        except httpx.HTTPError as exc:
            raise ProviderError(f"koneksi gagal ({type(exc).__name__})") from exc

        had_tools = "tools" in payload
        if 200 <= response.status_code < 300:
            try:
                data = response.json()
            except ValueError as exc:
                raise ProviderError("respons bukan JSON") from exc
            if not isinstance(data, dict):
                raise ProviderError("format respons tidak dikenal")
            if had_tools:
                self._tools_ok[key] = True
            return data

        body_text = redact(response.text or "").strip().replace("\n", " ")[:300]
        if had_tools and allow_tool_retry and response.status_code in (400, 422):
            logger.info(
                "Provider %s menolak parameter tools (HTTP %s); mencoba ulang tanpa tools",
                provider.name,
                response.status_code,
            )
            self._tools_ok[key] = False
            stripped = {k: v for k, v in payload.items() if k not in ("tools", "tool_choice")}
            return await self._post(provider, stripped, allow_tool_retry=False)
        raise ProviderError(f"HTTP {response.status_code}: {body_text[:200]}")
