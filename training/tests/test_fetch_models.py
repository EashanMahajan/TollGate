import hashlib
from pathlib import Path

from training.fetch_models import verify_shards


def _manifest(entries: dict[str, str]) -> dict:
    return {"weight_shards": [{"path": p, "sha256": h} for p, h in entries.items()]}


def test_verify_shards_passes_matching_and_flags_bad_or_missing(tmp_path: Path) -> None:
    good, bad = tmp_path / "a.safetensors", tmp_path / "b.safetensors"
    good.write_bytes(b"weights")
    bad.write_bytes(b"tampered")

    manifest = _manifest(
        {
            "a.safetensors": hashlib.sha256(b"weights").hexdigest(),
            "b.safetensors": hashlib.sha256(b"original").hexdigest(),
            "c.safetensors": "0" * 64,
        }
    )

    problems = verify_shards(tmp_path, manifest)

    assert len(problems) == 2
    assert problems[0].startswith("sha256 mismatch: b.safetensors")
    assert problems[1] == "missing: c.safetensors"
