"""Run with ``python -m feueron_mobile``. Host/port via FM_HOST / FM_PORT."""
import os

import uvicorn

#: How long a stop waits for requests still running before the sessions are ended.
SHUTDOWN_REQUESTS_SECONDS = 5


def main() -> None:
    uvicorn.run(
        "feueron_mobile.app:create_app",
        factory=True,
        host=os.environ.get("FM_HOST", "127.0.0.1"),
        port=int(os.environ.get("FM_PORT", "8000")),
        proxy_headers=True,
        # Only trust X-Forwarded-* from these proxies (comma separated IPs).
        forwarded_allow_ips=os.environ.get("FM_TRUSTED_PROXIES", "127.0.0.1"),
        server_header=False,
        # On stop, wait this long for open requests, then end the sessions (logs out of
        # feueron). docker-compose.yml gives the whole shutdown 30 s.
        timeout_graceful_shutdown=SHUTDOWN_REQUESTS_SECONDS,
    )


if __name__ == "__main__":
    main()
