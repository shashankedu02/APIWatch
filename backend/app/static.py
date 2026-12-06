"""Serve the built web UI from the same process (used by the Docker image).

Off unless APIWATCH_STATIC_DIR names an existing folder, so local development and the tests are unchanged.
Mounted after every /api route, so the API always wins and an unknown /api path stays a JSON 404.
"""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles


def mount_static(app: FastAPI, directory: str | None = None) -> bool:
    folder = directory if directory is not None else os.environ.get("APIWATCH_STATIC_DIR")
    if not folder or not (Path(folder) / "index.html").is_file():
        return False
    app.mount("/", StaticFiles(directory=folder, html=True), name="ui")
    return True
