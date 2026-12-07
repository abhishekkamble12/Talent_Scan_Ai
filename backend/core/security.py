"""
JWT Authentication & User Claims Resolution
===========================================
Verifies Supabase JWTs (HS256 via SUPABASE_JWT_SECRET and RS256/ES256 via
cached JWKS) using python-jose when installed or pure hmac/cryptography fallback.
Provisions/resolves user_id and org_id in the database via db.ensure_user_and_org().
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from typing import Any, Dict, Optional

import httpx
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

from backend.core.config import settings
from backend.services.db_service import db

try:
    from jose import JWTError, jwt as jose_jwt  # type: ignore

    _HAS_JOSE = True
except ImportError:  # pragma: no cover - fallback active when python-jose is absent
    JWTError = Exception  # type: ignore
    jose_jwt = None  # type: ignore
    _HAS_JOSE = False

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

bearer_scheme = HTTPBearer(auto_error=False)

_JWKS_CACHE: Dict[str, Any] = {}
_JWKS_EXPIRY: float = 0.0
_JWKS_TTL_SECONDS: int = 3600

# --- Per-request DB provisioning cache -------------------------------------------
# db.ensure_user_and_org() is called on every authenticated request, consuming a
# pool connection. This TTL cache eliminates the DB hit for repeat callers within
# the window.
import threading as _threading

_USER_CACHE: dict = {}          # supabase_auth_id -> (db_info_dict, expiry_float)
_USER_CACHE_TTL: int = 60       # seconds
_USER_CACHE_LOCK = _threading.Lock()


def reset_user_cache() -> None:
    """Clear the user provisioning cache (for tests)."""
    with _USER_CACHE_LOCK:
        _USER_CACHE.clear()


class UserClaims(BaseModel):
    user_id: str  # Supabase auth 'sub'
    db_user_id: Optional[str] = None  # Internal Postgres users.id UUID
    org_id: Optional[str] = None  # Internal Postgres organizations.id UUID
    email: str = ""
    full_name: str = ""
    role: str = "member"
    plan_tier: str = "free"


def reset_jwks_cache() -> None:
    """Clear the cached JWKS dictionary (for tests)."""
    global _JWKS_CACHE, _JWKS_EXPIRY
    _JWKS_CACHE = {}
    _JWKS_EXPIRY = 0.0


async def _get_jwks() -> Dict[str, Any]:
    """Fetch and cache Supabase JWKS for 1 hour."""
    global _JWKS_CACHE, _JWKS_EXPIRY
    if _JWKS_CACHE and time.time() < _JWKS_EXPIRY:
        return _JWKS_CACHE

    base_url = settings.supabase_url.strip().rstrip("/")
    if not base_url:
        raise HTTPException(
            status_code=401,
            detail="Invalid token: SUPABASE_URL is not configured for JWKS verification.",
        )

    jwks_url = f"{base_url}/auth/v1/.well-known/jwks.json"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(jwks_url)
            resp.raise_for_status()
            data = resp.json()
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=401,
            detail=f"Failed to fetch JWKS for token verification: {exc}",
        ) from exc

    if not isinstance(data, dict) or "keys" not in data:
        raise HTTPException(status_code=401, detail="Invalid JWKS payload received.")

    _JWKS_CACHE = data
    _JWKS_EXPIRY = time.time() + _JWKS_TTL_SECONDS
    return _JWKS_CACHE


def _b64url_decode(segment: str) -> bytes:
    padded = segment + "=" * ((4 - len(segment) % 4) % 4)
    return base64.urlsafe_b64decode(padded.encode("ascii"))


def _b64url_to_int(segment: str) -> int:
    return int.from_bytes(_b64url_decode(segment), byteorder="big")


def _select_jwk(jwks: Dict[str, Any], kid: Optional[str], alg: str) -> Dict[str, Any]:
    keys = jwks.get("keys") or []
    if not keys:
        raise HTTPException(status_code=401, detail="JWKS contains no signing keys.")

    if kid:
        for k in keys:
            if k.get("kid") == kid:
                return k
        raise HTTPException(status_code=401, detail=f"Signing key '{kid}' not found in JWKS.")

    expected_kty = "RSA" if alg == "RS256" else "EC"
    for k in keys:
        if k.get("kty") == expected_kty:
            return k
    return keys[0]


def _verify_jwk_signature_cryptography(
    signing_input: bytes,
    signature: bytes,
    jwk: Dict[str, Any],
    alg: str,
) -> None:
    kty = jwk.get("kty")
    if alg == "RS256" and kty == "RSA":
        n = _b64url_to_int(jwk["n"])
        e = _b64url_to_int(jwk["e"])
        pub_key = rsa.RSAPublicNumbers(e, n).public_key()
        try:
            pub_key.verify(signature, signing_input, padding.PKCS1v15(), hashes.SHA256())
        except InvalidSignature as exc:
            raise HTTPException(status_code=401, detail="Invalid token signature.") from exc
        return

    if alg == "ES256" and kty == "EC":
        crv = jwk.get("crv", "P-256")
        if crv != "P-256":
            raise HTTPException(status_code=401, detail=f"Unsupported EC curve '{crv}'.")
        x = _b64url_to_int(jwk["x"])
        y = _b64url_to_int(jwk["y"])
        pub_key = ec.EllipticCurvePublicNumbers(x, y, ec.SECP256R1()).public_key()
        if len(signature) != 64:
            raise HTTPException(status_code=401, detail="Invalid ES256 signature length.")
        r = int.from_bytes(signature[:32], byteorder="big")
        s = int.from_bytes(signature[32:], byteorder="big")
        der_sig = encode_dss_signature(r, s)
        try:
            pub_key.verify(der_sig, signing_input, ec.ECDSA(hashes.SHA256()))
        except InvalidSignature as exc:
            raise HTTPException(status_code=401, detail="Invalid token signature.") from exc
        return

    raise HTTPException(status_code=401, detail=f"Incompatible JWK '{kty}' for algorithm '{alg}'.")


def _validate_claims(payload: Dict[str, Any]) -> Dict[str, Any]:
    now = time.time()

    exp = payload.get("exp")
    if exp is None:
        raise HTTPException(status_code=401, detail="Token missing expiration claim.")
    try:
        if float(exp) <= now:
            raise HTTPException(status_code=401, detail="Token has expired.")
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=401, detail="Token has invalid expiration claim.") from exc

    nbf = payload.get("nbf")
    if nbf is not None:
        try:
            if float(nbf) > now:
                raise HTTPException(status_code=401, detail="Token is not yet valid.")
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=401, detail="Token has invalid nbf claim.") from exc

    aud = payload.get("aud")
    if isinstance(aud, str):
        aud_valid = aud == "authenticated"
    elif isinstance(aud, list):
        aud_valid = "authenticated" in aud
    else:
        aud_valid = False
    if not aud_valid:
        raise HTTPException(status_code=401, detail="Invalid token audience.")

    sub = payload.get("sub")
    if not isinstance(sub, str) or not sub.strip():
        raise HTTPException(status_code=401, detail="Token missing subject claim.")

    return payload


async def verify_jwt_token(token: str) -> Dict[str, Any]:
    """Decode and verify a Supabase JWT using HS256 or RS256/ES256 JWKS."""
    if not token or not isinstance(token, str):
        raise HTTPException(status_code=401, detail="Missing Bearer token.")

    parts = token.split(".")
    if len(parts) != 3:
        raise HTTPException(status_code=401, detail="Malformed JWT token.")

    try:
        header = json.loads(_b64url_decode(parts[0]).decode("utf-8"))
        raw_payload = json.loads(_b64url_decode(parts[1]).decode("utf-8"))
        signature = _b64url_decode(parts[2])
    except Exception as exc:
        raise HTTPException(status_code=401, detail=f"Malformed JWT encoding: {exc}") from exc

    if not isinstance(header, dict) or not isinstance(raw_payload, dict):
        raise HTTPException(status_code=401, detail="Malformed JWT structure.")

    alg = header.get("alg")
    kid = header.get("kid")
    if alg not in ("HS256", "RS256", "ES256"):
        raise HTTPException(status_code=401, detail=f"Unsupported JWT algorithm: {alg}")

    signing_input = f"{parts[0]}.{parts[1]}".encode("ascii")

    if alg == "HS256":
        secret = settings.supabase_jwt_secret.strip()
        if not secret:
            raise HTTPException(
                status_code=401,
                detail="HS256 verification unavailable: SUPABASE_JWT_SECRET is not configured.",
            )
        if _HAS_JOSE and jose_jwt is not None:
            try:
                payload = jose_jwt.decode(
                    token,
                    secret,
                    algorithms=["HS256"],
                    audience="authenticated",
                )
            except JWTError as exc:
                raise HTTPException(status_code=401, detail=f"Invalid token: {exc}") from exc
            return _validate_claims(payload)

        expected_sig = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
        if not hmac.compare_digest(expected_sig, signature):
            raise HTTPException(status_code=401, detail="Invalid token signature.")
        return _validate_claims(raw_payload)

    # RS256 / ES256 via JWKS
    jwks = await _get_jwks()
    jwk = _select_jwk(jwks, kid=kid, alg=alg)

    if _HAS_JOSE and jose_jwt is not None:
        try:
            payload = jose_jwt.decode(
                token,
                jwk,
                algorithms=[alg],
                audience="authenticated",
            )
            return _validate_claims(payload)
        except JWTError as exc:
            raise HTTPException(status_code=401, detail=f"Invalid token: {exc}") from exc

    _verify_jwk_signature_cryptography(signing_input, signature, jwk, alg)
    return _validate_claims(raw_payload)


async def get_current_user(
    creds: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
) -> UserClaims:
    """Authenticate Bearer JWT and resolve/provision user + organization in DB."""
    if not creds or not creds.credentials:
        raise HTTPException(status_code=401, detail="Missing Bearer token")

    payload = await verify_jwt_token(creds.credentials)
    sub = payload["sub"]
    email = payload.get("email") or ""
    app_meta = payload.get("app_metadata") or {}
    user_meta = payload.get("user_metadata") or {}
    full_name = (
        user_meta.get("full_name")
        or user_meta.get("name")
        or payload.get("full_name")
        or ""
    )

    now_ts = time.time()
    with _USER_CACHE_LOCK:
        cached = _USER_CACHE.get(sub)
        if cached and now_ts < cached[1]:
            db_info = cached[0]
        else:
            db_info = None

    if db_info is None:
        db_info = await db.ensure_user_and_org(
            supabase_auth_id=sub,
            email=email,
            full_name=full_name,
            org_id=app_meta.get("org_id"),
        )
        with _USER_CACHE_LOCK:
            _USER_CACHE[sub] = (db_info, time.time() + _USER_CACHE_TTL)

    return UserClaims(
        user_id=sub,
        db_user_id=db_info["user_id"],
        org_id=db_info["org_id"],
        email=email,
        full_name=full_name,
        role=app_meta.get("role") or db_info.get("role") or "member",
        plan_tier=app_meta.get("plan_tier") or db_info.get("plan_tier") or "free",
    )


async def get_current_user_optional(
    creds: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
) -> Optional[UserClaims]:
    """Return UserClaims if a Bearer token is supplied, else None."""
    if not creds or not creds.credentials:
        return None
    return await get_current_user(creds)
