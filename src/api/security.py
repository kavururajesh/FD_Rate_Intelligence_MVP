"""MVP access: one local application, the same access for every user - no sign-in, no admin roles.
Browser requests that change something and come from another website (Origin header not matching this server) are refused (CSRF)."""

from urllib.parse import urlparse

from fastapi import HTTPException, Request

USER = dict(name="user", role="user")


def _origin_ok(request: Request) -> bool:
    origin = request.headers.get("origin")
    if not origin:
        return True  # non-browser client (curl, tests)
    return urlparse(origin).netloc == request.headers.get("host", "")


def require_viewer(request: Request) -> dict:
    """Every user has the same access. Changing requests from another website are refused."""
    if request.method not in ("GET", "HEAD", "OPTIONS") and not _origin_ok(request):
        raise HTTPException(403, "request blocked: it came from a different website")
    return USER
