import base64
import json

from backend.services.livekit_service import generate_token


def _decode_jwt_payload(token: str) -> dict:
    parts = token.split(".")
    assert len(parts) == 3
    payload_b64 = parts[1] + "=" * (-len(parts[1]) % 4)
    return json.loads(base64.urlsafe_b64decode(payload_b64).decode("utf-8"))


def test_token_contains_correct_room():
    room_name = "interview-session-123"
    token = generate_token(room_name=room_name, participant_identity="user-42", is_agent=False)
    claims = _decode_jwt_payload(token)

    assert claims["sub"] == "user-42"
    assert claims["video"]["roomJoin"] is True
    assert claims["video"]["room"] == room_name


def test_agent_token_has_publish_grant():
    room_name = "interview-session-999"
    token = generate_token(room_name=room_name, participant_identity="ai-interviewer", is_agent=True)
    claims = _decode_jwt_payload(token)

    assert claims["sub"] == "ai-interviewer"
    assert claims["is_agent"] is True
    assert claims["video"]["room"] == room_name
    assert claims["video"]["canPublish"] is True
    assert claims["video"]["canPublishData"] is True
