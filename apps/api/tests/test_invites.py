"""Invite creation, revocation and public-preview tests."""

import hashlib
import uuid

from app.db.crud import hash_token
from tests.helpers import seed_invite, seed_session


def test_create_invite_requires_host(client, pg, host, guest, outsider) -> None:
    session_id = seed_session(pg, host["id"], guest["id"])

    response = client.post(f"/sessions/{session_id}/invites")
    assert response.status_code == 401, response.text

    response = client.post(
        f"/sessions/{session_id}/invites", headers=outsider["headers"]
    )
    assert response.status_code == 403, response.text

    response = client.post(
        f"/sessions/{session_id}/invites", headers=guest["headers"]
    )
    assert response.status_code == 403, response.text

    response = client.post(
        f"/sessions/{session_id}/invites", headers=host["headers"]
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert len(data["token"]) == 64
    int(data["token"], 16)  # hex-encoded 256-bit token
    uuid.UUID(data["invite_id"])
    assert data["expires_at"]


def test_invite_token_is_hashed_at_rest(client, pg, host) -> None:
    session_id = seed_session(pg, host["id"])
    response = client.post(
        f"/sessions/{session_id}/invites", headers=host["headers"]
    )
    assert response.status_code == 200, response.text
    data = response.json()

    row = pg.execute(
        "SELECT token_hash FROM invites WHERE id = %s",
        (uuid.UUID(data["invite_id"]),),
    ).fetchone()
    assert row is not None
    assert row["token_hash"] != data["token"]
    assert row["token_hash"] == hashlib.sha256(data["token"].encode()).hexdigest()
    assert row["token_hash"] == hash_token(data["token"])


def test_revoke_invite_requires_host_and_revokes(client, pg, host, guest, outsider) -> None:
    session_id = seed_session(pg, host["id"], guest["id"])
    invite_id, token = seed_invite(pg, session_id)

    response = client.post(f"/invites/{invite_id}/revoke")
    assert response.status_code == 401, response.text

    response = client.post(
        f"/invites/{invite_id}/revoke", headers=outsider["headers"]
    )
    assert response.status_code == 403, response.text

    response = client.post(
        f"/invites/{invite_id}/revoke", headers=guest["headers"]
    )
    assert response.status_code == 403, response.text

    response = client.post(
        f"/invites/{invite_id}/revoke", headers=host["headers"]
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"id": invite_id, "revoked": True}

    row = pg.execute(
        "SELECT revoked FROM invites WHERE id = %s",
        (uuid.UUID(invite_id),),
    ).fetchone()
    assert row["revoked"] is True

    # A revoked invite can no longer be used to join.
    response = client.post(
        f"/sessions/{session_id}/join",
        json={"invite_token": token},
        headers=outsider["headers"],
    )
    assert response.status_code == 400, response.text
    assert "revoked" in response.json()["detail"].lower()


def test_public_invite_leaks_no_location_or_route_data(client, pg, host) -> None:
    session_id = seed_session(pg, host["id"])
    _, token = seed_invite(pg, session_id)

    response = client.get(f"/invites/{token}/public")
    assert response.status_code == 200, response.text
    data = response.json()
    assert set(data) == {"host_display_name", "purpose", "session_id"}
    assert data["session_id"] == session_id
    # The preview must never expose the host's internal user id.
    assert data["host_display_name"] != host["id"]
    try:
        uuid.UUID(data["host_display_name"])
    except ValueError:
        pass
    else:
        raise AssertionError("host_display_name must not be a user id or UUID")
    for forbidden in (
        "lat",
        "lng",
        "route",
        "polyline",
        "geometry",
        "waypoints",
        "location",
        "host_id",
        "guest_id",
        "invite_id",
    ):
        assert forbidden not in data


def test_public_invite_unknown_token_returns_404(client) -> None:
    response = client.get("/invites/00000000-0000-0000-0000-000000000000/public")
    assert response.status_code == 404, response.text


def test_public_invite_expired_and_revoked_match_unknown_404(client, pg, host) -> None:
    session_id = seed_session(pg, host["id"])
    _, expired_token = seed_invite(pg, session_id, expired=True)
    _, revoked_token = seed_invite(pg, session_id, revoked=True)

    unknown = client.get("/invites/00000000-0000-0000-0000-000000000000/public")
    expired = client.get(f"/invites/{expired_token}/public")
    revoked = client.get(f"/invites/{revoked_token}/public")

    assert unknown.status_code == expired.status_code == revoked.status_code == 404
    assert unknown.json() == expired.json() == revoked.json()


def test_revoke_unknown_invite_returns_404(client, host) -> None:
    response = client.post(
        "/invites/00000000-0000-0000-0000-000000000000/revoke",
        headers=host["headers"],
    )
    assert response.status_code == 404, response.text


def test_revoke_invite_rejects_non_uuid_id(client, host) -> None:
    response = client.post("/invites/not-a-uuid/revoke", headers=host["headers"])
    assert response.status_code == 404, response.text
