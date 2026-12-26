"""将锁内的托管和账号配置展开为 SRA 公开单任务，不生成或修改原生配置。"""

import json
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from enum import StrEnum
from typing import Literal

from auto_mas_core import TagItem
from auto_mas_core.execution_session import is_worker

from .config import SRAConfig, SRASchedule, SRAUserConfig

# SRA 公开的 game.channel、game.server 以及各区服固定 UTC 偏移。
SERVERS = {
    "cn": (0, None, 8),
    "bilibili": (1, None, 8),
    "asia": (2, 0, 8),
    "europe": (2, 1, 1),
    "america": (2, 2, -5),
    "tw_hk_mo": (2, 3, 8),
}
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


class Task(StrEnum):
    RUN = "run"
    START = "StartGameTask"
    POWER = "TrailblazePowerTask"
    REWARDS = "ReceiveRewardsTask"
    COSMIC = "CosmicStrifeTask"
    FINISH = "MissionAccomplishTask"


Profile = Literal["main", "echo"]
TERMINAL_STATES = {"completed", "failed", "stopped"}


@dataclass(frozen=True)
class Outcome:
    """CLI 和 Server 仅接受 SRA 明确返回的任务终态。"""

    state: str
    error: str = ""


@dataclass(frozen=True)
class Step:
    label: str
    task: Task
    profile: Profile = "main"
    # 仅在对应单任务成功后保存，不能把整次账号成功当作周任务完成。
    stamp: str = ""

    def time_limit(self, run: SRAConfig.RunFields) -> int:
        if self.task == Task.RUN:
            return run.hard_time_limit
        return run.weekly_time_limit if self.stamp else run.routine_time_limit

    async def record_weekly_success(self, user: SRAUserConfig) -> None:
        if not self.stamp:
            return
        if self.profile == "echo":
            user.progress.echo = self.stamp
        else:
            user.progress.cosmic = self.stamp
        # 在下一项开始前提交，后续失败或停止也不会重复执行本周已完成的任务。
        await user.commit()


START_GAME = Step("启动游戏与切号", Task.START)
EXIT_GAME = Step("退出游戏", Task.FINISH)


def game_day(now: datetime, server: str) -> date:
    offset = SERVERS[server][2]
    return now.astimezone(timezone(timedelta(hours=offset - 4))).date()


def game_week(day: date) -> str:
    return (day - timedelta(days=day.weekday())).isoformat()


def done_this_week(stamp: str, server: str) -> bool:
    return stamp.partition("/")[0] == game_week(
        game_day(datetime.now().astimezone(), server)
    )


def account_tags(user: SRAUserConfig) -> list[TagItem]:
    """从本账号的排期与已提交的进度生成摘要，不读取 SRA 存档。"""
    # 账号标签仅供宿主展示，执行器没有 I18n 服务。
    if is_worker():
        return []
    from auto_mas_core.host.core import I18n

    info, settings, progress = user.info, user.schedule, user.progress
    day = game_day(datetime.now().astimezone(), info.server)
    tags: list[TagItem] = []

    def add(key: str, color: str, **values) -> None:
        text = I18n.plugin_text("sra_adapter", "summary." + key)
        tags.append(TagItem(text=text.format(**values), color=color))

    key, color = {
        "完成": ("success", "green"),
        "异常": ("failure", "red"),
        "已取消": ("cancelled", "orange"),
    }.get(info.last_result, ("unknown", "default"))
    add(key, color)
    add("today", "blue", count=progress.count if progress.day == day.isoformat() else 0)
    days = info.remained_day
    if days == -1:
        add("unlimited", "green")
    else:
        add(
            "remaining",
            "red" if days == 0 else "orange" if days <= 7 else "green",
            count=days,
        )
    if info.if_quick_config:
        if settings.power:
            add("power", "purple", count=len(power_rows(settings)))
        if settings.rewards:
            add("rewards", "blue")
        for field in ("echo", "cosmic"):
            start = getattr(settings, field + "_day")
            if start == "off":
                continue
            if getattr(progress, field).partition("/")[0] == game_week(day):
                state, color = "done", "green"
            elif day.weekday() < WEEKDAYS.index(start):
                state, color = "later", "default"
            else:
                state, color = "due", "orange"
            add(field + "_" + state, color)
    if (note := info.notes.strip()) and note != "无":
        add("notes", "default", note=note)
    return tags


def power_rows(settings: SRASchedule) -> list[dict]:
    rows = json.loads(settings.power_stages)
    if settings.echo_day != "off":
        return [row for row in rows if row["id"] != "echo_of_war"]
    return rows


async def record_success(user: SRAUserConfig, day: str, count: int) -> None:
    """一次整轮成功记一次代理，游戏日首次成功才扣减剩余天数。"""
    if not count and user.info.remained_day > 0:
        user.info.remained_day -= 1
    user.progress.day = day
    user.progress.count = count + 1
    await user.commit()


def build_steps(user: SRAUserConfig, now: datetime) -> tuple[list[Step], list[str]]:
    if not user.info.if_quick_config:
        return [Step("SRA 默认配置", Task.RUN)], []
    schedule = user.schedule
    day = game_day(now, user.info.server)
    week = game_week(day)
    steps: list[Step] = []
    skipped: list[str] = []

    def weekly(
        label: str, start: str, task: Task, last: str, profile: Profile = "main"
    ) -> None:
        if start == "off":
            return
        if day.weekday() < WEEKDAYS.index(start):
            skipped.append(f"{label}：未到起始日")
        elif last.partition("/")[0] == week:
            skipped.append(f"{label}：本周已执行")
        else:
            steps.append(Step(label, task, profile, week))

    weekly("历战余响", schedule.echo_day, Task.POWER, user.progress.echo, "echo")
    if schedule.power:
        steps.append(Step("开拓力", Task.POWER))
    if schedule.rewards:
        steps.append(Step("日常与奖励", Task.REWARDS))
    weekly(
        "旷宇纷争",
        schedule.cosmic_day,
        Task.COSMIC,
        user.progress.cosmic,
    )
    if steps:
        steps.insert(0, START_GAME)
        steps.append(EXIT_GAME)
    return steps, skipped
