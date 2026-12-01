"""The SQLite database's directory is created before connecting (task-12)."""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("sqlalchemy")

from sqlalchemy import text

from tradingagents.persistence import DatabasePathError, ensure_sqlite_parent_dir
from tradingagents.persistence.session import (
    create_engine_from_url,
    get_session_factory,
    reset_session_factory,
)


@pytest.fixture
def fresh_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An empty HOME with no database URL set, so the default path is used."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))  # what expanduser reads on Windows
    monkeypatch.delenv("ALPHADESK_DATABASE_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("ALPHADESK_OBJECT_STORE_DIR", raising=False)
    return home


@pytest.mark.unit
@pytest.mark.server
def test_create_app_under_fresh_home_creates_db_and_serves_health(fresh_home: Path):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from tradingagents.api.app import create_app

    app = create_app()
    db_file = fresh_home / ".tradingagents" / "alphadesk.db"
    assert db_file.is_file()
    with TestClient(app) as client:
        response = client.get("/health")
    assert response.status_code == 200
    app.state.alphadesk.session_factory.engine.dispose()


@pytest.mark.unit
@pytest.mark.server
def test_get_session_factory_under_fresh_home_creates_db(fresh_home: Path):
    reset_session_factory()
    try:
        factory = get_session_factory(create_schema=True)
        assert (fresh_home / ".tradingagents" / "alphadesk.db").is_file()
        with factory.session_scope() as session:
            assert session.execute(text("SELECT 1")).scalar() == 1
    finally:
        reset_session_factory()


@pytest.mark.unit
@pytest.mark.server
def test_create_engine_creates_missing_nested_directories(tmp_path: Path):
    db_file = tmp_path / "a" / "b" / "c" / "x.db"
    assert not (tmp_path / "a").exists()
    engine = create_engine_from_url(f"sqlite:///{db_file}")
    try:
        with engine.connect() as conn:
            assert conn.execute(text("SELECT 1")).scalar() == 1
    finally:
        engine.dispose()
    assert (tmp_path / "a" / "b" / "c").is_dir()
    assert db_file.is_file()


@pytest.mark.unit
@pytest.mark.server
def test_ensure_sqlite_parent_dir_returns_the_directory(tmp_path: Path):
    target = tmp_path / "nested" / "dir"
    assert ensure_sqlite_parent_dir(f"sqlite+pysqlite:///{target / 'x.db'}") == target
    assert target.is_dir()


@pytest.mark.unit
@pytest.mark.server
def test_relative_path_resolves_against_cwd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.chdir(tmp_path)
    ensure_sqlite_parent_dir("sqlite:///rel/dir/x.db")
    assert (tmp_path / "rel" / "dir").is_dir()


@pytest.mark.unit
@pytest.mark.server
def test_tilde_in_url_is_not_expanded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.chdir(tmp_path)
    ensure_sqlite_parent_dir("sqlite:///~/sub/x.db")
    assert (tmp_path / "~" / "sub").is_dir()
    assert not (home / "sub").exists()


@pytest.mark.unit
@pytest.mark.server
@pytest.mark.parametrize(
    "url",
    [
        "sqlite://",
        "sqlite:///:memory:",
        "sqlite:///file:memdb/x.db?mode=memory&uri=true",
        "postgresql://u@h/db",
    ],
)
def test_ensure_sqlite_parent_dir_skips_non_file_urls(
    url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.chdir(tmp_path)
    assert ensure_sqlite_parent_dir(url) is None
    assert list(tmp_path.iterdir()) == []


@pytest.mark.unit
@pytest.mark.server
def test_uncreatable_parent_raises_database_path_error(tmp_path: Path):
    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory")
    parent = blocker / "sub"
    with pytest.raises(DatabasePathError) as excinfo:
        create_engine_from_url(f"sqlite:///{parent / 'x.db'}")
    message = str(excinfo.value)
    assert str(parent) in message
    assert "ALPHADESK_DATABASE_URL" in message
    assert isinstance(excinfo.value.__cause__, OSError)
    assert isinstance(excinfo.value, RuntimeError)
