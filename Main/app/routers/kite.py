from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse, RedirectResponse

from app.config import logger, settings
from app.kite_service import kite_manager

router = APIRouter(tags=["Kite Auth"])


@router.get("/api/kite/login")
@router.get("/auth/zerodha/login")
@router.get("/login")
async def kite_login():
    if settings.DEMO_MODE:
        return JSONResponse(
            {
                "status": "CONNECTED",
                "mode": "SIMULATED_DEMO",
                "message": "DEMO_MODE is true; live Zerodha login skipped.",
            }
        )
    if not settings.KITE_API_KEY or not settings.KITE_API_SECRET:
        raise HTTPException(
            status_code=500,
            detail="KITE_API_KEY or KITE_API_SECRET is not configured in Railway Variables.",
        )
    try:
        login_url = kite_manager.get_login_url()
        return RedirectResponse(url=login_url, status_code=302)
    except Exception as exc:
        logger.error("Failed to generate Kite login URL: %s", type(exc).__name__)
        raise HTTPException(status_code=500, detail="Unable to generate Kite login URL.") from exc


@router.get("/api/kite/callback")
@router.get("/auth/zerodha/callback")
@router.get("/callback")
async def kite_callback(
    request_token: str | None = Query(default=None),
    status: str | None = Query(default=None),
    action: str | None = Query(default=None),
):
    if status and status.lower() != "success":
        kite_manager.last_error = f"Zerodha login cancelled or failed (status={status})."
        logger.warning("Kite OAuth callback returned non-success status=%s", status)
        return RedirectResponse(url="/?kite_auth=failed", status_code=302)

    if not request_token or len(request_token.strip()) < 8:
        kite_manager.last_error = "Callback received without a valid request_token."
        logger.error("Kite callback missing or invalid request_token.")
        raise HTTPException(status_code=400, detail="Missing or invalid request_token.")

    try:
        # Never log request_token, access_token, or KITE_API_SECRET
        result = kite_manager.exchange_request_token(request_token.strip())
        logger.info(
            "Kite OAuth callback completed: user_id=%s profile_ok=%s quote_ok=%s",
            result.get("user_id") or "unknown",
            result.get("permissions", {}).get("profile_ok"),
            result.get("permissions", {}).get("quote_ok"),
        )
        return RedirectResponse(url="/?kite_auth=success", status_code=302)
    except Exception as exc:
        # Sanitize exception text so secrets/tokens are never exposed
        err_name = type(exc).__name__
        kite_manager.last_error = f"Kite session exchange failed ({err_name}): {exc}"
        logger.error("Kite session exchange failed (%s)", err_name)
        return RedirectResponse(url="/?kite_auth=error", status_code=302)


@router.get("/api/kite/status")
@router.get("/api/status")
async def kite_status():
    return kite_manager.get_connection_status()
