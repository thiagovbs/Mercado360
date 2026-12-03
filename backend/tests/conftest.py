from __future__ import annotations

import sys
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import create_app  # noqa: E402
from app.config import TestConfig  # noqa: E402
from app.extensions import db  # noqa: E402


@pytest.fixture()
def app():
    application = create_app(TestConfig)
    with application.app_context():
        db.create_all()
        yield application
        db.session.remove()
        db.drop_all()


@pytest.fixture()
def client(app):
    return app.test_client()


class Device:
    """Um aparelho da família: guarda token, device_id e cursor próprios."""

    def __init__(self, client, token: str, household_id: str, list_id: str, device_id: str):
        self.client = client
        self.token = token
        self.household_id = household_id
        self.list_id = list_id
        self.device_id = device_id
        self.cursor = 0

    @property
    def headers(self):
        return {"Authorization": f"Bearer {self.token}"}

    def sync(self, operations=None):
        response = self.client.post(
            "/api/v1/sync",
            json={
                "household_id": self.household_id,
                "device_id": self.device_id,
                "cursor": self.cursor,
                "operations": operations or [],
            },
            headers=self.headers,
        )
        assert response.status_code == 200, response.get_json()
        body = response.get_json()
        self.cursor = body["cursor"]
        return body

    def upsert(self, item_id, fields, clock_time, *, list_id=None):
        """Monta uma operação de upsert com o mesmo relógio para todos os campos."""
        clock = {"t": clock_time, "d": self.device_id}
        return {
            "op_id": str(uuid.uuid4()),
            "type": "item.upsert",
            "entity_id": item_id,
            "list_id": list_id or self.list_id,
            "fields": fields,
            "clocks": {field: clock for field in fields},
            "client_ts": clock_time,
        }

    def delete(self, item_id, clock_time):
        return {
            "op_id": str(uuid.uuid4()),
            "type": "item.delete",
            "entity_id": item_id,
            "clock": {"t": clock_time, "d": self.device_id},
            "client_ts": clock_time,
        }


def register(client, email="familia@example.com", password="senha-forte-123", name="Thiago"):
    response = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": password, "display_name": name},
    )
    assert response.status_code == 201, response.get_json()
    return response.get_json()


@pytest.fixture()
def device(client):
    session = register(client)
    household = session["households"][0]
    return Device(
        client,
        session["token"],
        household["id"],
        household["lists"][0]["id"],
        "ipod-touch",
    )


@pytest.fixture()
def second_device(client, device):
    """Outro aparelho na MESMA família (o Android da esposa)."""
    session = client.post(
        "/api/v1/auth/register",
        json={
            "email": "esposa@example.com",
            "password": "outra-senha-123",
            "display_name": "Esposa",
            "invite_code": _invite_code(client, device),
        },
    )
    assert session.status_code == 201, session.get_json()
    body = session.get_json()
    return Device(client, body["token"], device.household_id, device.list_id, "android")


def _invite_code(client, device):
    response = client.get("/api/v1/auth/me", headers=device.headers)
    return response.get_json()["households"][0]["invite_code"]
