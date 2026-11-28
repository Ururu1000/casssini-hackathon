"""Shared cache policy and atomic writes for Sentinel-2 products."""

import os
from pathlib import Path
from tempfile import NamedTemporaryFile

CATALOG_TTL_SECONDS = 3600
CATALOG_PUBLISH_LAG_DAYS = 7


def atomic_write(path, write, binary=False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    options = {"mode": "wb"} if binary else {"mode": "w", "encoding": "utf-8", "newline": ""}
    temp = None
    try:
        with NamedTemporaryFile(dir=path.parent, delete=False, **options) as f:
            temp = Path(f.name)
            write(f)
        os.replace(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
