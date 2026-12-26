"""宿主负责设备租约，SRA 只接收当前账号已核实的本机游戏路径。"""

from __future__ import annotations

import os
from ipaddress import ip_address
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import psutil
from auto_mas_core import AccountGameBinding, DeviceHandle, GameBinding, config_manager
from auto_mas_core.host.config import NodeState
from auto_mas_core.host.core import GameManager
from pydantic import ValidationInfo, field_validator

if TYPE_CHECKING:
    from .config import SRAConfig, SRAUserConfig


def compatible(game) -> bool:
    return (
        game is not None
        and game.info.type == "client"
        and GameManager.game_type_key(game) == "win_process"
    )


def _allowed(value, script, account: bool) -> bool:
    if value == "-":
        return True
    if value == "@parent":
        if not account or not script or script.game.game_id == "-":
            return False
        value = script.game.game_id
    elif account and script and str(value) == str(script.game.game_id):
        # 托管已订阅该客户端，账号使用继承选项。
        return False
    return compatible(config_manager.get_collection("games").get(value))


def filter_targets(hints, script, *, account: bool):
    for hint in hints.get("game", ()):
        if hint["field"] == "game_id":
            hint["options"] = [
                option
                for option in hint.get("options") or ()
                if option["value"] != "-" and _allowed(option["value"], script, account)
            ]
    return hints


def _check_target(value, info: ValidationInfo):
    entry = (info.context or {}).get("entry")
    if entry is not None and entry.activation_state == NodeState.ACTIVE:
        account = isinstance(entry.game, AccountGameBinding)
        script = entry.parent.parent if account and entry.parent is not None else entry
        if not _allowed(value, script, account):
            raise ValueError("请选择 Windows 进程客户端，使用托管的游戏时请选择继承")
    return value


class ScriptTarget(GameBinding):
    _check_game = field_validator("game_id")(_check_target)


class AccountTarget(AccountGameBinding):
    _check_game = field_validator("game_id")(_check_target)

    @field_validator("device_id", mode="before")
    @classmethod
    def normalize_device(cls, value, info: ValidationInfo):
        return "-" if info.data.get("game_id") in ("-", "@parent") else value


def server_host(url: str) -> str:
    from .cli import SRACliError

    try:
        address = urlsplit(url.strip())
        if (
            address.scheme in {"http", "https"}
            and address.hostname
            and address.username is None
        ):
            return address.hostname
    except ValueError:
        pass
    raise SRACliError("请填写有效的 SRA 服务地址")


def local_host(host: str) -> bool:
    try:
        address = ip_address(host)
    except ValueError:
        return host.rstrip(".") == "localhost"
    return address.is_loopback or address.is_unspecified


def is_remote(script: SRAConfig) -> bool:
    return script.instance.run_mode == "server" and not local_host(
        server_host(script.server.url)
    )


def binding_complete(target: GameBinding | AccountGameBinding) -> bool:
    return (
        not target.unavailable_reason
        and target.game_id not in ("-", "@parent")
        and target.device_id != "-"
    )


def bound_path(
    script: SRAConfig, user: SRAUserConfig | None, device: DeviceHandle | None
) -> Path | None:
    """托管与账号分别核对宿主交付的设备，只有异机 Server 不使用本机路径。"""
    from .cli import SRACliError

    parent = script.game
    binding = user.game if user is not None else parent
    if parent.unavailable_reason or binding.unavailable_reason:
        raise SRACliError("游戏绑定已失效，请重新选择游戏与设备")
    if is_remote(script):
        if parent.game_id != "-" or binding.game_id != "-" or device is not None:
            raise SRACliError(
                "远程 SRA 无法使用本机游戏绑定，请取消绑定并在远端配置游戏"
            )
        return None
    if not binding_complete(parent):
        raise SRACliError("请先在托管设置中选择游戏和设备")
    target = parent if binding.game_id == "@parent" else binding
    if not binding_complete(target):
        raise SRACliError("请在账号设置中选择游戏和设备，或继承托管")
    if device is None:
        raise SRACliError("所选游戏未取得设备，请在游戏与设备中选择实例")
    game = device.control.config
    if game.uid != target.game_id or device.device_uid != target.device_id:
        raise SRACliError("本次设备与游戏绑定不一致，请重新选择游戏和设备")
    if not compatible(game) or not getattr(game.info, "path", None):
        raise SRACliError("请选择配置了游戏程序路径的 Windows 进程客户端")
    path = Path(game.info.path)
    if not path.is_file():
        raise SRACliError("绑定的游戏程序不存在，请检查游戏管理中的路径")
    return path


def check_game(path: Path | None, *, closed: bool) -> None:
    """SRA 按进程名查找游戏，发现其他 Windows 会话或客户端时禁止继续发命令。"""
    from .cli import SRACliError

    if os.name != "nt":
        return
    import pywintypes
    import win32ts

    found = False
    for proc in psutil.process_iter(["name"]):
        name = (proc.info["name"] or "").casefold()
        if "starrail.exe" not in name and not (path and name == path.name.casefold()):
            continue
        if name != "starrail.exe" and not (path and name == path.name.casefold()):
            raise SRACliError("检测到与游戏同名的其他进程，已停止操作")
        if closed:
            raise SRACliError(
                "星穹铁道仍在运行，已停止交接以避免串号，请退出游戏后重试"
            )
        try:
            if found or win32ts.ProcessIdToSessionId(
                proc.pid
            ) != win32ts.ProcessIdToSessionId(os.getpid()):
                raise SRACliError(
                    "检测到多个游戏进程或其他 Windows 会话的游戏，已停止操作"
                )
            if path and not path.samefile(proc.exe()):
                raise SRACliError("运行中的游戏与本账号绑定的客户端不一致，已停止操作")
        except (pywintypes.error, psutil.Error, OSError):
            raise SRACliError("无法核实游戏所属桌面或路径，已停止操作") from None
        found = True
