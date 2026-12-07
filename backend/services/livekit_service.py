import base64
import hashlib
import hmac
import json
import time

try:
    import jwt as _jwt
except ImportError:
    try:
        from jose import jwt as _jwt
    except ImportError:
        _jwt = None

from backend.core.config import settings

try:
    from livekit.api import AccessToken, CreateRoomRequest, LiveKitAPI, VideoGrants

    _HAS_LIVEKIT = True
except ImportError:
    AccessToken = None
    CreateRoomRequest = None
    LiveKitAPI = None
    VideoGrants = None
    _HAS_LIVEKIT = False


async def create_room(session_id: str) -> str:
    """Create a LiveKit room for an interview session, or return the room name locally."""
    room_name = f"interview-{session_id}"
    if settings.use_local_doubles or not settings.livekit_api_key or not _HAS_LIVEKIT:
        return room_name

    api = LiveKitAPI(
        url=settings.livekit_url,
        api_key=settings.livekit_api_key,
        api_secret=settings.livekit_api_secret,
    )
    try:
        await api.room.create_room(CreateRoomRequest(name=room_name))
    finally:
        await api.aclose()
    return room_name


def generate_token(room_name: str, participant_identity: str, is_agent: bool = False) -> str:
    """Generate a LiveKit participant JWT, falling back to PyJWT when LiveKit SDK is absent."""
    if _HAS_LIVEKIT and settings.livekit_api_key and settings.livekit_api_secret and not settings.use_local_doubles:
        token = (
            AccessToken(settings.livekit_api_key, settings.livekit_api_secret)
            .with_identity(participant_identity)
            .with_grants(
                VideoGrants(
                    room_join=True,
                    room=room_name,
                    can_publish=True,
                    can_subscribe=True,
                    can_publish_data=True,
                )
            )
        )
        return token.to_jwt()

    secret = settings.livekit_api_secret or "local-dev-livekit-secret"
    now = int(time.time())
    payload = {
        "sub": participant_identity,
        "iss": settings.livekit_api_key or "local-dev-key",
        "iat": now,
        "exp": now + 3600,
        "video": {
            "roomJoin": True,
            "room": room_name,
            "canPublish": True,
            "canSubscribe": True,
            "canPublishData": True,
        },
        "is_agent": is_agent,
    }
    if _jwt is not None:
        return _jwt.encode(payload, secret, algorithm="HS256")

    def _b64url(data: bytes) -> str:
        return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")

    header_b64 = _b64url(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    payload_b64 = _b64url(json.dumps(payload, separators=(",", ":")).encode())
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    sig_b64 = _b64url(hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest())
    return f"{header_b64}.{payload_b64}.{sig_b64}"
