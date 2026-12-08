"""The page password (TASK-057): Vercel's Routing Middleware (`proxy.py` at the repo root) asks
every visitor for the password in the INTAKE_PAGE_PASSWORD environment variable. Only the health
check and the Vercel cron (which carries its own secret) pass without it."""

import base64
import importlib.util
from pathlib import Path

import pytest
from starlette.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
PASSWORD = "correct horse battery staple"
CONTINUES = "x-middleware-next"  # Vercel sends the request on to the page or the API


def _proxy_module():
    spec = importlib.util.spec_from_file_location("page_proxy", ROOT / "proxy.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _basic(user: str, password: str) -> dict[str, str]:
    token = base64.b64encode(f"{user}:{password}".encode()).decode()
    return {"Authorization": f"Basic {token}"}


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("INTAKE_PAGE_PASSWORD", PASSWORD)
    return TestClient(_proxy_module().proxy)


@pytest.mark.parametrize("path", ["/", "/index.html", "/app.js", "/stats.html", "/api/start"])
def test_without_the_password_every_page_and_api_path_asks_for_it(client: TestClient, path: str):
    response = client.get(path)

    assert response.status_code == 401
    assert response.headers["www-authenticate"].startswith('Basic realm="Nimbus Gear demo"')
    assert response.headers["cache-control"] == "no-store"
    assert CONTINUES not in response.headers


@pytest.mark.parametrize("user", ["", "anyone", "demo"])
def test_the_right_password_with_any_user_name_continues(client: TestClient, user: str):
    for path in ("/", "/app.js", "/api/turn"):
        response = client.post(path, headers=_basic(user, PASSWORD))

        assert response.status_code == 200
        assert response.headers[CONTINUES] == "1"


@pytest.mark.parametrize(
    "authorization",
    [
        _basic("demo", "wrong")["Authorization"],
        _basic("demo", PASSWORD + " ")["Authorization"],
        _basic("demo", PASSWORD[:-1])["Authorization"],
        f"Bearer {PASSWORD}",
        "Basic not-base64!!",
        "Basic " + base64.b64encode(PASSWORD.encode()).decode(),  # no "user:" part
        "Basic " + base64.b64encode(b"demo:\xff\xfe").decode(),  # not UTF-8
        "",
    ],
)
def test_a_wrong_or_malformed_password_is_refused(client: TestClient, authorization: str):
    response = client.get("/", headers={"Authorization": authorization})

    assert response.status_code == 401
    assert CONTINUES not in response.headers


@pytest.mark.parametrize("path", ["/api/health", "/api/ops/expire-events"])
def test_the_health_check_and_the_cron_pass_without_the_password(client: TestClient, path: str):
    response = client.get(path, headers={"Authorization": "Bearer cron-secret-not-real"})

    assert response.status_code == 200
    assert response.headers[CONTINUES] == "1"


@pytest.mark.parametrize(
    "path", ["/api/ops/other", "/api/health-check", "/api/healthz", "/api/ops/expire-events/x"]
)
def test_only_those_exact_paths_are_open(client: TestClient, path: str):
    assert client.get(path).status_code == 401


@pytest.mark.parametrize("value", [None, "", "   "])
def test_without_a_password_set_the_demo_is_closed_not_open(
    monkeypatch: pytest.MonkeyPatch, value: str | None
):
    if value is None:
        monkeypatch.delenv("INTAKE_PAGE_PASSWORD", raising=False)
    else:
        monkeypatch.setenv("INTAKE_PAGE_PASSWORD", value)
    client = TestClient(_proxy_module().proxy)

    response = client.get("/", headers=_basic("demo", value or ""))

    assert response.status_code == 503
    assert "INTAKE_PAGE_PASSWORD" in response.text
    assert CONTINUES not in response.headers
    assert client.get("/api/health").headers[CONTINUES] == "1"


def test_the_password_set_after_the_module_loads_is_used(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("INTAKE_PAGE_PASSWORD", raising=False)
    client = TestClient(_proxy_module().proxy)
    monkeypatch.setenv("INTAKE_PAGE_PASSWORD", PASSWORD)

    assert client.get("/", headers=_basic("", PASSWORD)).headers[CONTINUES] == "1"


def test_the_refusal_never_contains_the_password(client: TestClient):
    response = client.get("/", headers=_basic("demo", "wrong"))

    assert PASSWORD not in response.text
    assert PASSWORD not in str(response.headers)


def test_vercel_runs_the_middleware_with_only_its_own_dependency_group():
    """proxy.py runs with only the `vercel.proxy` group installed: it may import nothing from
    the app (intake_agent, fastapi, pydantic...), only the standard library and vercel.proxy."""
    import ast
    import sys
    import tomllib

    tree = ast.parse((ROOT / "proxy.py").read_text())
    imported = {
        (node.module or "") if isinstance(node, ast.ImportFrom) else alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import | ast.ImportFrom)
        for alias in node.names
    }
    roots = {name.split(".")[0] for name in imported}
    assert roots - {"__future__"} <= set(sys.stdlib_module_names) | {"vercel"}
    groups = tomllib.loads((ROOT / "pyproject.toml").read_text())["dependency-groups"]
    assert any(spec.startswith("vercel-proxy") for spec in groups["vercel.proxy"])
    vercel = __import__("json").loads((ROOT / "vercel.json").read_text())
    assert vercel["proxy"]["entrypoint"] == "proxy:proxy"


# TASK-068: the recorded demos are the brief's "URL to demo video". They are static files that
# spend no model quota, so the gallery opens without the password; the chat itself stays behind it.


@pytest.mark.parametrize(
    "path",
    [
        "/demo",
        "/demo/",
        "/demo/index.html",
        "/demo/nimbus-demo.mp4",
        "/demo/records/x.json",
        "/styles.css",
    ],
)
def test_the_demo_gallery_and_its_stylesheet_open_without_the_password(
    client: TestClient, path: str
):
    response = client.get(path)

    assert response.status_code == 200
    assert response.headers[CONTINUES] == "1"


@pytest.mark.parametrize(
    "path", ["/demos", "/demo.html", "/demo%2F..%2Fapi/start", "/demo/%2e%2e/api/start", "/app.js"]
)
def test_nothing_else_opens_through_the_demo_paths(client: TestClient, path: str):
    assert client.get(path).status_code == 401


def test_a_dot_dot_path_under_demo_is_not_open():
    module = _proxy_module()

    assert not module.is_open("/demo/../api/start")
    assert not module.is_open("/demo/./../index.html")
    assert module.is_open("/demo/web-walkthrough.mp4")
