"""非主会话只运行目标用户已有的、无需整机操作的本地 SRA 方案。"""

from __future__ import annotations

import json
import os
import re
from contextlib import ExitStack, contextmanager
from pathlib import Path, PureWindowsPath

from auto_mas_core import ScriptEntry
from auto_mas_core.adapters.script import (
    ExecutionSessionCheckContext,
    ExecutionSessionCheckReason,
)
from auto_mas_core.utils import get_logger

from .cli import SRACliError, cached_config_names, split_arguments
from .config import SRAConfig

logger = get_logger("SRA 会话")


def cli_prefix_supported(config: SRAConfig) -> bool:
    """支持官方 SRA-cli.exe（无附加参数）或直接配置的 python.exe + main.py。"""
    exe_name = PureWindowsPath(config.instance.exe_path.strip()).name.lower()
    args = split_arguments(config.instance.arguments)
    if exe_name == "sra-cli.exe" and not args:
        return True
    return (
        exe_name in {"python.exe", "python3.exe", "python"}
        and len(args) == 1
        and PureWindowsPath(args[0]).name.lower() == "main.py"
    )


def session_reason(
    config: ScriptEntry, context: ExecutionSessionCheckContext
) -> ExecutionSessionCheckReason | None:
    # 准入在主进程执行：不能据此读取目标 Windows 账号的文件或凭据。
    if (
        context.session.kind not in {"child_session", "local_user"}
        or not isinstance(config, SRAConfig)
        or config.instance.run_mode != "cli"
        or not cli_prefix_supported(config)
    ):
        return "unsupported_config"
    return None


def validate_plan_name(name: str) -> None:
    # 上游 -c 将 & 或 + 分成多个命令；包含 ".json" 时会将参数当文件路径。
    if (
        not re.fullmatch(r"[\w][\w ().\-]*", name)
        or ".json" in name.lower()
        or name.endswith((".", " "))
        or PureWindowsPath(name).is_reserved()
    ):
        raise SRACliError(
            "执行会话的 SRA 方案名不能是路径或含命令分隔符，请在 SRA 中重命名"
        )


@contextmanager
def _locked_json(path: Path):
    """Windows 共享读、不共享写和删除，避免 SRA 热重载时切到未核验的文件。"""
    import pywintypes
    import win32con
    import win32file

    try:
        handle = win32file.CreateFile(
            str(path),
            win32con.GENERIC_READ,
            win32con.FILE_SHARE_READ,
            None,
            win32con.OPEN_EXISTING,
            win32con.FILE_ATTRIBUTE_NORMAL,
            None,
        )
    except (OSError, pywintypes.error):
        raise SRACliError(
            "无法锁定目标 Windows 用户的 SRA 设置或方案，请先保存并结束编辑"
        ) from None
    try:
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            raise SRACliError("无法读取目标 Windows 用户的 SRA 设置或方案") from None
        if not isinstance(data, dict):
            raise SRACliError("目标 Windows 用户的 SRA 设置或方案格式无效")
        yield data
    finally:
        handle.Close()


@contextmanager
def session_plan(plan_name: str):
    """对目标用户的本地游戏模式作防误操作检查（云游戏/启动游戏/完成后操作），不把配置传回宿主。"""
    validate_plan_name(plan_name)
    profile = Path(os.environ.get("APPDATA", ""))
    if not profile.is_absolute() or plan_name not in cached_config_names():
        raise SRACliError(
            "目标 Windows 账号没有可确认的同名 SRA 方案，请先在该账号的 SRA 中保存"
        )
    root = profile / "SRA"
    with ExitStack() as stack:
        settings = stack.enter_context(_locked_json(root / "settings.json"))
        plan = stack.enter_context(
            _locked_json(root / "configs" / (plan_name + ".json"))
        )

        version = plan.get("version", plan.get("Version"))
        if version != 4:
            logger.warning(
                f"当前 SRA 方案版本（{version!r}）不是已核验的 v4，"
                "已跳过版本阻断并继续校验关键安全开关"
            )

        def is_off(group: object, *keys: str) -> bool:
            if not isinstance(group, dict):
                return False
            matched = [key for key in keys if key in group]
            if not matched:
                return False
            return all(group[key] is False for key in matched)

        def groups_off(
            data: dict, names: tuple[str, ...], keys: tuple[str, ...]
        ) -> bool:
            present = [data[name] for name in names if name in data]
            if not present:
                return False
            return all(is_off(group, *keys) for group in present)

        if (
            not groups_off(
                settings,
                ("general", "General"),
                ("cloudGame.enabled", "isCloudGameEnabled"),
            )
            or not groups_off(
                plan, ("startGame", "StartGame"), ("enabled", "isEnabled")
            )
            or not groups_off(
                plan,
                ("missionAccomplished", "MissionAccomplished"),
                ("enabled", "isEnabled"),
            )
        ):
            raise SRACliError(
                "非主会话仅支持本地已打开的游戏；请关闭云游戏、"
                "启动游戏任务和完成后操作，保存后重试"
            )
        yield
