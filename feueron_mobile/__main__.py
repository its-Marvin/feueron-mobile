"""Run with ``python -m feueron_mobile``. Host/port via FM_HOST / FM_PORT."""
import os

import uvicorn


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
    )


if __name__ == "__main__":
    main()
