"""Fetches the pinned OpenCV model files into a directory and refuses any file whose SHA-256 differs."""

import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.models import MODELS, sha256_of  # noqa: E402


def main(target: str) -> None:
    directory = Path(target)
    directory.mkdir(parents=True, exist_ok=True)
    for model in MODELS:
        path = directory / model.name
        if path.is_file() and sha256_of(path) == model.sha256:
            print(f"{model.name}: present, SHA-256 verified")
            continue
        partial = path.with_suffix(".partial")
        with urllib.request.urlopen(model.url, timeout=120) as response, partial.open("wb") as out:  # noqa: S310
            while block := response.read(1 << 20):
                out.write(block)
        if sha256_of(partial) != model.sha256:
            partial.unlink()
            raise SystemExit(f"{model.name}: SHA-256 mismatch, refused")
        partial.replace(path)
        print(f"{model.name}: fetched, SHA-256 verified ({model.license})")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "models")
