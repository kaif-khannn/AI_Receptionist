"""Run the API with the optional DEV_RESOLVE override (see _devnet.py)."""

import os

from scripts import _devnet  # noqa: F401  (applies the DNS override)


def main() -> None:
    import uvicorn

    uvicorn.run("app.main:app", host="127.0.0.1", port=int(os.environ.get("PORT", "8000")))


if __name__ == "__main__":
    main()
