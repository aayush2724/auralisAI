"""Opt-in metadata-only delivery for lead handoff events."""
import asyncio
import logging
import os
from urllib.parse import urlparse
from typing import Any

import httpx

logger = logging.getLogger("auralis.utils.webhooks")


def _configured_https_url(name: str) -> str | None:
    value = os.environ.get(name, "").strip()
    if not value:
        return None
    parsed = urlparse(value)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError(f"{name} must be an HTTPS URL without embedded user information")
    return value


async def fire_webhooks(
    session_id: str, state: dict[str, Any], user_email: str | None = None
) -> None:
    """Send minimal handoff metadata only when explicit opt-in is enabled."""
    if os.getenv("AURALIS_WEBHOOKS_ENABLED", "false").lower() != "true":
        return
    try:
        slack_url = _configured_https_url("SLACK_WEBHOOK_URL")
        crm_url = _configured_https_url("CRM_WEBHOOK_URL")
    except ValueError:
        logger.warning("Webhook configuration rejected")
        return
    if not slack_url and not crm_url:
        return

    objection = (state.get("objection") or {}).get("label", "neutral")
    persona = (state.get("persona") or {}).get("label", "Unknown")
    sentiment = (state.get("sentiment") or {}).get("label", "neutral")
    payload = {
        "event": "lead_handoff",
        "objection": objection,
        "persona": persona,
        "sentiment": sentiment,
    }
    slack_payload = {
        "text": "Auralis lead handoff event\n"
        f"Persona: {persona}\nObjection: {objection}\nSentiment: {sentiment}"
    }

    async with httpx.AsyncClient(timeout=5.0) as client:
        tasks = []
        if slack_url:
            tasks.append(client.post(slack_url, json=slack_payload))
        if crm_url:
            tasks.append(client.post(crm_url, json=payload))
        results = await asyncio.gather(*tasks, return_exceptions=True)
        for result in results:
            if isinstance(result, Exception):
                logger.warning("Webhook delivery failed")
            elif result.status_code >= 400:
                logger.warning("Webhook endpoint returned status %d", result.status_code)
