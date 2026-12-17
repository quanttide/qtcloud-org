"""conftest.py — 测试夹具：参考 Provider 服务、夹具数据与规格化客户端。"""
import json
from pathlib import Path

import pytest

from tests.utils.provider import Client, Provider, ProviderServer

FIXTURES_DIR = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="session")
def fixtures_dir() -> Path:
    return FIXTURES_DIR


def _load(name):
    return json.loads((FIXTURES_DIR / name).read_text(encoding="utf-8"))


@pytest.fixture(scope="session")
def organizations():
    return _load("organizations.json")


@pytest.fixture(scope="session")
def departments():
    return _load("departments.json")


@pytest.fixture(scope="session")
def positions():
    return _load("positions.json")


@pytest.fixture(scope="session")
def members():
    return _load("members.json")


@pytest.fixture(scope="session")
def groups():
    return _load("groups.json")


@pytest.fixture(scope="session")
def report_relations():
    return _load("report_relations.json")


@pytest.fixture(scope="session")
def change_records():
    return _load("change_records.json")


@pytest.fixture()
def provider():
    """每个用例独立的干净 Provider 状态。"""
    return Provider()


@pytest.fixture()
def server(provider):
    srv = ProviderServer(provider)
    try:
        yield srv
    finally:
        srv.close()


@pytest.fixture()
def client(server):
    return Client(server.base_url)
