"""
FastAPI Authorization Dependencies
==================================
Role and organization membership guards built on top of get_current_user.
"""

from fastapi import Depends, HTTPException

from backend.core.security import UserClaims, get_current_user


async def require_recruiter(
    user: UserClaims = Depends(get_current_user),
) -> UserClaims:
    """Ensure the authenticated user holds a recruiter, owner, or admin role."""
    if user.role not in ("recruiter", "owner", "admin"):
        raise HTTPException(status_code=403, detail="Recruiter role required")
    return user


async def require_org_member(
    user: UserClaims = Depends(get_current_user),
) -> UserClaims:
    """Ensure the authenticated user belongs to an active organization."""
    if not user.org_id:
        raise HTTPException(status_code=403, detail="Organization membership required")
    return user
