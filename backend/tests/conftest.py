import os

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app.config import Settings
from app.db import Base, make_engine
from app.main import create_app
from app.services.events import LocalEventBus

PASSWORD = "pw-test-123456"


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        _env_file=None,
        secret_key="x" * 40,
        admin_username="admin",
        admin_password=PASSWORD,
        database_url="sqlite://",
        simulation_enabled=True,
        cookie_secure=False,
        discord_webhook_url=None,
        media_dir=str(tmp_path / "media"),
    )


@pytest.fixture
def session_factory(settings):
    # TEST_DATABASE_URL runs the whole suite against a real PostgreSQL (used in CI).
    engine = make_engine(os.environ.get("TEST_DATABASE_URL", settings.database_url))
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield sessionmaker(engine, expire_on_commit=False)
    engine.dispose()


@pytest.fixture
def app(settings, session_factory):
    return create_app(settings, session_factory=session_factory, bus=LocalEventBus())


@pytest.fixture
def anon_client(app):
    with TestClient(app) as c:
        yield c


@pytest.fixture
def client(app):
    with TestClient(app) as c:
        r = c.post("/api/auth/login", json={"username": "admin", "password": PASSWORD})
        assert r.status_code == 200, r.text
        yield c
