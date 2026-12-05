"""Run the server:  python -m printos   (the systemd service uses this, see installer/install.sh)"""

import os

import uvicorn


def main() -> None:
    uvicorn.run("printos.app:create_app", factory=True,
                host=os.environ.get("PRINTOS_HOST", "127.0.0.1"),
                port=int(os.environ.get("PRINTOS_PORT", "8080")),
                proxy_headers=False, log_level=os.environ.get("PRINTOS_LOG_LEVEL", "info"))


if __name__ == "__main__":
    main()
