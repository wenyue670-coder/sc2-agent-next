"""Persistent user configuration for the first-run setup wizard."""

from __future__ import annotations

import contextlib
import json
import logging
import os
import subprocess
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config.json"
# The API key does not belong next to the code: config.json sits in the project directory
# as plain text. Keep it in the per-user profile instead, written atomically and with the
# file permissions tightened to the current user (006 P0-1).
_PROFILE_ROOT = (
    Path(os.environ["LOCALAPPDATA"]) if os.name == "nt" and os.environ.get("LOCALAPPDATA") else Path.home() / ".config"
)
CREDENTIALS_PATH = _PROFILE_ROOT / "sc2_agent_next" / "credentials.json"


@dataclass(slots=True)
class UserConfig:
    """玩家在设置页保存、重启后生效的本地配置（ADR-0037）。"""

    sc2_path: str = ""
    race: str = "terran"
    strategy_ref: str = ""
    group_type_ref: str = "terran/scv"
    macro_enabled: bool = False
    macro_interval: float = 2.0
    # 0 means "no time limit". The setup form used to persist 120 by default, which
    # would silently cut every normal game short once saved values start applying.
    game_seconds: int = 0
    overlay: bool = False
    api_key: str = ""
    openai_base_url: str = ""
    llm_model: str = ""


def default_config() -> UserConfig:
    """全新默认配置——所有字段都用 UserConfig 的默认值。"""
    return UserConfig()


def _atomic_write_text(path: Path, text: str) -> None:
    """Write through a same-directory temp file so a crash cannot truncate the file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", suffix=".tmp", delete=False, newline="\n"
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        if tmp_path is not None:
            with contextlib.suppress(OSError):
                tmp_path.unlink()
        raise


def _tighten_permissions(path: Path) -> None:
    """Best effort: only the current user should be able to read the stored key.

    A restricted token can make icacls fail; that must not lose the key, so the failure is
    a warning rather than an exception.
    """
    if os.name != "nt":
        with contextlib.suppress(OSError):
            path.chmod(0o600)
        return
    user = os.environ.get("USERNAME")
    if not user:
        return
    result = subprocess.run(
        ["icacls", str(path), "/inheritance:r", "/grant:r", f"{user}:F"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    if result.returncode != 0:
        logger.warning("could not restrict permissions on %s (icacls exit %s)", path, result.returncode)


def load_api_key() -> str:
    """The stored API key, or an empty string when there is none or it is unreadable."""
    if not CREDENTIALS_PATH.exists():
        return ""
    try:
        data = json.loads(CREDENTIALS_PATH.read_text(encoding="utf-8"))
    except Exception:
        logger.warning("could not read %s; ignoring the stored key", CREDENTIALS_PATH, exc_info=True)
        return ""
    key = data.get("api_key") if isinstance(data, dict) else None
    return key if isinstance(key, str) else ""


def save_api_key(api_key: str) -> None:
    """Persist the secret outside the project, then tighten its permissions."""
    _atomic_write_text(CREDENTIALS_PATH, json.dumps({"api_key": api_key}, ensure_ascii=False, indent=2) + "\n")
    _tighten_permissions(CREDENTIALS_PATH)


def load_config() -> UserConfig:
    """读取本地配置；文件损坏时记日志并回退默认值（回退必须可见）。"""
    if not CONFIG_PATH.exists():
        return default_config()
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception:
        # Silently reverting to defaults hides a corrupt file: since ADR-0037 these
        # values decide how the game starts, so losing them must be visible.
        logger.warning("could not read %s; falling back to defaults", CONFIG_PATH, exc_info=True)
        return default_config()
    cfg = default_config()
    for key in asdict(cfg):
        if key in data:
            setattr(cfg, key, data[key])
    # The credentials file wins over a legacy plaintext key left in config.json.
    stored_key = load_api_key()
    if stored_key:
        cfg.api_key = stored_key
    return cfg


@dataclass(slots=True, frozen=True)
class StartupSettings:
    """What run.py actually launches with, after CLI args and saved config are merged."""

    race: str
    group_type_ref: str
    strategy_ref: str | None
    macro_enabled: bool
    macro_interval: float
    game_seconds: int | None
    overlay: bool


def resolve_startup_settings(
    saved: UserConfig,
    *,
    race: str | None = None,
    group_type_ref: str | None = None,
    strategy_ref: str | None = None,
    macro: bool = False,
    no_macro: bool = False,
    macro_interval: float | None = None,
    game_seconds: int | None = None,
    overlay: bool = False,
) -> StartupSettings:
    """Merge explicit CLI arguments over the values saved by the setup page (ADR-0037).

    Rules:

    - An explicit CLI value always wins; None means "the player did not pass it".
    - no_macro beats macro, so a script can always force auto-macro off.
    - strategy_ref treats an empty value as "do not auto-execute" (the form first
      option) and normalises it to None for LivePipelineConfig.
    - game_seconds treats a non-positive saved value as "no limit", so a player who
      never asked for a timed game cannot be given one by a form default.
    """
    resolved_strategy: str | None = strategy_ref if strategy_ref is not None else saved.strategy_ref
    if not resolved_strategy:
        resolved_strategy = None

    if no_macro:
        resolved_macro = False
    elif macro:
        resolved_macro = True
    else:
        resolved_macro = saved.macro_enabled

    if game_seconds is not None:
        resolved_seconds: int | None = game_seconds
    elif saved.game_seconds > 0:
        resolved_seconds = saved.game_seconds
    else:
        resolved_seconds = None

    return StartupSettings(
        race=race if race is not None else saved.race,
        group_type_ref=group_type_ref if group_type_ref is not None else saved.group_type_ref,
        strategy_ref=resolved_strategy,
        macro_enabled=resolved_macro,
        macro_interval=macro_interval if macro_interval is not None else saved.macro_interval,
        game_seconds=resolved_seconds,
        overlay=overlay or saved.overlay,
    )


def save_config(config: UserConfig) -> None:
    """Persist settings atomically; the API key goes to the credentials file, not config.json."""
    data = asdict(config)
    api_key = str(data.pop("api_key", "") or "")
    _atomic_write_text(CONFIG_PATH, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    if api_key:
        save_api_key(api_key)
