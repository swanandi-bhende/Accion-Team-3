"""Environment-backed WP4 settings. Secrets are read, never logged."""
from __future__ import annotations

import os
from urllib.parse import urlparse

from .team3b import Team3BConfig


def team3b_config_from_env() -> Team3BConfig:
    inference = os.getenv("TEAM3B_INFERENCE_URL", "").strip()
    verification = os.getenv("TEAM3B_VERIFICATION_URL", "").strip()
    wallet = os.getenv("TEAM3B_AGENT_WALLET_ADDRESS", "").strip()

    if not inference or not verification or not wallet:
        raise RuntimeError(
            "Set TEAM3B_INFERENCE_URL, TEAM3B_VERIFICATION_URL "
            "and TEAM3B_AGENT_WALLET_ADDRESS"
        )

    _validate_http_url(inference, "TEAM3B_INFERENCE_URL")
    _validate_http_url(verification, "TEAM3B_VERIFICATION_URL")

    if len(wallet) != 42 or not wallet.startswith("0x"):
        raise ValueError("TEAM3B_AGENT_WALLET_ADDRESS must be a 20-byte hex address")

    try:
        int(wallet[2:], 16)
    except ValueError as exc:
        raise ValueError(
            "TEAM3B_AGENT_WALLET_ADDRESS must contain hexadecimal characters"
        ) from exc

    poll_interval = float(
        os.getenv("TEAM3B_POLL_INTERVAL_SECONDS", "5")
    )
    job_timeout = float(
        os.getenv("TEAM3B_JOB_TIMEOUT_SECONDS", "150")
    )

    if poll_interval <= 0:
        raise ValueError("TEAM3B_POLL_INTERVAL_SECONDS must be positive")

    if job_timeout <= 0:
        raise ValueError("TEAM3B_JOB_TIMEOUT_SECONDS must be positive")

    return Team3BConfig(
        inference_url=inference,
        verification_url=verification,
        wallet_address=wallet,
        poll_interval_seconds=poll_interval,
        job_timeout_seconds=min(job_timeout, 150.0),
    )


def wp4_database_from_env() -> str:
    """Return the configured WP4 SQLite database location."""
    return os.getenv(
        "WP4_EVENT_DATABASE",
        "data/wp4-events.sqlite3",
    ).strip() or "data/wp4-events.sqlite3"


def _validate_http_url(value: str, variable_name: str) -> None:
    parsed = urlparse(value)

    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError(
            f"{variable_name} must be a valid HTTP or HTTPS URL"
        )