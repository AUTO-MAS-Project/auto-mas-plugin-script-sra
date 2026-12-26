"""由宿主选择 Windows 桌面，目标会话只在临时副本中运行 CLI。"""

from __future__ import annotations

from contextlib import ExitStack, contextmanager
from dataclasses import replace
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory

from auto_mas_core import ScriptEntry
from auto_mas_core.adapters.script import (
    ExecutionSessionCheckContext,
    ExecutionSessionCheckReason,
)

from . import cli
from .binding import binding_complete
from .cli import SRACliError, session_command, split_arguments
from .config import SRAConfig
from .profiles import (
    DEFAULT_SELECTION,
    FILES,
    current_plan,
    desktop_workspace,
    exclusive,
    read,
    split,
    write,
)


def cli_prefix_supported(config: SRAConfig) -> bool:
    """支持官方 SRA-cli.exe（无附加参数）或直接配置的 python.exe + main.py。"""
    instance = config.runtime
    if not instance.exe_path:
        return False
    exe_name = instance.exe_path.name.lower()
    args = split_arguments(instance.arguments)
    if not args and exe_name in {"sra.exe", "sra-cli.exe"}:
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
        or not binding_complete(config.game)
        or not cli_prefix_supported(config)
    ):
        return "unsupported_config"
    return None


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
        yield read(path)
    finally:
        handle.Close()


@contextmanager
def local_workspace(
    config: SRAConfig,
    *,
    worker: bool,
    running: bool,
    has_main: bool = False,
    view_only: bool = False,
):
    """编辑只在主桌面执行。运行副本只改变本次子进程的 APPDATA。"""
    root = cli.app_data_directory()
    if not root.is_absolute():
        raise SRACliError("无法定位当前 Windows 用户的 SRA 目录")
    with ExitStack() as stack:
        if worker:
            if config.instance.run_mode != "cli" or not cli_prefix_supported(config):
                raise SRACliError(
                    "非主会话仅支持 SRA 本地命令行，不能使用 HTTP 服务或自定义命令"
                )
            stack.enter_context(exclusive(root / ".mas.lock"))
            # 目标桌面的登录字段不能写回 MAS 的账号存档。
            seed = {}
            if not has_main:
                # 主桌面异常退出的工作副本可能属于另一个账号，不能拿来初始化。
                if (root / ".mas-original").exists():
                    raise SRACliError("请先在主桌面恢复上次中断的 SRA 配置")
                _, _, current = current_plan(root)
                seed, _ = split(current)
        else:
            path, seed = stack.enter_context(
                desktop_workspace(view_only=view_only, running=running)
            )
            if not running:
                yield path, seed, None
                return

        settings = {}
        if (root / "settings.json").exists():
            with _locked_json(root / "settings.json") as source:
                settings = source
        isolated = _prepare_settings(settings, worker=worker)
        if not worker and not isolated:
            yield path, seed, None
            return
        command = session_command(config.runtime)
        temp = Path(
            stack.enter_context(
                TemporaryDirectory(
                    dir=root, prefix=".mas-run-", ignore_cleanup_errors=True
                )
            )
        )
        data = temp / "SRA"
        path = data / "configs" / FILES["main"]
        # 游戏继承 APPDATA 后，显卡驱动可能仍占用缓存。先单独清理敏感文件，失败必须上报。
        stack.callback((data / "settings.json").unlink, missing_ok=True)
        stack.callback(path.unlink, missing_ok=True)
        write(data / "settings.json", settings)
        write(data / "cache.json", DEFAULT_SELECTION)
        yield path, seed, replace(command, app_data=temp)


def _prepare_settings(settings: dict, *, worker: bool) -> bool:
    changed = False
    for key in ("general", "General"):
        if key not in settings:
            continue
        general = settings[key]
        if not isinstance(general, dict):
            raise SRACliError("SRA 通用设置格式无效")
        if worker and any(
            general.get(flag, False) is not False
            for flag in (
                "cloudGame.enabled",
                "isCloudGameEnabled",
                "cloudGame.direct",
                "isCloudDirectEnabled",
            )
        ):
            raise SRACliError("非主会话仅支持本地游戏，请关闭 SRA 云游戏")
        if general.get("isRetryOnTaskFailure"):
            general["isRetryOnTaskFailure"] = False
            changed = True

    return changed
