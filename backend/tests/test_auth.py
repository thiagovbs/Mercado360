from __future__ import annotations

from tests.conftest import register


def test_registro_cria_familia_e_lista_padrao(client):
    body = register(client)

    assert body["user"]["email"] == "familia@example.com"
    assert len(body["households"]) == 1
    household = body["households"][0]
    assert len(household["lists"]) == 1
    assert household["lists"][0]["is_default"] is True
    assert len(household["invite_code"]) == 6


def test_email_duplicado_e_rejeitado(client):
    register(client)
    response = client.post(
        "/api/v1/auth/register",
        json={"email": "familia@example.com", "password": "senha-forte-123", "display_name": "X"},
    )
    assert response.status_code == 409
    assert response.get_json()["error"]["code"] == "email_taken"


def test_senha_curta_e_rejeitada(client):
    response = client.post(
        "/api/v1/auth/register",
        json={"email": "a@b.com", "password": "123", "display_name": "X"},
    )
    assert response.status_code == 400


def test_login_com_senha_errada(client):
    register(client)
    response = client.post(
        "/api/v1/auth/login",
        json={"email": "familia@example.com", "password": "errada"},
    )
    assert response.status_code == 401


def test_login_devolve_token_utilizavel(client):
    register(client)
    login = client.post(
        "/api/v1/auth/login",
        json={"email": "familia@example.com", "password": "senha-forte-123"},
    ).get_json()

    me = client.get("/api/v1/auth/me", headers={"Authorization": "Bearer " + login["token"]})
    assert me.status_code == 200
    assert me.get_json()["user"]["display_name"] == "Thiago"


def test_sem_token_nao_acessa(client):
    assert client.get("/api/v1/auth/me").status_code == 401


def test_convite_coloca_segundo_usuario_na_mesma_familia(client, device, second_device):
    assert second_device.household_id == device.household_id

    members = client.get(
        f"/api/v1/auth/households/{device.household_id}/members", headers=device.headers
    ).get_json()["members"]
    assert {m["email"] for m in members} == {"familia@example.com", "esposa@example.com"}


def test_usuario_de_fora_nao_acessa_a_familia(client, device):
    outro = register(client, email="vizinho@example.com", name="Vizinho")

    response = client.post(
        "/api/v1/sync",
        json={"household_id": device.household_id, "device_id": "x", "cursor": 0, "operations": []},
        headers={"Authorization": "Bearer " + outro["token"]},
    )
    assert response.status_code == 403


def test_troca_de_senha_revoga_tokens_antigos(client, device):
    response = client.post(
        "/api/v1/auth/password",
        json={"current_password": "senha-forte-123", "new_password": "nova-senha-456"},
        headers=device.headers,
    )
    assert response.status_code == 200
    novo_token = response.get_json()["token"]

    # O token antigo deixou de valer...
    assert client.get("/api/v1/auth/me", headers=device.headers).status_code == 401
    # ...e o novo funciona.
    assert client.get(
        "/api/v1/auth/me", headers={"Authorization": "Bearer " + novo_token}
    ).status_code == 200
