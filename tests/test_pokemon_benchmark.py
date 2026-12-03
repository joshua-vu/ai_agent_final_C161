import json
from decimal import Decimal

import httpx
import pytest

from examples.llm.providers import ProviderError, SonnetProvider
from scripts.benchmark_pokemon import SonnetBudget


def test_sonnet_benchmark_caps_output_and_blocks_calls_locally_at_request_limit():
    requests = []

    def reply(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, json={
            "content": [{"type": "thinking", "thinking": "..."}, {"type": "text", "text": '{"action":"protect"}'}],
            "usage": {"input_tokens": 500, "output_tokens": 100},
        })

    with httpx.Client(transport=httpx.MockTransport(reply)) as http:
        budget = SonnetBudget(http, Decimal("0.05"), max_calls=1)
        provider = SonnetProvider("test", transport=httpx.MockTransport(budget.send))
        assert provider.complete_structured([], "action", {}) == {"action": "protect"}
        with pytest.raises(ProviderError, match="budget"):
            provider.complete_structured([], "action", {})

    assert len(requests) == 1
    assert requests[0]["max_tokens"] == 512
    assert requests[0]["output_config"]["effort"] == "low"
    assert budget.spent == 2_000
    assert budget.reserved == budget.unconfirmed == 0


def test_sonnet_benchmark_reserves_cost_before_sending():
    def unexpected_request(request):
        pytest.fail("The budget should block the request before sending it.")

    with httpx.Client(transport=httpx.MockTransport(unexpected_request)) as http:
        budget = SonnetBudget(http, Decimal("0.001"), max_calls=100)
        provider = SonnetProvider("test", transport=httpx.MockTransport(budget.send))
        with pytest.raises(ProviderError, match="budget"):
            provider.complete_structured([], "action", {})
        assert budget.calls == budget.spent == 0
