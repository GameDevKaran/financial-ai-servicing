"""Function-scoped isolated stores; no live provider or production database required."""
import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from tests.support import TEST_OPERATOR_KEY, login_checked, operator_client


@pytest.fixture
def servicing_client(tmp_path):
    with operator_client(create_app(Settings(tmp_path/'test.db', operator_password=TEST_OPERATOR_KEY))) as client:
        yield client


@pytest.fixture
def signed_in_client(tmp_path):
    with operator_client(create_app(Settings(tmp_path/'conversation.db', operator_password=TEST_OPERATOR_KEY))) as client:
        login_checked(client)
        yield client


@pytest.fixture
def planner_client(tmp_path, monkeypatch):
    monkeypatch.delenv('AI_EMBEDDING_MODEL', raising=False)
    monkeypatch.setenv('AUDIO_API_KEY', 'test')
    with operator_client(create_app(Settings(tmp_path/'test.db', ai_mode='advanced', ai_api_key='test', operator_password=TEST_OPERATOR_KEY))) as client:
        login_checked(client)
        yield client
