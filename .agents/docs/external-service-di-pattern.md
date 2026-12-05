# External-Service DI Pattern

The recommended shape for any slice that wraps something outside the process — an LLM, speech-to-text, text-to-speech, embeddings, a payment or email provider, a third-party API. Whether a given PRD uses it, and where the files live, is an Architecture Decision Note in that PRD; this doc is the default to start from.

It is the positive form of the "composition over runtime mutation" rule (`.agents/docs/clean-code.md`): instead of patching modules to swap a vendor for a mock, the swap point is explicit in the source.

## Why

- **Visible dependency graph.** Explicit composition (Protocol + constructor injection + one factory) means a reader — human or agent — can see exactly which implementation runs.
- **One auditable switch.** Real-vs-fake selection lives in one factory function, not in `if settings.use_fake:` branches sprinkled through the code.
- **Hermetic tests by default.** The unit lane runs against Fakes with no network and no keys; the integration lane exercises the real adapter.
- **Swappable vendors.** Changing provider (or adding a second one) is a new adapter behind the same port; the domain doesn't change.

## Shape

```
<service>/
├── port.py      # Protocol — what the application needs. Application vocabulary,
│                # zero vendor imports.
├── adapter.py   # Real adapter — maps the vendor SDK onto the port. Owns timeouts,
│                # retries, vendor-error translation, response parsing/validation.
├── fake.py      # Fake adapter — deterministic working stand-in (canned or scripted
│                # responses). Not a behavior-verifying mock.
└── factory.py   # Picks real vs fake from settings. The ONLY place that branches
                 # on configuration to choose an adapter.
```

| File | Owns | Does NOT own |
|---|---|---|
| `port.py` | Protocol surface + its input/output models | Vendor types, retries, env flags |
| `adapter.py` | Vendor calls, timeouts, retries, error translation, parsing vendor output into port models | Real-vs-fake selection, business rules |
| `fake.py` | Canned + scripted responses for tests and offline runs | Real I/O |
| `factory.py` | Real-vs-fake selection from settings; building pooled clients once | Business behavior, vendor routing |

Small services may merge files (port at the top of the module that uses it, factory at the bottom of the adapter module). Several vendor adapters may implement one port; keep **one port per capability**.

## Worked example — an LLM port

```python
# llm/port.py
from typing import Protocol

from pydantic import BaseModel


class Message(BaseModel):
    role: str
    content: str


class Completion(BaseModel):
    text: str
    input_tokens: int
    output_tokens: int


class LLM(Protocol):
    async def complete(self, system: str, messages: list[Message]) -> Completion: ...
```

```python
# llm/adapter.py
class VendorLLM:
    def __init__(self, client: VendorAsyncClient, model: str, timeout_s: float) -> None:
        self._client = client
        self._model = model
        self._timeout_s = timeout_s

    async def complete(self, system: str, messages: list[Message]) -> Completion:
        try:
            raw = await self._client.create(
                model=self._model, system=system,
                messages=[m.model_dump() for m in messages], timeout=self._timeout_s,
            )
        except VendorError as exc:
            raise LLMUnavailableError(str(exc)) from exc  # translate at the boundary
        return Completion(text=raw.text, input_tokens=raw.usage.input, output_tokens=raw.usage.output)
```

```python
# llm/fake.py
class FakeLLM:
    """Returns scripted completions in order, then a default."""

    def __init__(self, scripted: list[str] | None = None) -> None:
        self._scripted = list(scripted or [])
        self.calls: list[list[Message]] = []  # optional: inspect inputs in tests

    async def complete(self, system: str, messages: list[Message]) -> Completion:
        self.calls.append(messages)
        text = self._scripted.pop(0) if self._scripted else "fake-completion"
        return Completion(text=text, input_tokens=0, output_tokens=0)
```

```python
# llm/factory.py
def make_llm(settings: Settings) -> LLM:
    if settings.use_fakes:
        return FakeLLM()
    client = VendorAsyncClient(api_key=settings.llm_api_key.get_secret_value())
    return VendorLLM(client, model=settings.llm_model, timeout_s=settings.llm_timeout_s)
```

```python
# a use case receives the port — never the adapter, never the settings
class Summarizer:
    def __init__(self, llm: LLM) -> None:
        self._llm = llm

# unit test — Fake by constructor, zero patching
async def test_summary_uses_model_output():
    summarizer = Summarizer(FakeLLM(scripted=['{"title": "Late delivery"}']))
    assert (await summarizer.summarize(transcript)).title == "Late delivery"
```

## Rules

1. **Consumers depend on the port**, receiving it through the constructor from their caller. They never construct adapters.
2. **Adapters are constructed only in factory functions (`make_*` / `get_*`) or tests.**
3. **Configuration-driven selection lives only in the factory.** No `if settings.use_fakes` anywhere else.
4. **Pooled clients are built once** (process lifetime) and reused; never per call.
5. **Ports are Protocols**, never ABCs; a port exists only when a Fake or second implementation consumes it.
6. **Translate vendor errors at the adapter boundary** into application exceptions; never leak SDK exception types into the domain.
7. **Validate vendor output in the adapter** into typed models; a malformed response becomes a typed error with a recovery path, never a half-parsed dict.

## Scriptable Fakes

Fakes take an optional script (list of responses, or a callable from input to output) through the constructor so each test sets up exactly the scenario it needs: happy path, malformed output, timeout (raise the application exception), slow response. Keep Fakes deterministic — no randomness, no wall clock.

## Testing lanes

- **Unit (`make test`)** — every consumer tested against the Fake.
- **Integration (`make test-integration`, `@pytest.mark.integration`)** — the real adapter against the real vendor: one happy path and one failure path per adapter. Skips cleanly when credentials are absent.

## LangGraph

If a PRD introduces LangGraph, nodes receive ports through the graph's typed runtime context rather than importing factories; the graph is built in a factory with the ports injected. See `.agents/skills/langgraph-fundamentals/SKILL.md`.
