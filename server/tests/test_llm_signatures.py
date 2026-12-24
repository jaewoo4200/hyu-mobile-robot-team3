"""실제 Anthropic 어댑터의 함수 인자가 mock 과 같아야 한다.
(2026-11-10 실기기: AnthropicLLM.parse_choice 에 age_band 가 빠져 실제 키로만 깨지는 버그가 있었다 — mock 테스트로는 안 보였음)"""
import inspect

from app.llm import AnthropicLLM, MockLLM


def test_anthropic_methods_match_mock_signatures():
    for name, fn in inspect.getmembers(MockLLM, inspect.iscoroutinefunction):
        if name.startswith("_"):
            continue
        other = getattr(AnthropicLLM, name)
        assert list(inspect.signature(fn).parameters) == list(inspect.signature(other).parameters), name
