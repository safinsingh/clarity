import os

from .common import DATA, LIBRARY


def main():
    import uvicorn

    from .web import PORT, app

    os.umask(0o077)
    DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
    LIBRARY.mkdir(mode=0o700, exist_ok=True)
    print(f"Clarity is available at http://127.0.0.1:{PORT}", flush=True)
    uvicorn.run(
        app, host="127.0.0.1", port=PORT, access_log=False, log_level="warning", proxy_headers=False
    )


if __name__ == "__main__":
    main()
