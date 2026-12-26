"""组合账号的临时覆写。凭据不进入命令行、日志或共享存档。"""

from __future__ import annotations

import base64
from collections.abc import Callable
from pathlib import Path

from .cli import SRACliError
from .config import (
    EchoChoice,
    SRASchedule,
    SRAUserConfig,
    StrategyChoice,
)
from .schedule import SERVERS, Step, Task, power_rows

type Patch = dict[str, dict[str, object]]


def base_options(user: SRAUserConfig, game_path: Path | None) -> Patch:
    """每个账号独立启动，原方案中的电源、登出和退出应用选项均不执行。"""
    channel, region, _ = SERVERS[user.info.server]
    login: dict[str, object] = {"game.channel": channel}
    if region is not None:
        login["game.server"] = region
    username, password = user.info.id.strip(), user.info.password
    if bool(username) != bool(password):
        raise SRACliError("账号 ID 和密码需同时填写，或同时留空沿用 SRA 登录设置")
    if username:
        login.update(
            username=username,
            password=password,
            autologin=True,
            relogin=True,
            loginMethod=0,
        )
    if game_path is not None:
        login.update({"game.useGlobalPath": False, "game.path": str(game_path)})
    return {
        "startGame": {"enabled": True, **login},
        "missionAccomplished": {
            "enabled": True,
            "exitGame": True,
            "exitApp": False,
            "logoff": False,
            "logout": False,
            "shutdown": False,
            "sleep": False,
        },
    }


def echo_options(settings: SRASchedule) -> Patch:
    """周常与日常共用 SRA 的开拓力入口，周常副本只提交这一关。"""
    if settings.echo_stage == "{}":
        raise SRACliError("请在任务配置的历战余响中选择挑战关卡")
    level = EchoChoice.model_validate_json(settings.echo_stage)
    return {
        "trailblazePower": {
            "enabled": True,
            "tasklist": [
                {
                    "id": "echo_of_war",
                    "name": level.category,
                    "level": level.id,
                    "levelName": level.name,
                    "count": settings.echo_count,
                    "runtimes": 1,
                    "autoDetect": False,
                }
            ],
            "useAssistant": settings.echo_assistant,
            "useBuildTarget": False,
            "activity.enabled": False,
            "replenish.enabled": False,
        }
    }


def cosmic_options(settings: SRASchedule) -> dict[str, object]:
    if not (settings.divergent or settings.currency):
        raise SRACliError("请至少选择一种旷宇纷争玩法")
    options: dict[str, object] = {
        "currencyWars.enabled": settings.currency,
        "divergentUniverse.enabled": settings.divergent,
    }
    if settings.divergent:
        options.update(
            {
                "divergentUniverse.mode": {"single": 0, "full": 1}[
                    settings.divergent_mode
                ],
                "divergentUniverse.runtimes": settings.divergent_runs,
                "divergentUniverse.useTechnique": settings.divergent_technique,
                "pointRewards.enabled": settings.divergent_limit,
            }
        )
    if settings.currency:
        if settings.currency_strategy == "{}":
            raise SRACliError("请在任务配置的货币战争中选择攻略")
        strategy = StrategyChoice.model_validate_json(settings.currency_strategy)
        options.update(
            {
                "currencyWars.mode": {"standard": 0, "overclock": 1}[
                    settings.currency_mode
                ],
                "currencyWars.difficulty": {"lowest": 0, "highest": 1, "current": 2}[
                    settings.currency_difficulty
                ],
                "currencyWars.runtimes": settings.currency_runs,
                "currencyWars.strategy": strategy.file,
                "currencyWars.strategyIndex": strategy.index,
                "currencyWars.pointRewards": settings.currency_limit,
            }
        )
    return options


def runtime_options(
    user: SRAUserConfig, steps: list[Step], game_path: Path | None
) -> Patch:
    tasks = {step.task for step in steps if step.profile == "main"}
    options = base_options(user, game_path) if tasks & {Task.START, Task.RUN} else {}
    if not user.info.if_quick_config:
        return options
    settings = user.schedule
    if Task.POWER in tasks:
        options["trailblazePower"] = {
            "tasklist": power_rows(settings),
            "useAssistant": settings.use_assistant,
            "useBuildTarget": settings.build_target,
            "activity.enabled": settings.double_event,
        }
    if Task.REWARDS in tasks:
        options["receiveRewards"] = {
            "rewards.assignments": settings.assignments,
            "rewards.dailyTraining": settings.training,
            "rewards.mail": settings.mail,
            "rewards.namelessHonor": settings.honor,
            "rewards.giftOfOdyssey": settings.odyssey,
            "rewards.trailblazeProfile": settings.profile,
        }
    if Task.COSMIC in tasks:
        options["cosmicStrife"] = cosmic_options(settings)
    return options


def local_credential(text: str) -> str:
    # SRA 本机登录绑定当前 Windows 用户，宿主存档工具使用的是机器范围。
    try:
        import win32crypt

        blob = win32crypt.CryptProtectData(
            text.encode("utf-8"), None, None, None, None, 0
        )
        if not blob:
            raise ValueError
        return base64.b64encode(blob).decode("ascii")
    except Exception:
        raise SRACliError("无法为当前 Windows 用户加密 SRA 登录凭据") from None


def merge_options(
    data: dict, patch: Patch | None, credential: Callable[[str], str]
) -> dict:
    """按分区合并点号字段。仅加密本次覆写的凭据，已有密文原样保留。"""
    result = dict(data)
    for section, fields in (patch or {}).items():
        current = data.get(section, {})
        if not isinstance(current, dict):
            raise SRACliError(f"SRA 配置分区 {section} 格式无效")
        merged = {**current, **fields}
        if section == "startGame":
            for key in ("username", "password"):
                if key in fields:
                    merged[key] = credential(str(fields[key]))
        result[section] = merged
    return result
