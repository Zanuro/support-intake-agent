# Good and Bad Tests

## Good Tests
**Integration-style**: Test through real interfaces, not mocks of internal parts.

```python
# GOOD: Tests observable behavior
def test_user_can_checkout_with_valid_cart():
    cart = create_cart()
    cart.add(product)
    result = checkout(cart, payment_method)
    assert result.status == "confirmed"
```

**Characteristics**:
- Tests behavior users/callers care about.
- Uses public API only.
- Survives internal refactors.
- Describes WHAT, not HOW.

## Bad Tests
**Implementation-detail tests**: Coupled to internal structure.

```python
# BAD: asserts on an internal collaborator call instead of the outcome
def test_checkout_calls_payment_service():
    payment = Mock()
    checkout(cart, payment)
    payment.process.assert_called_once_with(cart.total)
```

```python
# BAD: verifies storage directly instead of through the interface
def test_create_user_saves_to_db():
    create_user({"name": "Alice"})
    user = db.query("SELECT * FROM users WHERE name = 'Alice'").first()
    assert user is not None
```

**BETTER (verify through the interface)**:
```python
def test_create_user_makes_user_retrievable():
    user = create_user({"name": "Alice"})
    assert get_user(user.id).name == "Alice"
```

**Red flags**:
- Mocking internal collaborators.
- Testing private methods.
- Asserting on call counts/order for internal logic.
- Asserting on exact wording of non-deterministic output (e.g. LLM prose).
- Test breaks when refactoring without behavior change.

## When storage-level assertions ARE appropriate
When the persisted format is itself a published contract (a file or table other systems read),
one contract test per format version may read the raw stored output and validate it against the
schema — you're testing the storage contract, not behavior.
