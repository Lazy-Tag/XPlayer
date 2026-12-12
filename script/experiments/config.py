import os
from pathlib import Path
from typing import Dict, List, Tuple

SCRIPT_DIR = Path(__file__).resolve().parents[1]
PROJECT_ROOT = SCRIPT_DIR.parent
TRACE_REPOSITORY = PROJECT_ROOT / "third_party" / "short-video_streaming_trace_set"
TRACE_SET_DIR = TRACE_REPOSITORY / "trace_set"
VIDEO_RESOURCE_DIR = PROJECT_ROOT / "video_resources"
GAMORA_TRAINING_DIR = SCRIPT_DIR / "gamora_training"
DEFAULT_GAMORA_MODEL = PROJECT_ROOT / "models" / "gamora" / "policy.pt"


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


LOSS_RATES: List[float] = [0.0, 0.01, 0.02, 0.03, 0.04, 0.05]

LINK_BUFFER_SIZES: List[int] = [1, 2, 3, 4, 5]
LINK_BUFFER_SIZE_DEFAULT = 1

MAX_RECV_WINDOWS: List[int] = [1, 2, 4, 8, 16]
MAX_RECV_WINDOW_DEFAULT = 16

ACK_K_PARAMS: List[float] = [
    0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0
]
ACK_K_DEFAULT = 0.5

HORIZONS: List[int] = [1, 2, 3, 4, 5]
HORIZON_DEFAULT = 3

SMDP_KS: List[int] = [2, 3, 4, 5]
SMDP_K_DEFAULT = 3
SMDP_RUN_INTERVALS_MS: List[int] = [10, 20, 50, 100, 200, 500, 1000]
SMDP_RUN_INTERVAL_DEFAULT_MS = 100
PLAY_VIDEO_COUNT = 10

AMPHI_MIN_PLAY_PROBS: List[float] = [0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9]
AMPHI_MIN_PLAY_PROB_DEFAULT = 0.2

FAST_SWIPE_DEFAULT = 4.0
MIN_TRACE_TOTAL_BPS = 1_000_000

MODE_GROUPS = {
    0: ["Amphi"],
    1: [
        "Dashlet-MinRTT", "Dashlet-XLINK", "Dashlet-Chorus",
        "DeLoad-MinRTT", "DeLoad-XLINK", "DeLoad-Chorus",
        "Gamora-MinRTT", "Gamora-XLINK", "Gamora-Chorus",
        "Amphi",
    ],
    2: ["RU", "MS", "MS+DS", "MS+DS+AS"],
    3: ["Dashlet", "DeLoad", "Gamora", "Amphi-S"],
    4: ["MS+DS"],
    5: ["Dashlet-XLINK", "DeLoad-XLINK", "Gamora-XLINK", "Amphi"],
    6: ["Dashlet-Chorus", "DeLoad-Chorus", "Gamora-Chorus", "Amphi"],
}

MODES: List[Tuple[str, Dict[str, str]]] = [
    ("Equal",       {"-M": "", "-R": "2", "-Q": "equal"                              }),
    ("RU",          {"-M": "", "-R": "2", "-Q": "ru"                                 }),
    ("MS",          {"-M": "", "-R": "2", "-Q": "amphi"                              }),
    ("MS+DS",       {"-M": "", "-R": "2", "-Q": "amphi", "-Y": ""                    }),
    ("MS+AS",       {"-M": "", "-R": "2", "-Q": "amphi",           "-P": "", "-X": ""}),
    ("MS+DS+AS",    {"-M": "", "-R": "2", "-Q": "amphi", "-Y": "", "-P": "", "-X": ""}),

    ("Amphi",       {"-M": "", "-R": "2", "-Q": "amphi", "-Y": "", "-P": "", "-X": ""}),
    ("Amphi-S",     {                     "-Q": "amphi"                              }),

    ("Dashlet",        {                     "-Q": "dashlet"}),
    ("Dashlet-MinRTT", {"-M": "",            "-Q": "dashlet"}),
    ("Dashlet-XLINK",  {"-M": "", "-R": "2", "-Q": "dashlet"}),
    ("Dashlet-Chorus", {"-M": "", "-R": "2", "-Q": "dashlet"}),

    ("DeLoad",        {                     "-Q": "deload"}),
    ("DeLoad-MinRTT", {"-M": "",            "-Q": "deload"}),
    ("DeLoad-XLINK",  {"-M": "", "-R": "2", "-Q": "deload"}),
    ("DeLoad-Chorus", {"-M": "", "-R": "2", "-Q": "deload"}),

    ("Oracle",        {                     "-Q": "oracle"}),
    ("Oracle-MinRTT", {"-M": "",            "-Q": "oracle"}),
    ("Oracle-XLINK",  {"-M": "", "-R": "2", "-Q": "oracle"}),
    ("Oracle-Chorus", {"-M": "", "-R": "2", "-Q": "oracle"}),

    ("Gamora",        {                     "-Q": "gamora"}),
    ("Gamora-MinRTT", {"-M": "",            "-Q": "gamora"}),
    ("Gamora-XLINK",  {"-M": "", "-R": "2", "-Q": "gamora"}),
    ("Gamora-Chorus", {"-M": "", "-R": "2", "-Q": "gamora"}),
]

# Chorus only changes the server-side path scheduler. All other server options
# remain identical to SERVER_ARGS acroMS modes.
SERVER_MODE_OVERRIDES: Dict[str, Dict[str, str]] = {
    "Dashlet-Chorus": {"-s": "chorus"},
    "DeLoad-Chorus": {"-s": "chorus"},
    "Oracle-Chorus": {"-s": "chorus"},
    "Gamora-Chorus": {"-s": "chorus"},
}

FIXED_BBB_LADDER_BPS: Tuple[int, ...] = (
    300_000,
    750_000,
    1_200_000,
    1_850_000,
    2_850_000,
    4_300_000,
)
DEFAULT_BBB_DATASET_ROOT = os.path.join(
    VIDEO_RESOURCE_DIR, "bbb", "default")
TRAINING_BBB_DATASET_ROOT = os.path.join(
    VIDEO_RESOURCE_DIR, "bbb", "training")
BBB_CHUNK_DATASET_DIR = os.path.join(
    VIDEO_RESOURCE_DIR, "bbb", "chunks")
BBB_CHUNK_DURATIONS: Tuple[int, ...] = (1, 2, 3, 4, 5)
VIDEO_SOURCE_1080P_DIR = os.path.join(VIDEO_RESOURCE_DIR, "1080p")
VIDEO_FIXED_BBB_DIR = os.path.join(VIDEO_RESOURCE_DIR, "fixed-bbb")
VIDEO_FIXED_BBB_IDS: Tuple[str, ...] = (
    "daily-dweebs",
    "caminandes-llamigos",
    "glass-half",
    "cosmos-laundromat",
    "big-buck-bunny",
    "spring",
    "singularity",
    "charge",
    "sintel-trailer",
    "coffee-run",
)
DEFAULT_VIDEO_RESOURCE_SWEEP: Tuple[str, ...] = (
    "bbb",
    "daily-dweebs",
    "charge",
    "coffee-run",
)
JELLYFIN_ARCHIVE_ROOT = os.path.join(
    VIDEO_RESOURCE_DIR, "archive", "jellyfin")

PACKAGED_DATASET_DIR = str(TRACE_REPOSITORY)

VIDEO_SERVER_ORIGIN = "https://100.64.0.1:8443"
DEFAULT_VIDEO_SET_DIR = "video_set"

CLIENT_ARGS: Dict[str, str] = {
    "-a": "100.64.0.1", "-p": "8443", "-l": "e",
    "-c": "c", "-s": "minrtt",
}

SERVER_ARGS: Dict[str, str] = {
    "-p": "8443", "-l": "e", "-c": "c",
    "-s": "minrtt", "-M": "", "-X": "", "-Y": "", "-R": "2",
}


def flatten_args(d: Dict[str, str]) -> List[str]:
    return [
        x
        for k, v in d.items()
        if v is not None
        for x in ([k, v] if v != "" else [k])
    ]
