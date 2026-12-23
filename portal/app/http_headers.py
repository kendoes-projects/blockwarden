"""Security and caching headers on every response (used by the hub and by each server's copy)."""
from fastapi import Request

CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' data: https://mc-heads.net https://cdn.modrinth.com https://media.forgecdn.net https://cdn.feed-the-beast.com; connect-src 'self'; "
       "font-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")


async def security_headers(request: Request, call_next):
    resp = await call_next(request)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "same-origin"
    resp.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    resp.headers["Content-Security-Policy"] = CSP
    path = request.url.path
    if path.startswith("/api/"):
        if "Cache-Control" not in resp.headers or path in ("/api/status", "/api/me", "/api/auth"):
            resp.headers["Cache-Control"] = "no-store"
    elif path.startswith("/static/") and "Cache-Control" not in resp.headers:
        # versioned files never change, so browsers can keep them; plain pictures for an hour
        versioned = "v=" in request.url.query or path.startswith("/static/bundle.")
        resp.headers["Cache-Control"] = "public, max-age=31536000, immutable" if versioned else "public, max-age=3600"
    return resp
