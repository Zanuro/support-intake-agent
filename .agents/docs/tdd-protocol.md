# TDD Protocol: RED -> GREEN -> REFACTOR

No production code without a failing test first. Code before test -> delete it, start over.

## RED
Write ONE failing test for the slice's public contract. Confirm failure is for the expected reason (missing function, wrong return), not a syntax/import error. Don't design tests around a planned implementation.

## GREEN
Simplest code to pass. Hardcode if needed. No speculative logic. Run the suite — zero regressions. TDD's scope ends at the unit level; for changes that touch runtime behaviour, persisted output, or external services, hand off to `.agents/docs/task-verification-playbook.md` for the runtime check.

## REFACTOR
Improve structure/naming only while green. Breaks tests -> revert immediately.

## Vertical, not horizontal
ONE test -> ONE implementation -> repeat. Never write all tests first.

## Test Levels

| Verifying | Type | Lane | When |
|---|---|---|---|
| Pure logic, validators, decisions | Unit | `make test` (`tests/unit/`) | Default — most behaviour lives here |
| A use case end to end with Fakes at the boundary | Unit (integration-style) | `make test` | Default for most slices |
| Real external service (vendor SDK, network) | Integration | `make test-integration` (`tests/integration/`, `@pytest.mark.integration`) | Sparingly: one happy path + one failure path per adapter |

## Tooling preferences

- Prefer real collaborators over doubles. Fake only at the system boundary (external services, clock, randomness, devices).
- `pytest` + fixtures. Name: `test_<behavior>.py`. `pytest.raises` for exceptions. Fixtures in the test file -> `conftest.py` only when shared by 3+ files. No `unittest.TestCase`.
- Async tests are plain `async def` (`asyncio_mode = "auto"`).
- Build test data with small helper functions or Pydantic model constructors in the test file; promote to a shared builder only at the third copy.
