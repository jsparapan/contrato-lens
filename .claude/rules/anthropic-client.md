---
paths:
  - "src/contrato_lens/llm/anthropic_client.py"
  - "tests/test_anthropic_client.py"
---

# Anthropic adapter rules

- Do not send `temperature`, `budget_tokens`, disabled thinking, forced `tool_choice` or assistant prefill: all return 400.
- Pass assistant `content` back unchanged, thinking blocks included.
- Batches reject `fallbacks` and `stream`.
- Do not add retry loops around transport errors: the SDK already retries.
- Test through `httpx2.MockTransport` and the real SDK, never by mocking SDK methods.
