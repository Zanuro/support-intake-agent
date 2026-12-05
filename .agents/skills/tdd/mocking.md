# When to Mock

Mock at **system boundaries** only:
- External APIs (third-party services, LLMs, payment providers, email).
- Time/randomness.
- Hardware devices.
- File system (sometimes — usually a `tmp_path` is simpler and real).

**Don't mock**:
- Your own classes/modules.
- Internal collaborators.
- Anything you control.

## Designing for Mockability

### 1. Dependency Injection
Pass external dependencies in rather than creating them internally:

```python
# Easy to fake
def process_payment(order: Order, payments: PaymentGateway) -> Receipt:
    return payments.charge(order.total)

# Hard to fake
def process_payment(order: Order) -> Receipt:
    client = VendorClient(api_key="...")
    return client.charge(order.total)
```

### 2. Specific Interfaces (SDK style)
Create specific methods for external operations instead of one generic wrapper:

**GOOD**:
```python
class Users(Protocol):
    async def get(self, user_id: str) -> User: ...
    async def create(self, data: NewUser) -> User: ...
```

**BAD**:
```python
class Api(Protocol):
    async def request(self, url: str, method: str, body: dict[str, object]) -> dict[str, object]: ...
```

The specific approach means your fakes don't need conditional logic to return different data per call shape.

## Prefer Fakes over Mocks

When code sits behind a port, ship a **Fake adapter** next to the real one (a working in-memory stand-in, per Fowler's *Mocks Aren't Stubs*) and inject it through the constructor. Do not `unittest.mock.patch` your own modules.

- **Fake:** external services behind a port.
- **Real:** your domain logic, validators, repositories pointed at `tmp_path`.
- **Never mock:** your own services, repositories, or domain logic.
