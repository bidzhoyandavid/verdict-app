from typing import Any

import pytest
import uvicorn

from verdict import cli

pytestmark = pytest.mark.stage_0


def test_api_reload_runs_uvicorn_with_watcher_on_package(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: calls.append((app, kw)))

    cli.main(["api", "--host", "localhost", "--port", "8001", "--reload"])

    [(app, options)] = calls
    assert app == "verdict.main:create_app"
    assert options["reload"] is True
    assert options["factory"] is True
    assert options["reload_dirs"] == [str(cli.PACKAGE_DIR)]
    assert (options["host"], options["port"]) == ("localhost", 8001)
    # Логи — от приложения: uvicorn не должен ставить свой конфиг.
    assert options["log_config"] is None


def test_api_without_reload_serves_in_own_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    served: list[Any] = []
    monkeypatch.setattr(uvicorn, "run", lambda *a, **kw: pytest.fail("reload path used"))
    monkeypatch.setattr(cli, "_run", lambda main: served.append(main))

    cli.main(["api"])

    [serve] = served
    server = serve.__self__
    assert (server.config.host, server.config.port) == ("127.0.0.1", 8000)
    assert server.config.reload is False
