"""Vercel entry point. Hosted deployments must opt into the isolated synthetic demo."""

from cadence.settings import get_settings
from cadence.web.app import create_app

settings = get_settings()
if settings.env != "production" or settings.auth_mode != "demo":
    raise RuntimeError("Vercel requires CADENCE_ENV=production and CADENCE_AUTH_MODE=demo.")

app = create_app(settings)
