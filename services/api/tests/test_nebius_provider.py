import asyncio
import json

import httpx
import pytest

from patchpilot_api.config import Settings
from patchpilot_api.context.service import ContextBundle
from patchpilot_api.providers.interface import (
    ProviderCallCancelledError,
    ProviderUnavailableError,
)
from patchpilot_api.providers.nebius import NebiusProvider
from patchpilot_api.providers.schemas import AnalystInput, InspectorOutput

MODEL_ID = "catalog-model-id"


def settings(**overrides: object) -> Settings:
    return Settings(
        ai_provider="nebius",
        nebius_base_url="https://nebius.test/v1",
        nebius_api_key="test-only-secret",
        nebius_model=MODEL_ID,
        **overrides,
    )


def analyst_input() -> AnalystInput:
    return AnalystInput(
        context=ContextBundle(
            trust_notice="Untrusted repository data.",
            issue_text="An example fails.",
            stack_trace="",
            test_name="",
            reproduction_steps="",
            files=[],
            truncated=False,
            total_bytes=0,
        ),
        inspector=InspectorOutput(
            bug_category="unclassified",
            affected_files=[],
            severity="unassessed",
            provider="deterministic_inspector",
            is_mock=False,
            disclaimer=None,
        ),
    )


def completion_response(content: str) -> dict[str, object]:
    return {
        "choices": [{"message": {"content": content}}],
        "usage": {"prompt_tokens": 23, "completion_tokens": 11},
    }


def valid_analyst_response() -> str:
    return json.dumps(
        {
            "summary": "The input is not normalized.",
            "root_cause_hypothesis": "An empty value reaches an unchecked branch.",
            "assumptions": [],
            "unknowns": [],
            "confidence": "medium",
            "evidence_references": [],
        }
    )


def test_nebius_discovers_model_and_returns_validated_non_mock_output() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": MODEL_ID}]})
        return httpx.Response(200, json=completion_response(valid_analyst_response()))

    async def run() -> None:
        client = httpx.AsyncClient(
            base_url="https://nebius.test/v1/",
            transport=httpx.MockTransport(handler),
        )
        provider = NebiusProvider(settings(), client=client)
        try:
            models = await provider.list_models()
            result = await provider.diagnose(analyst_input())
            assert models == [MODEL_ID]
            assert result.provider == "nebius"
            assert result.model == MODEL_ID
            assert result.is_mock is False
            assert result.disclaimer is None
            assert result.request_attempts[0].input_tokens == 23
            assert result.request_attempts[0].output_tokens == 11
            assert result.request_attempts[0].request_status == "succeeded"
            assert "request_attempts" not in result.model_dump(mode="json")
        finally:
            await client.aclose()

    asyncio.run(run())

    assert [request.url.path for request in requests] == [
        "/v1/models",
        "/v1/chat/completions",
    ]
    assert all(
        request.headers["authorization"] == "Bearer test-only-secret" for request in requests
    )
    completion = json.loads(requests[1].content)
    assert completion["model"] == MODEL_ID
    assert completion["max_tokens"] == 4096
    assert completion["response_format"] == {"type": "json_object"}


@pytest.mark.parametrize(
    "base_url",
    [
        "http://api.studio.nebius.ai/v1",
        "https://user:password@api.studio.nebius.ai/v1",
        "https://api.studio.nebius.ai/v1?region=test",
        "https://api.studio.nebius.ai/v1#fragment",
    ],
)
def test_nebius_rejects_invalid_base_urls(base_url: str) -> None:
    with pytest.raises(ValueError, match="NEBIUS_BASE_URL"):
        NebiusProvider(
            Settings(
                ai_provider="nebius",
                nebius_base_url=base_url,
                nebius_api_key="test",
                nebius_model=MODEL_ID,
            )
        )


def test_nebius_rejects_model_not_returned_by_provider_catalog() -> None:
    requested_paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested_paths.append(request.url.path)
        return httpx.Response(200, json={"data": [{"id": "other-model"}]})

    async def run() -> None:
        client = httpx.AsyncClient(
            base_url="https://nebius.test/v1/",
            transport=httpx.MockTransport(handler),
        )
        provider = NebiusProvider(settings(), client=client)
        try:
            with pytest.raises(ProviderUnavailableError) as error:
                await provider.diagnose(analyst_input())
            assert error.value.error_code == "provider_model_not_available"
        finally:
            await client.aclose()

    asyncio.run(run())

    assert requested_paths == ["/v1/models"]


def test_nebius_retries_server_errors_within_configured_limit(monkeypatch) -> None:
    completion_requests = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal completion_requests
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": MODEL_ID}]})
        completion_requests += 1
        if completion_requests == 1:
            return httpx.Response(503, text="provider detail must not escape")
        return httpx.Response(200, json=completion_response(valid_analyst_response()))

    async def run() -> None:
        client = httpx.AsyncClient(
            base_url="https://nebius.test/v1/",
            transport=httpx.MockTransport(handler),
        )
        provider = NebiusProvider(settings(ai_max_retries=1), client=client)

        async def no_wait(_: int) -> None:
            return None

        monkeypatch.setattr(provider, "_retry_delay", no_wait)
        try:
            result = await provider.diagnose(analyst_input())
            assert [item.request_status for item in result.request_attempts] == [
                "retryable_error",
                "succeeded",
            ]
        finally:
            await client.aclose()

    asyncio.run(run())

    assert completion_requests == 2


@pytest.mark.parametrize(
    ("content", "expected_code"),
    [
        ("{not-json", "provider_schema_invalid"),
        ('{"summary":"missing required fields"}', "provider_schema_invalid"),
    ],
)
def test_nebius_rejects_malformed_or_schema_invalid_content(
    content: str,
    expected_code: str,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": MODEL_ID}]})
        return httpx.Response(200, json=completion_response(content))

    async def run() -> None:
        client = httpx.AsyncClient(
            base_url="https://nebius.test/v1/",
            transport=httpx.MockTransport(handler),
        )
        provider = NebiusProvider(settings(), client=client)
        try:
            with pytest.raises(ProviderUnavailableError) as error:
                await provider.diagnose(analyst_input())
            assert error.value.error_code == expected_code
            assert error.value.request_attempts[0].request_status == "invalid_response"
            assert error.value.request_attempts[0].input_tokens == 23
        finally:
            await client.aclose()

    asyncio.run(run())


def test_nebius_retries_timeouts_and_returns_safe_error() -> None:
    completion_requests = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal completion_requests
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": MODEL_ID}]})
        completion_requests += 1
        raise httpx.ReadTimeout("private transport detail", request=request)

    async def run() -> None:
        client = httpx.AsyncClient(
            base_url="https://nebius.test/v1/",
            transport=httpx.MockTransport(handler),
        )
        provider = NebiusProvider(settings(ai_max_retries=2), client=client)

        async def no_wait(_: int) -> None:
            return None

        provider._retry_delay = no_wait
        try:
            with pytest.raises(ProviderUnavailableError) as error:
                await provider.diagnose(analyst_input())
            assert error.value.error_code == "provider_timeout"
            assert [item.request_status for item in error.value.request_attempts] == [
                "timed_out",
                "timed_out",
                "timed_out",
            ]
            assert "private transport detail" not in str(error.value)
        finally:
            await client.aclose()

    asyncio.run(run())

    assert completion_requests == 3


def test_nebius_retries_rate_limits_with_safe_error_codes(monkeypatch) -> None:
    completion_requests = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal completion_requests
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": MODEL_ID}]})
        completion_requests += 1
        return httpx.Response(429, text="private rate-limit detail")

    async def run() -> None:
        client = httpx.AsyncClient(
            base_url="https://nebius.test/v1/",
            transport=httpx.MockTransport(handler),
        )
        provider = NebiusProvider(settings(ai_max_retries=1), client=client)

        async def no_wait(_: int) -> None:
            return None

        monkeypatch.setattr(provider, "_retry_delay", no_wait)
        try:
            with pytest.raises(ProviderUnavailableError) as error:
                await provider.diagnose(analyst_input())
            assert error.value.error_code == "provider_rate_limited"
            assert [item.request_status for item in error.value.request_attempts] == [
                "retryable_error",
                "retryable_error",
            ]
            assert "private rate-limit detail" not in str(error.value)
        finally:
            await client.aclose()

    asyncio.run(run())

    assert completion_requests == 2


def test_nebius_rejects_malformed_choice_envelope_without_attribute_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": MODEL_ID}]})
        return httpx.Response(200, json={"choices": [None]})

    async def run() -> None:
        client = httpx.AsyncClient(
            base_url="https://nebius.test/v1/",
            transport=httpx.MockTransport(handler),
        )
        provider = NebiusProvider(settings(), client=client)
        try:
            with pytest.raises(ProviderUnavailableError) as error:
                await provider.diagnose(analyst_input())
            assert error.value.error_code == "provider_schema_invalid"
        finally:
            await client.aclose()

    asyncio.run(run())


def test_nebius_does_not_retry_authentication_errors() -> None:
    completion_requests = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal completion_requests
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": MODEL_ID}]})
        completion_requests += 1
        return httpx.Response(401, text="credential detail")

    async def run() -> None:
        client = httpx.AsyncClient(
            base_url="https://nebius.test/v1/",
            transport=httpx.MockTransport(handler),
        )
        provider = NebiusProvider(settings(ai_max_retries=2), client=client)
        try:
            with pytest.raises(ProviderUnavailableError) as error:
                await provider.diagnose(analyst_input())
            assert error.value.error_code == "provider_auth_failed"
            assert error.value.request_attempts[0].request_status == "failed"
        finally:
            await client.aclose()

    asyncio.run(run())

    assert completion_requests == 1


def test_nebius_propagates_cancellation_with_request_metadata() -> None:
    async def run() -> None:
        client = httpx.AsyncClient(
            base_url="https://nebius.test/v1/",
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, json={"data": [{"id": MODEL_ID}]})
            ),
        )
        provider = NebiusProvider(settings(), client=client)

        async def cancel_request(*args: object, **kwargs: object) -> httpx.Response:
            raise asyncio.CancelledError

        client.request = cancel_request  # type: ignore[method-assign]
        try:
            with pytest.raises(ProviderCallCancelledError) as error:
                await provider._request_json(
                    "POST",
                    "chat/completions",
                    payload={},
                    model=MODEL_ID,
                )
            assert error.value.request_attempts[0].request_status == "cancelled"
        finally:
            await client.aclose()

    asyncio.run(run())
