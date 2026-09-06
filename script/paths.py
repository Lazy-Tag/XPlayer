"""Checkout-relative locations shared by experiments and validation."""

import os
from pathlib import Path


SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parent
TRACE_REPOSITORY = PROJECT_ROOT / "third_party" / "short-video_streaming_trace_set"
TRACE_SET_DIR = TRACE_REPOSITORY / "trace_set"
VIDEO_RESOURCE_DIR = SCRIPT_DIR / "video_resources"
MODEL_DIR = SCRIPT_DIR / "rl" / "models"
DEFAULT_GAMORA_MODEL_RELATIVE = Path("rl/models/gamora/policy.pt")
DEFAULT_GAMORA_MODEL = SCRIPT_DIR / DEFAULT_GAMORA_MODEL_RELATIVE


def resolve_legacy_model_path(value: str) -> Path:
    """Resolve the former top-level models directory without changing overrides."""
    path = Path(value)
    if path.exists():
        return path
    if path.is_absolute():
        try:
            suffix = path.relative_to(SCRIPT_DIR / "models")
        except ValueError:
            return path
    else:
        if not path.parts or path.parts[0] != "models":
            return path
        suffix = Path(*path.parts[1:])
    return MODEL_DIR / suffix


def build_dir() -> Path:
    value = Path(os.environ.get("XPLAYER_BUILD_DIR", "build")).expanduser()
    return value if value.is_absolute() else PROJECT_ROOT / value


def player_binary(variant: str = "release") -> Path:
    if variant not in ("release", "debug"):
        raise ValueError(f"unsupported player variant: {variant}")
    name = "player_debug" if variant == "debug" else "player"
    return build_dir() / "player" / name


def server_binary() -> Path:
    return build_dir() / "demo" / "demo_server"
