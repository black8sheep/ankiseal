#!/usr/bin/env python3
"""Package addon/ into dist/ankiseal.ankiaddon."""

from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parent
ADDON_DIR = ROOT / "addon"
DIST_DIR = ROOT / "dist"
OUT_FILE = DIST_DIR / "ankiseal.ankiaddon"

EXCLUDE_PARTS = {"__pycache__", "user_files", ".DS_Store"}


def build() -> None:
    DIST_DIR.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(OUT_FILE, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(ADDON_DIR.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(ADDON_DIR)
            if any(part in EXCLUDE_PARTS for part in rel.parts):
                continue
            if path.suffix in {".pyc", ".pyo"}:
                continue
            zf.write(path, arcname=rel.as_posix())
    print(f"Built {OUT_FILE} ({OUT_FILE.stat().st_size:,} bytes)")


if __name__ == "__main__":
    build()
