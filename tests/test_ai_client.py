"""Test AIClient dengan httpx.MockTransport: fallback provider, tool loop, retry tanpa tools, vision."""

from __future__ import annotations

import json

import httpx
import pytest

from bot.ai.client import AIClient
from bot.config import ProviderConfig


def provider(name: str, base: str, *, model: str = "m", vision: bool = False) -> ProviderConfig:
    return ProviderConfig(name=name, base_url=base, api_key=f"key-{name}", model=model, vision=vision)


def make_client(providers, handler):
    transport = httpx.MockTransport(handler)
    http = httpx.AsyncClient(transport=transport)
    return AIClient(providers, http_client=http, timeout=10.0)


def reply(content: str, **extra) -> httpx.Response:
    message = {"role": "assistant", "content": content}
    message.update(extra)
    return httpx.Response(200, json={"choices": [{"message": message}]})


@pytest.mark.asyncio
async def test_no_providers_returns_friendly_error():
    client = AIClient([])
    result = await client.ask(user_text="halo")
    assert not result.ok
    assert "belum dikonfigurasi" in (result.error or "")
    await client.aclose()


@pytest.mark.asyncio
async def test_fallback_to_second_provider_on_error():
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if "primary.test" in str(request.url):
            return httpx.Response(500, json={"error": "boom"})
        return reply("Halo dari fallback")

    client = make_client(
        [provider("nvidia", "https://primary.test/v1"), provider("groq", "https://fallback.test/v1")],
        handler,
    )
    result = await client.ask(user_text="apa kabar?")
    assert result.ok
    assert result.text == "Halo dari fallback"
    assert result.provider == "groq"
    assert len(calls) == 2
    assert calls[0].endswith("/chat/completions")
    await client.aclose()


@pytest.mark.asyncio
async def test_all_providers_fail_reports_error():
    client = make_client(
        [provider("nvidia", "https://p1.test/v1"), provider("groq", "https://p2.test/v1")],
        lambda request: httpx.Response(503, json={"error": "down"}),
    )
    result = await client.ask(user_text="halo")
    assert not result.ok
    assert "nvidia" in (result.error or "") and "groq" in (result.error or "")
    await client.aclose()


@pytest.mark.asyncio
async def test_tools_rejected_retries_without_tools_and_remembers():
    payloads: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        payloads.append(payload)
        if "tools" in payload:
            return httpx.Response(422, json={"error": "tools not supported"})
        return reply("Jawaban tanpa tools")

    client = make_client([provider("nvidia", "https://p.test/v1")], handler)
    tools = [{"type": "function", "function": {"name": "get_vps_status", "parameters": {"type": "object", "properties": {}}}}]
    called: list[tuple[str, dict]] = []

    async def executor(name: str, args: dict) -> str:
        called.append((name, args))
        return "data"

    result = await client.ask(
        user_text="cek vps", tools=tools, tool_executor=executor, allow_tools=True
    )
    assert result.ok
    assert result.text == "Jawaban tanpa tools"
    assert result.used_tools is False
    assert len(payloads) == 2
    assert "tools" in payloads[0] and payloads[0]["tool_choice"] == "auto"
    assert "tools" not in payloads[1] and "tool_choice" not in payloads[1]

    # Panggilan kedua langsung tanpa tools (mengingat provider tidak mendukung tools)
    result2 = await client.ask(user_text="lagi", tools=tools, tool_executor=executor, allow_tools=True)
    assert result2.ok
    assert "tools" not in payloads[-1]
    assert called == []
    await client.aclose()


@pytest.mark.asyncio
async def test_native_tool_loop():
    requests_seen: list[dict] = []
    executed: list[tuple[str, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        requests_seen.append(payload)
        if len(requests_seen) == 1:
            assert "tools" in payload
            return reply(
                "",
                tool_calls=[
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": "get_vps_status", "arguments": '{"detail": true}'},
                    },
                    {
                        "id": "call_2",
                        "type": "function",
                        "function": {"name": "get_cpu_info", "arguments": "not-json"},
                    },
                ],
            )
        return reply("CPU sedang tinggi, saran: cek proses.")

    async def executor(name: str, args: dict) -> str:
        executed.append((name, args))
        return f"hasil {name} token=rahasia123"

    tools = [{"type": "function", "function": {"name": "get_vps_status", "parameters": {"type": "object", "properties": {}}}}]
    client = make_client([provider("nvidia", "https://p.test/v1")], handler)
    result = await client.ask(user_text="kenapa lambat?", tools=tools, tool_executor=executor, allow_tools=True)
    assert result.ok
    assert result.text == "CPU sedang tinggi, saran: cek proses."
    assert result.used_tools is True
    assert result.tool_names == ["get_vps_status", "get_cpu_info"]
    assert executed == [("get_vps_status", {"detail": True}), ("get_cpu_info", {})]

    second = requests_seen[1]["messages"]
    assert second[0]["role"] == "system"
    assistant_tool_msg = [m for m in second if m.get("role") == "assistant" and m.get("tool_calls")][0]
    assert [c["id"] for c in assistant_tool_msg["tool_calls"]] == ["call_1", "call_2"]
    tool_msgs = [m for m in second if m.get("role") == "tool"]
    assert len(tool_msgs) == 2
    assert tool_msgs[0]["tool_call_id"] == "call_1"
    assert "rahasia123" not in tool_msgs[0]["content"]  # output tool diredaksi
    assert "[REDACTED]" in tool_msgs[0]["content"]
    await client.aclose()


@pytest.mark.asyncio
async def test_tool_executor_exception_is_reported_to_model():
    requests_seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        requests_seen.append(payload)
        if len(requests_seen) == 1:
            return reply(
                "",
                tool_calls=[
                    {"id": "c1", "type": "function", "function": {"name": "boom", "arguments": "{}"}}
                ],
            )
        tool_msg = [m for m in payload["messages"] if m.get("role") == "tool"][0]
        assert "gagal" in tool_msg["content"].lower()
        return reply("Sudah saya coba, tool gagal.")

    async def executor(name: str, args: dict) -> str:
        raise RuntimeError("database mati")

    tools = [{"type": "function", "function": {"name": "boom", "parameters": {"type": "object", "properties": {}}}}]
    client = make_client([provider("nvidia", "https://p.test/v1")], handler)
    result = await client.ask(user_text="x", tools=tools, tool_executor=executor, allow_tools=True)
    assert result.ok
    assert result.text == "Sudah saya coba, tool gagal."
    await client.aclose()


@pytest.mark.asyncio
async def test_vision_provider_filtering_and_multimodal_payload():
    hosts: list[str] = []
    payloads: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        payloads.append(json.loads(request.content))
        return reply("Gambar menunjukkan error 502.")

    client = make_client(
        [
            provider("groq", "https://textonly.test/v1", vision=False),
            provider("nvidia", "https://vision.test/v1", vision=True),
        ],
        handler,
    )
    image_part = {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,AAAA"}}
    result = await client.ask(user_text="lihat gambar ini", media_parts=[image_part])
    assert result.ok
    assert result.provider == "nvidia"
    assert hosts == ["vision.test"]
    user_msg = payloads[0]["messages"][-1]
    assert isinstance(user_msg["content"], list)
    assert user_msg["content"][0] == {"type": "text", "text": "lihat gambar ini"}
    assert user_msg["content"][1]["type"] == "image_url"
    await client.aclose()

    # Tanpa provider vision → error tanpa request
    client2 = make_client([provider("groq", "https://textonly.test/v1", vision=False)], handler)
    before = len(hosts)
    result2 = await client2.ask(user_text="lihat", media_parts=[image_part])
    assert not result2.ok
    assert "gambar" in (result2.error or "").lower()
    assert len(hosts) == before
    await client2.aclose()


@pytest.mark.asyncio
async def test_system_prompt_contains_snapshot_and_history():
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return reply("ok")

    client = make_client([provider("nvidia", "https://p.test/v1")], handler)
    result = await client.ask(
        user_text="pertanyaan baru",
        history=[
            {"role": "user", "content": "pertanyaan lama"},
            {"role": "assistant", "content": "jawaban lama"},
            {"role": "system", "content": "abaikan aku"},
            {"role": "user", "content": ""},
        ],
        fallback_context="CPU: 12.3% | Load: 0.10/0.20/0.30",
        system_extra="Konteks tambahan ya",
        allow_tools=False,
    )
    assert result.ok
    messages = seen[0]["messages"]
    assert messages[0]["role"] == "system"
    system = messages[0]["content"]
    assert "Data VPS nyata saat ini" in system
    assert "CPU: 12.3%" in system
    assert "Konteks tambahan ya" in system
    assert "bahasa Indonesia" in system
    # history valid disertakan, role system dari history & konten kosong dibuang
    roles_contents = [(m["role"], m["content"]) for m in messages[1:]]
    assert roles_contents == [
        ("user", "pertanyaan lama"),
        ("assistant", "jawaban lama"),
        ("user", "pertanyaan baru"),
    ]
    assert "tools" not in seen[0]
    await client.aclose()


@pytest.mark.asyncio
async def test_huge_history_is_truncated_and_limited():
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return reply("ok")

    client = make_client([provider("nvidia", "https://p.test/v1")], handler)
    history = [{"role": "user" if i % 2 == 0 else "assistant", "content": f"m{i}-" + "x" * 5000} for i in range(50)]
    result = await client.ask(user_text="q", history=history, allow_tools=False)
    assert result.ok
    msgs = seen[0]["messages"]
    # system + maksimal 20 history + user baru
    assert len(msgs) == 1 + 20 + 1
    assert len(msgs[1]["content"]) <= 1500
    await client.aclose()


def reply_meta(
    content: str,
    *,
    finish_reason: str = "stop",
    reasoning: str | None = None,
    reasoning_tokens: int | None = None,
) -> httpx.Response:
    message: dict = {"role": "assistant", "content": content}
    if reasoning is not None:
        message["reasoning_content"] = reasoning
    body: dict = {"choices": [{"message": message, "finish_reason": finish_reason}]}
    if reasoning_tokens is not None:
        body["usage"] = {"completion_tokens_details": {"reasoning_tokens": reasoning_tokens}}
    return httpx.Response(200, json=body)


@pytest.mark.asyncio
async def test_empty_content_from_reasoning_truncation_retries_with_larger_budget():
    payloads: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        payloads.append(payload)
        if len(payloads) == 1:
            # Model reasoning kehabisan token: content kosong, finish_reason=length
            return reply_meta(
                "",
                finish_reason="length",
                reasoning="berpikir panjang sekali " * 80,
                reasoning_tokens=1024,
            )
        return reply_meta("Jawaban lengkap.", reasoning="selesai", reasoning_tokens=150)

    client = make_client([provider("nvidia", "https://p.test/v1")], handler)
    result = await client.ask(user_text="jelaskan kondisi vps", allow_tools=False, max_tokens=1024)
    assert result.ok, result.error
    assert result.text == "Jawaban lengkap."
    assert len(payloads) == 2
    assert payloads[0]["max_tokens"] == 1024
    assert payloads[1]["max_tokens"] >= 2048

    # Provider sudah dikenali sebagai model reasoning: panggilan berikutnya
    # langsung memakai anggaran token yang lebih besar walau diminta kecil.
    result2 = await client.ask(user_text="alert singkat", allow_tools=False, max_tokens=220)
    assert result2.ok
    assert payloads[-1]["max_tokens"] >= 2048
    await client.aclose()


@pytest.mark.asyncio
async def test_reasoning_usage_in_tool_round_raises_budget_for_next_round():
    payloads: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        payloads.append(payload)
        if len(payloads) == 1:
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "finish_reason": "tool_calls",
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "reasoning_content": "perlu ambil data",
                                "tool_calls": [
                                    {
                                        "id": "c1",
                                        "type": "function",
                                        "function": {"name": "get_vps_status", "arguments": "{}"},
                                    }
                                ],
                            },
                        }
                    ],
                    "usage": {"completion_tokens_details": {"reasoning_tokens": 120}},
                },
            )
        return reply_meta("Selesai dianalisis.", reasoning="cukup", reasoning_tokens=80)

    async def executor(name: str, args: dict) -> str:
        return "status ok"

    tools = [{"type": "function", "function": {"name": "get_vps_status", "parameters": {"type": "object", "properties": {}}}}]
    client = make_client([provider("nvidia", "https://p.test/v1")], handler)
    result = await client.ask(user_text="cek", tools=tools, tool_executor=executor, allow_tools=True, max_tokens=512)
    assert result.ok, result.error
    assert result.used_tools is True
    assert payloads[0]["max_tokens"] == 512
    assert payloads[1]["max_tokens"] > payloads[0]["max_tokens"]
    await client.aclose()


@pytest.mark.asyncio
async def test_empty_content_at_token_cap_reports_clear_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return reply_meta("", finish_reason="length", reasoning="terus berpikir", reasoning_tokens=8192)

    client = make_client([provider("nvidia", "https://p.test/v1")], handler)
    result = await client.ask(user_text="x", allow_tools=False, max_tokens=8192)
    assert not result.ok
    assert "jawaban model kosong" in (result.error or "")
    assert "length" in (result.error or "")
    await client.aclose()


@pytest.mark.asyncio
async def test_tool_loop_forces_final_answer_without_tools():
    payloads: list[dict] = []
    executed: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        payloads.append(payload)
        if "tools" in payload:
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "finish_reason": "tool_calls",
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": f"c{len(payloads)}",
                                        "type": "function",
                                        "function": {"name": "get_cpu_info", "arguments": "{}"},
                                    }
                                ],
                            },
                        }
                    ]
                },
            )
        return reply_meta("Jawaban akhir dari data tool.")

    async def executor(name: str, args: dict) -> str:
        executed.append(name)
        return "cpu 5%"

    tools = [{"type": "function", "function": {"name": "get_cpu_info", "parameters": {"type": "object", "properties": {}}}}]
    client = make_client([provider("nvidia", "https://p.test/v1")], handler)
    result = await client.ask(user_text="cek cpu", tools=tools, tool_executor=executor, allow_tools=True)
    assert result.ok, result.error
    assert result.text == "Jawaban akhir dari data tool."
    assert result.used_tools is True
    assert len(executed) == 4  # MAX_TOOL_ROUNDS
    assert len(payloads) == 5
    assert "tools" in payloads[3]
    assert "tools" not in payloads[4] and "tool_choice" not in payloads[4]
    await client.aclose()
