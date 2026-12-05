# Clean Code Guide

## Naming
- **Intent-revealing names.** `get_active_orders()` not `get_data()`. `is_authenticated` not `flag`.
- **No vague suffixes:** avoid Manager, Handler, Processor, Helper, Utils, Data, Info.
- **Domain language:** use the vocabulary the PRD defines for the domain, consistently, in code, tests, and docs.
- **Booleans read as questions:** `is_active`, `has_permission`, `can_retry`.
- **Functions are verbs**, classes are nouns, constants are `SCREAMING_SNAKE`.

## Deep Module Design (Ousterhout + KISS)
A good module has a **simple interface** hiding **powerful functionality**. Prefer deep modules over many shallow ones. Depth guidance has one home — `.agents/skills/python-design-patterns/SKILL.md` § *Deep modules* (definition, worked example, depth check). Not redocumented here.

- **YAGNI.** Only what the current task requires. No speculative configurability or premature abstraction.
- **KISS.** Simple > Clever. If you need a comment to explain *what* (not *why*), the code is too clever.

## Information Hiding
- **Slices hide internals.** Other slices interact only via public schemas and function signatures. Never import internal helpers from another slice.
- **No pass-through functions.** If a function just calls another function with the same args, remove the middleman.
- **No information leakage.** If two modules both know about a file format, serialization detail, or external API shape — one of them shouldn't.

```python
# BAD — leaks implementation across slices
from billing.adapters import StripePaymentGateway  # another slice's internal!

# GOOD — public surfaces only
from billing import PaymentGateway, Invoice
```

## Composition over runtime mutation

Swappable behavior (LLM provider, speech vendor, storage backend, external API client) uses **Protocol + constructor injection** — see `.agents/skills/python-design-patterns/SKILL.md` § *Composition over inheritance* and `.agents/docs/external-service-di-pattern.md`. Not redocumented here.

**Banned in `src/`:**
- `sys.modules[X] = Y` — rebinds a name on every importer after the fact.
- `setattr(module, "Name", Y)` — same problem, friendlier syntax.
- Module-level toggles like `if FLAG: Adapter = MockAdapter`.
- `install_*` patch functions that mutate already-imported modules.

**Why they break the structure:**
- *Import-order fragility.* The binding only wins if the patch runs before any importer reads the name. Reorder two imports and behavior silently flips.
- *Spooky action at a distance.* A reader of `from x.adapter import VendorAdapter` has no signal that, at runtime, that name resolves to a mock.
- *Silent coverage gaps.* Any call site that reaches for the underlying library directly bypasses the swap.
- *Type-check holes.* `ty check` can't verify the mock implements the full surface; missing methods blow up at runtime.

**When runtime patching IS legitimate.** Tests only, against third-party code, via `pytest.monkeypatch` or `unittest.mock.patch` — scoped to a single test and torn down automatically. Prefer injecting a Fake.

## Error Handling
- **Never bare `except:` or `except Exception: pass`.** Always log or handle specifically.
- **Context in errors:** what operation failed, with what inputs.
- **Wrap third-party exceptions at the boundary.** Don't leak library errors into business logic.
- **Return empty collections, not None**, for "no results" cases. None creates null-check chains.
- **Log at the boundary** (entry point / adapter), not deep inside business logic.

## Security Basics
- Never log secrets, tokens, API keys, or PII.
- Validate all external input at the boundary with Pydantic — user input and vendor/LLM responses alike.
- Parameterized queries only — never string-format SQL (if a database is introduced).
- Environment variables for secrets — never hardcoded.

## Collection operations — no manual for-loops

Never write a for-loop to filter, map, group, or accumulate when a stdlib tool exists.

```python
# BAD
result = []
for user in users:
    if user.is_active:
        result.append(user.name)

# GOOD
active_names = [u.name for u in users if u.is_active]

# Grouping
from collections import defaultdict
by_status = defaultdict(list)
for item in items:
    by_status[item.status].append(item)

# First match
match = next((u for u in users if u.email == target), None)

# Any/all
has_admin = any(u.role == "admin" for u in users)
all_verified = all(u.is_verified for u in users)

# Flattening
all_items = [item for order in orders for item in order.items]
```

Do NOT add pydash, toolz, funcy — string-based accessors are invisible to type checkers. Comprehensions and stdlib are type-safe, faster, and idiomatic.

## Constants and magic values

```python
# BAD
if retry_count > 3:
    ...
cache.set(key, value, ttl=86400)

# GOOD
MAX_RETRIES = 3
ONE_DAY_SECONDS = 86400
```

Where to put constants:
- Module-local: top of file. Most common.
- Slice-wide: `<slice>/constants.py` if shared across modules of the same slice.
- App-wide: tunables belong in the settings object (env-overridable), not a constants module.

When NOT to extract: `0`, `1`, `-1` in obvious indexing. `""` for empty checks. Boolean defaults. Test data.

## Early returns over deep nesting

```python
# BAD — pyramid of doom
def process(msg, user):
    if msg:
        if user.is_active:
            if msg.content:
                return save(msg)
            else:
                raise EmptyMessage
        else:
            raise InactiveUser
    else:
        raise InvalidMessage

# GOOD — guard clauses
def process(msg: Message, user: User) -> Message:
    if not msg:
        raise InvalidMessage
    if not user.is_active:
        raise InactiveUser
    if not msg.content:
        raise EmptyMessage
    return save(msg)
```

## Enums over string literals for finite sets

```python
# For closed sets — StrEnum (serializes to string for Pydantic/JSON)
from enum import StrEnum

class Priority(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"

# For simpler cases — Literal
from typing import Literal
Role = Literal["user", "assistant", "system"]
```

## Pydantic as documentation

Every boundary (entry-point input/output, use-case input/output, vendor responses, persisted data) gets a Pydantic model. The model IS the documentation.

```python
# BAD
def create_order(data: dict) -> dict: ...

# GOOD
class CreateOrderRequest(BaseModel):
    customer_email: EmailStr
    note: str = Field("", max_length=500)
    priority: Priority

async def create_order(req: CreateOrderRequest) -> Order: ...
```

## Function size

The heuristic (~30 lines, split by responsibility, depth counterweight) lives in `.agents/skills/python-design-patterns/SKILL.md` § *Function size* — single home, not repeated here.

## Async discipline

`async def` = every I/O call inside MUST be awaited with an async library. A blocking call inside `async def` freezes the entire event loop — every concurrent task stalls (and in a real-time audio loop, the audio stutters).

| Your function does... | Use |
|---|---|
| `await` calls (httpx, async SDK clients, aiofiles) | `async def` |
| Pure computation, no I/O | either; keep it sync if nothing awaits |
| Mix of async + one unavoidable blocking call | `async def` + `await asyncio.to_thread(blocking_call)` |

Never use sync equivalents inside async functions:
- HTTP: `httpx.AsyncClient` / the vendor's async client — never `requests`
- Sleep: `asyncio.sleep()` — never `time.sleep()`
- Subprocess: `asyncio.create_subprocess_exec` — never `subprocess.run`
- Large file I/O / audio device reads: `asyncio.to_thread` (or an async library)

Async all the way down: if the entry point is async, the use case and adapters are async too.

```python
# CATASTROPHIC — blocks the event loop
async def fetch_status() -> Status:
    resp = requests.get("https://api.example.com/status")  # BLOCKS EVERYTHING

# CORRECT
async def fetch_status(client: httpx.AsyncClient) -> Status:
    resp = await client.get("https://api.example.com/status")
    return Status.model_validate(resp.json())

# ESCAPE HATCH — when you must call blocking code
result = await asyncio.to_thread(blocking_library_call)
```
