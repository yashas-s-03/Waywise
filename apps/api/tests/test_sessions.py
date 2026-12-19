"""Session lifecycle, membership, role enforcement and audit tests."""

import uuid

from tests.helpers import seed_invite, seed_session


def _create_session(client, user) -> dict:
    response = client.post("/sessions", headers=user["headers"])
    assert response.status_code == 200, response.text
    return response.json()


def _create_invite(client, host, session_id: str) -> dict:
    response = client.post(
        f"/sessions/{session_id}/invites", headers=host["headers"]
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_create_session_returns_active_session(client, host) -> None:
    data = _create_session(client, host)
    uuid.UUID(data["id"])
    assert data["host_id"] == host["id"]
    assert data["guest_id"] is None
    assert data["status"] == "active"
    assert data["version"] == 1


def test_get_session_requires_membership(client, pg, host, guest, outsider) -> None:
    session_id = seed_session(pg, host["id"], guest["id"])

    response = client.get(f"/sessions/{session_id}")
    assert response.status_code == 401, response.text

    response = client.get(f"/sessions/{session_id}", headers=outsider["headers"])
    assert response.status_code == 403, response.text

    response = client.get(f"/sessions/{session_id}", headers=host["headers"])
    assert response.status_code == 200, response.text
    assert response.json()["id"] == session_id

    response = client.get(f"/sessions/{session_id}", headers=guest["headers"])
    assert response.status_code == 200, response.text


def test_join_requires_authentication(client, pg, host) -> None:
    session_id = seed_session(pg, host["id"])
    _, token = seed_invite(pg, session_id)
    response = client.post(
        f"/sessions/{session_id}/join", json={"invite_token": token}
    )
    assert response.status_code == 401, response.text


def test_join_succeeds_and_takeover_is_prevented(client, pg, host, guest, outsider) -> None:
    session_id = seed_session(pg, host["id"])
    invite = _create_invite(client, host, session_id)

    response = client.post(
        f"/sessions/{session_id}/join",
        json={"invite_token": invite["token"]},
        headers=guest["headers"],
    )
    assert response.status_code == 200, response.text
    assert response.json()["guest_id"] == guest["id"]

    # The same invite cannot be reused by somebody else to take over the seat.
    response = client.post(
        f"/sessions/{session_id}/join",
        json={"invite_token": invite["token"]},
        headers=outsider["headers"],
    )
    assert response.status_code == 400, response.text

    row = pg.execute(
        "SELECT guest_id FROM sessions WHERE id = %s",
        (uuid.UUID(session_id),),
    ).fetchone()
    assert str(row["guest_id"]) == guest["id"]


def test_invite_cannot_join_another_session(client, pg, host, guest) -> None:
    session_a = seed_session(pg, host["id"])
    session_b = seed_session(pg, host["id"])
    _, token = seed_invite(pg, session_a)

    response = client.post(
        f"/sessions/{session_b}/join",
        json={"invite_token": token},
        headers=guest["headers"],
    )
    assert response.status_code == 400, response.text

    row = pg.execute(
        "SELECT guest_id FROM sessions WHERE id = %s",
        (uuid.UUID(session_b),),
    ).fetchone()
    assert row["guest_id"] is None


def test_expired_invite_rejected(client, pg, host, guest) -> None:
    session_id = seed_session(pg, host["id"])
    _, token = seed_invite(pg, session_id, expired=True)

    response = client.post(
        f"/sessions/{session_id}/join",
        json={"invite_token": token},
        headers=guest["headers"],
    )
    assert response.status_code == 400, response.text
    assert "expired" in response.json()["detail"].lower()


def test_revoked_invite_rejected(client, pg, host, guest) -> None:
    session_id = seed_session(pg, host["id"])
    _, token = seed_invite(pg, session_id, revoked=True)

    response = client.post(
        f"/sessions/{session_id}/join",
        json={"invite_token": token},
        headers=guest["headers"],
    )
    assert response.status_code == 400, response.text
    assert "revoked" in response.json()["detail"].lower()


def test_revoke_session_requires_host(client, pg, host, guest, outsider) -> None:
    session_id = seed_session(pg, host["id"], guest["id"])

    response = client.post(
        f"/sessions/{session_id}/revoke", headers=guest["headers"]
    )
    assert response.status_code == 403, response.text

    response = client.post(
        f"/sessions/{session_id}/revoke", headers=outsider["headers"]
    )
    assert response.status_code == 403, response.text

    response = client.post(
        f"/sessions/{session_id}/revoke", headers=host["headers"]
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "revoked"

    row = pg.execute(
        "SELECT status FROM sessions WHERE id = %s",
        (uuid.UUID(session_id),),
    ).fetchone()
    assert row["status"] == "revoked"


def test_end_session_requires_host(client, pg, host, guest) -> None:
    session_id = seed_session(pg, host["id"], guest["id"])

    response = client.post(f"/sessions/{session_id}/end", headers=guest["headers"])
    assert response.status_code == 403, response.text

    response = client.post(f"/sessions/{session_id}/end", headers=host["headers"])
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "ended"

    row = pg.execute(
        "SELECT status FROM sessions WHERE id = %s",
        (uuid.UUID(session_id),),
    ).fetchone()
    assert row["status"] == "ended"


def test_role_query_param_tampering_does_not_bypass(client, pg, host, guest, outsider) -> None:
    """?role=host / ?role=guest must be ignored on every protected session endpoint."""
    for endpoint in ("revoke", "end", "invites"):
        for role_value in ("host", "guest"):
            session_id = seed_session(pg, host["id"], guest["id"])
            response = client.post(
                f"/sessions/{session_id}/{endpoint}?role={role_value}",
                headers=guest["headers"],
            )
            assert response.status_code == 403, (
                f"guest on /{endpoint}?role={role_value}: "
                f"expected 403, got {response.status_code}: {response.text}"
            )

    for role_value in ("host", "guest"):
        session_id = seed_session(pg, host["id"])
        response = client.get(
            f"/sessions/{session_id}?role={role_value}",
            headers=outsider["headers"],
        )
        assert response.status_code == 403, (
            f"outsider on GET session?role={role_value}: "
            f"expected 403, got {response.status_code}: {response.text}"
        )

    # The host stays authorized even when asking for the guest role.
    session_id = seed_session(pg, host["id"])
    response = client.post(
        f"/sessions/{session_id}/revoke?role=guest", headers=host["headers"]
    )
    assert response.status_code == 200, response.text


def test_audit_events_cover_create_join_revoke_end(client, pg, host, guest) -> None:
    session_id = _create_session(client, host)["id"]
    invite = _create_invite(client, host, session_id)
    response = client.post(
        f"/sessions/{session_id}/join",
        json={"invite_token": invite["token"]},
        headers=guest["headers"],
    )
    assert response.status_code == 200, response.text
    response = client.post(
        f"/sessions/{session_id}/revoke", headers=host["headers"]
    )
    assert response.status_code == 200, response.text

    ended_session_id = _create_session(client, host)["id"]
    response = client.post(
        f"/sessions/{ended_session_id}/end", headers=host["headers"]
    )
    assert response.status_code == 200, response.text

    rows = pg.execute(
        "SELECT action, actor_id, details FROM audit_events ORDER BY created_at"
    ).fetchall()
    by_action: dict[str, list[dict]] = {}
    for row in rows:
        by_action.setdefault(row["action"], []).append(row)

    assert len(by_action.get("session.create", [])) == 2
    assert len(by_action.get("session.join", [])) == 1
    assert len(by_action.get("session.revoke", [])) == 1
    assert len(by_action.get("session.end", [])) == 1

    join_event = by_action["session.join"][0]
    assert str(join_event["actor_id"]) == guest["id"]
    assert session_id in join_event["details"]
