from fastapi.testclient import TestClient

from app import main


def test_lifespan_starts_and_stops_runtime_boundaries(monkeypatch) -> None:
    assert main.app.router.on_startup == []
    assert main.app.router.on_shutdown == []

    events: list[str] = []
    monkeypatch.setattr(
        main,
        "start_action_dispatcher",
        lambda: events.append("startup"),
    )
    monkeypatch.setattr(
        main,
        "stop_action_dispatcher",
        lambda: events.append("shutdown"),
    )

    with TestClient(main.app) as client:
        assert events == ["startup"]
        assert client.get("/health").status_code == 200

    assert events == ["startup", "shutdown"]
