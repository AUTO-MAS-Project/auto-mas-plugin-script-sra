"""SRA 执行器：命令行方式直接运行本机 CLI，服务端方式交给 SRA Server 执行。"""

from __future__ import annotations

import asyncio
from datetime import datetime
from functools import partial

from auto_mas_core import (
    AutoProxyWorker,
    DeviceHandle,
    LogRecord,
    ModeWorker,
    ScriptConfigWorker,
    ScriptViewWorker,
    TaskMode,
    TaskUserItem,
    UserEntry,
    UserExpander,
)
from auto_mas_core.execution_session import is_worker
from auto_mas_core.host.models_schema import HistoryWrite
from auto_mas_core.host.utils import get_logger
from auto_mas_core.notify import Notify, NotifyPayload

from .binding import bound_path, check_game, is_remote
from .cli import SRACliError, run_plan
from .client import SRARequestError
from .config import SRAConfig, SRAUserConfig
from .history import Event, report_steps, save_history
from .overrides import echo_options, runtime_options
from .schedule import (
    EXIT_GAME,
    START_GAME,
    Outcome,
    Step,
    Task,
    build_steps,
    game_day,
    record_success,
)
from .workspace import Workspace, edit, workspace

logger = get_logger("SRA 账号")


class SRAWorker(AutoProxyWorker):
    """按账号运行 SRA 配置，并等待任务结束。"""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.events: list[Event] = []
        self.local_game = False
        self.game_path = None

    async def check(self) -> str | None:
        if not isinstance(self.user_config, SRAUserConfig):
            return "缺少已锁定的 SRA 账号配置"
        try:
            self.game_path = bound_path(
                self.expander.script_config, self.user_config, self.device
            )
        except SRACliError as error:
            return str(error)
        return None

    async def main_logic(self) -> None:
        user = self.user_config
        if not isinstance(user, SRAUserConfig):
            raise ValueError("缺少已锁定的 SRA 账号配置")
        config = self.expander.script_config
        now = datetime.now().astimezone()
        day = game_day(now, user.info.server).isoformat()
        count = user.progress.count if user.progress.day == day else 0
        limit = config.run.proxy_times_limit
        if limit and self.task_info.is_queue_task and count >= limit:
            await self._skip("今日代理次数已达上限")
            return
        steps, skipped = build_steps(user, now)
        for reason in skipped:
            await self._log(reason, status="跳过")
        if not steps:
            await self._skip("本次没有到期或启用的 SRA 任务")
            return

        minutes = config.run.hard_time_limit
        try:
            async with asyncio.timeout(minutes * 60 if minutes else None):
                completed = await self._run_account(config, user, steps)
        except TimeoutError:
            await self._fail(f"账号运行超过总时限 {minutes} 分钟")
        except (OSError, SRACliError, SRARequestError) as error:
            await self._fail(str(error))
        else:
            if completed:
                await record_success(user, day, count)
                await self.user_info.set_state(status="完成")

    async def _run_account(
        self, config: SRAConfig, user: SRAUserConfig, steps: list[Step]
    ) -> bool:
        # 运行副本不允许在缺少设备的情况下回退到 SRA 上次使用的客户端。
        if self.game_path is None:
            self.game_path = bound_path(config, user, self.device)
        options = runtime_options(user, steps, self.game_path)
        if (
            config.instance.run_mode == "server"
            and not config.server.access_token.strip()
        ):
            raise SRARequestError("服务端托管需要访问令牌")
        remote = is_remote(config)
        if remote and self.expander.remote_game_pending:
            raise SRARequestError("上一个账号未确认退出游戏，已停止远程账号交接")
        worker = is_worker()
        target = getattr(
            getattr(self.script_info, "info", None), "execution_session", None
        )
        if target is not None and (target.kind != "main") != worker:
            raise SRACliError("运行桌面与派发会话不一致，已停止执行")
        full = steps[0].task == Task.RUN
        if not remote and full:
            # 单独派发退出，交给 SRA 前再核对一次游戏所在的会话。
            options["missionAccomplished"]["enabled"] = False
            steps = [*steps, EXIT_GAME]
        self.local_game = not remote
        echo = (
            echo_options(user.schedule)
            if any(step.profile == "echo" for step in steps)
            else None
        )
        async with workspace(config, user, options=options, worker=worker) as ws:
            ws.echo = echo
            try:
                return await self._execute(steps, ws)
            finally:
                if remote and ws.client:
                    self.expander.remote_game_pending = ws.client.game_pending

    async def _log(self, text: str, *, status: str = "运行") -> None:
        now = datetime.now().astimezone()
        if status != "运行":
            level = {
                "完成": "success",
                "跳过": "skipped",
                "重试": "warning",
                "已取消": "info",
            }[status]
            self.events.append((level, text, now.timestamp()))
        await self.user_info.add_log_record(
            now, LogRecord(status=status, content=[text + "\n"])
        )

    async def _skip(self, reason: str) -> None:
        self.events.append(("skipped", reason, datetime.now().timestamp()))
        await self.expander.record_user_state(
            self.user_info, status="跳过", reason=reason
        )

    async def _fail(self, reason: str) -> None:
        # 上游错误可能包含回显。进入账号树、历史和通知前去除已知凭据。
        for value in (
            self.user_config.info.password,
            self.user_config.info.id.strip(),
            self.expander.script_config.server.access_token.strip(),
        ):
            if value:
                reason = reason.replace(value, "***")
        self.events.append(("failed", reason, datetime.now().timestamp()))
        await self.expander.record_user_state(
            self.user_info, status="异常", reason=reason
        )

    async def _execute(self, steps: list[Step], ws: Workspace) -> bool:
        """重试预算属于当前步骤。退出失败、状态不明或停止时均不可启动下一轮。"""
        limit = self.expander.script_config.run.run_times_limit
        for step in steps:
            for attempt in range(1, limit + 1):
                result = await self._run_step(step, ws, attempt)
                if result.state == "completed":
                    break
                if result.state == "stopped":
                    return False
                reason = f"{step.label}：{result.error or 'SRA 任务失败'}"
                if step.task == Task.FINISH:
                    await self._fail(reason)
                    return False
                if attempt < limit:
                    await self._log(
                        f"{step.label}：失败，将重启游戏后重试（{attempt + 1}/{limit}）",
                        status="重试",
                    )
                try:
                    cleanup = await self._attempt(EXIT_GAME, ws)
                except (SRACliError, SRARequestError, OSError) as error:
                    raise SRACliError(f"{reason}，退出游戏失败：{error}") from error
                if cleanup.state == "stopped":
                    return False
                if cleanup.state == "failed" or attempt == limit:
                    if cleanup.state == "failed":
                        reason += "，退出游戏失败"
                    await self._fail(reason)
                    return False
        return True

    async def _run_step(self, step: Step, ws: Workspace, attempt: int) -> Outcome:
        # START 和整套 Default 自带登录，其他任务重试前先用主配置登录。
        if attempt > 1 and step.task not in (Task.START, Task.RUN):
            login = await self._attempt(START_GAME, ws)
            if login.state == "failed":
                return Outcome(
                    "failed", f"重新登录失败：{login.error or 'SRA 任务失败'}"
                )
            if login.state == "stopped":
                return login
        return await self._attempt(step, ws, attempt)

    async def _attempt(
        self, step: Step, ws: Workspace, attempt: int | None = None
    ) -> Outcome:
        def cancelled() -> bool:
            return self.task_info.info.status == "cancelled"

        if cancelled():
            raise asyncio.CancelledError
        await ws.deploy(step.profile)
        config = self.expander.script_config
        run = config.run
        execute = (
            ws.client.run_plan
            if ws.client
            else partial(run_plan, config.runtime, command=ws.command)
        )
        last_unit = ""

        async def on_unit(unit: str) -> None:
            nonlocal last_unit
            if unit != last_unit:
                last_unit = unit
                await self._log(f"SRA：{unit}")

        if self.local_game:
            await asyncio.to_thread(
                check_game, self.game_path, closed=step.task in (Task.START, Task.RUN)
            )
        suffix = (
            f"（{attempt}/{run.run_times_limit}）"
            if attempt and step.task != Task.FINISH
            else ""
        )
        await self._log(f"SRA：{step.label}{suffix}")
        if cancelled():
            raise asyncio.CancelledError
        try:
            result = await execute(
                task=step.task,
                timeout_minutes=step.time_limit(run),
                is_cancelled=cancelled,
                on_unit=on_unit,
            )
        except (SRACliError, SRARequestError) as error:
            raise SRACliError(f"{step.label}：{error}") from error
        if result.state == "stopped":
            await self._log(f"{step.label}：已停止", status="已取消")
            await self.user_info.set_state(status="已取消")
        elif result.state == "completed":
            if self.local_game and step.task == Task.FINISH:
                await asyncio.to_thread(check_game, self.game_path, closed=True)
            await step.record_weekly_success(self.user_config)
            await self._log(f"{step.label}：完成", status="完成")
        return result

    async def finish(self) -> None:
        user = self.user_info
        state = user.info.status
        if self.cancelled or self.task_info.info.status == "cancelled":
            state = "已取消"
        if self.user_config is not None and state in ("完成", "异常", "已取消"):
            self.user_config.info.last_result = state
            await self.user_config.commit()
        logs = [entry.info for entry in user.logs.values()]
        await save_history(
            HistoryWrite(
                time=logs[0].start_time if logs else datetime.now().astimezone(),
                username=user.info.name,
                script_name=self.script_info.info.name,
                status={
                    "完成": "success",
                    "已取消": "cancelled",
                    "跳过": "skipped",
                }.get(state, "error"),
                message=logs[-1].status if logs and state == "异常" else state,
                logs="".join(line for entry in logs for line in entry.content),
            ),
            replay=self.expander.script_config.run.failure_replay_enabled,
        )

        summary = await report_steps(user, self.events)
        if self.user_config is not None and state not in ("跳过", "已取消"):
            lines = [
                f"托管：{self.script_info.info.name}",
                f"结果：{state}",
                *summary,
            ]
            try:
                await Notify.push_statistics_report(
                    payload=NotifyPayload(
                        title=f"SRA · {user.info.name} · {state}",
                        text="\n".join(lines),
                    ),
                    user_config=self.user_config,
                    task_info=self.task_info,
                )
            except Exception as error:
                logger.warning(f"SRA 统计通知提交失败：{error}")


class SRAConfigWorker(ScriptConfigWorker):
    async def main_logic(self) -> None:
        await edit(
            self.expander.script_config,
            self.user_config,
            save_requested=lambda: self.task_info.native_config_action == "save",
        )
        # 宿主借停止请求传递「保存并关闭」，已提交的会话不再由收尾标为取消。
        self.mark_user_cancelled = False
        await self.user_info.set_state(status="完成")


class SRAViewWorker(ScriptViewWorker):
    async def main_logic(self) -> None:
        await edit(self.expander.script_config, self.user_config, view_only=True)
        await self.user_info.set_state(status="完成")


class SRAExpander(UserExpander[SRAConfig]):
    """SRA 专项的托管展开器。"""

    # 同一轮的账号串行派发。远程无法核对本机进程，交接以 SRA 返回为准。
    remote_game_pending = False

    def can_run_user(self, entry) -> bool:
        # 宿主对新版 UserEntry 只判断启用状态，剩余天数由专项在取设备前核对。
        return super().can_run_user(entry) and (
            self.task_info.mode != TaskMode.AUTO_PROXY
            or not isinstance(entry, SRAUserConfig)
            or entry.info.remained_day != 0
        )

    async def check(self) -> str | None:
        if self.task_info.mode != TaskMode.AUTO_PROXY:
            return None
        try:
            bound_path(self.script_config, None, self.device)
        except SRACliError as error:
            return str(error)
        return None

    def build_worker(
        self,
        user: TaskUserItem,
        config: UserEntry | None,
        *,
        device: DeviceHandle | None,
    ) -> ModeWorker:
        worker = {
            TaskMode.AUTO_PROXY: SRAWorker,
            TaskMode.SCRIPT_CONFIG: SRAConfigWorker,
            TaskMode.SCRIPT_VIEW: SRAViewWorker,
        }[self.task_info.mode]
        return worker(expander=self, user=user, config=config, device=device)
