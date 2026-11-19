"""Download the pinned base and Meta-SecAlign weights and verify them.

Usage: uv run python -m training.fetch_models
"""

import hashlib
import json
import logging
import sys
from pathlib import Path

from huggingface_hub import snapshot_download

log = logging.getLogger(__name__)

MODELS_DIR = Path(__file__).resolve().parent.parent / "models"

# Base pinned to the exact revision the Meta-SecAlign merge used (see its merge_manifest.json).
BASE = ("meta-llama/Llama-3.1-8B-Instruct", "0e9e39f249a16976918f6564b8830bc894c89659")
# First author's standalone BF16 merge of facebook/Meta-SecAlign-8B@fb9b039.
DEFENDED = (
    "Sizhe-Chen/Llama-3.1-8B-Instruct-MetaSecAlign",
    "5ae69e7ba7fe1ff8b5cdd4f24eb6aad1c54c6794",
)

# Skip the 16 GB original/*.pth checkpoint in the base repo; GGUF conversion uses safetensors.
ALLOW = ["*.json", "*.safetensors", "*.jinja"]


def sha256_file(path: Path, chunk: int = 1 << 24) -> str:
    """Return the hex SHA-256 of a file, read in chunks."""
    h = hashlib.sha256()
    with path.open("rb") as f:
        while block := f.read(chunk):
            h.update(block)
    return h.hexdigest()


def verify_shards(model_dir: Path, manifest: dict) -> list[str]:
    """Check every weight shard listed in a merge manifest; return a list of problems."""
    problems = []
    for shard in manifest["weight_shards"]:
        path = model_dir / shard["path"]
        if not path.exists():
            problems.append(f"missing: {shard['path']}")
        elif (actual := sha256_file(path)) != shard["sha256"]:
            problems.append(
                f"sha256 mismatch: {shard['path']} ({actual} != {shard['sha256']})"
            )
    return problems


def fetch(repo_id: str, revision: str) -> Path:
    """Download one pinned repo snapshot into models/<name>."""
    dest = MODELS_DIR / repo_id.split("/")[-1]
    log.info("downloading %s@%s -> %s", repo_id, revision[:7], dest)
    snapshot_download(repo_id, revision=revision, local_dir=dest, allow_patterns=ALLOW)
    return dest


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    fetch(*BASE)
    defended = fetch(*DEFENDED)

    manifest = json.loads((defended / "merge_manifest.json").read_text())
    if manifest["base_model"]["revision"] != BASE[1]:
        log.error(
            "base revision %s does not match the merge's base %s",
            BASE[1],
            manifest["base_model"]["revision"],
        )
        return 1

    log.info(
        "verifying %d shards against merge_manifest.json",
        len(manifest["weight_shards"]),
    )
    if problems := verify_shards(defended, manifest):
        for p in problems:
            log.error(p)
        return 1
    log.info("ok: all shards match")
    return 0


if __name__ == "__main__":
    sys.exit(main())
