"""SRA 执行器：命令行方式直接运行本机 CLI，服务端方式交给 SRA Server 执行。"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime
from typing import Any

from auto_mas_core import (
    AutoProxyWorker,
    DeviceHandle,
    LogRecord,
    TaskUserItem,
    UserEntry,
    UserExpander,
)
from auto_mas_core.execution_session import is_worker
from auto_mas_core.host.models_schema import HistoryWrite
from auto_mas_core.host.utils import get_logger
from auto_mas_core.notify import Notify, NotifyPayload

from .cli import (
    SessionCommand,
    SRACliError,
    cached_config_names,
    check_session_cli_version,
    display_unit,
    run_plan,
    session_command,
)
from .client import SRAClient, SRARequestError
from .config import SRAConfig, SRAUserConfig
from .history import save_history
from .server import ensure_server_running
from .session import cli_prefix_supported, session_plan

POLL_INTERVAL = 2.0
TERMINAL_STATES = {"completed", "failed", "stopped"}


logger = get_logger("SRA 账号")


class SRAWorker(AutoProxyWorker):
    """按账号运行 SRA 配置，并等待任务结束。"""

    async def main_logic(self) -> None:
        user = self.user_config
        if not isinstance(user, SRAUserConfig):
            raise ValueError("缺少已锁定的 SRA 账号配置")
        plan_name = user.account.plan_name.strip()
        if not plan_name:
            await self.expander.record_user_state(
                self.user_info,
                status="异常",
                reason="账号未绑定 SRA 方案名，请先在账号编辑页选择方案",
            )
            return

        config = self.expander.script_config
        if is_worker():
            # 声明可能先于配置变更，实际进程不得去探测或控制共享 HTTP 服务。
            try:
                if config.instance.run_mode != "cli" or not cli_prefix_supported(
                    config
                ):
                    raise SRACliError(
                        "非主会话仅支持 SRA 本地命令行，不能使用 HTTP 服务或自定义命令"
                    )
                with session_plan(plan_name):
                    command = session_command(config.instance)
                    await check_session_cli_version(command)
                    await self._run_cli(config, plan_name, command=command)
            except SRACliError as error:
                await self.expander.record_user_state(
                    self.user_info, status="异常", reason=str(error)
                )
        elif config.instance.run_mode == "server":
            await self._run_server(config, plan_name)
        else:
            await self._run_cli(config, plan_name)

    async def _run_cli(
        self,
        config: SRAConfig,
        plan_name: str,
        *,
        command: SessionCommand | None = None,
    ) -> None:
        """命令行方式：本机 CLI 跑完一轮，再按 ``task status`` 判定结果。"""
        names = cached_config_names()
        if names and plan_name not in names:
            await self.expander.record_user_state(
                self.user_info,
                status="异常",
                reason=f"SRA 中不存在方案「{plan_name}」，请先在上游保存该方案",
            )
            return

        last_unit = ""

        async def on_unit(unit: str) -> None:
            nonlocal last_unit
            if unit == last_unit:
                return
            last_unit = unit
            await self.user_info.add_log_record(
                datetime.now().astimezone(),
                LogRecord(status="运行", content=[f"SRA：{unit}\n"]),
            )

        try:
            outcome = await run_plan(
                config.instance,
                plan_name,
                timeout_minutes=config.instance.run_timeout,
                is_cancelled=lambda: self.task_info.info.status == "cancelled",
                on_unit=on_unit,
                command=command,
            )
        except SRACliError as error:
            await self.expander.record_user_state(
                self.user_info, status="异常", reason=str(error)
            )
            return

        await self._record_result(outcome.state, outcome.error)

    async def _run_server(self, config: SRAConfig, plan_name: str) -> None:
        """服务端方式：调用 SRA Server HTTP API 并轮询任务状态。"""
        server = config.server
        client = SRAClient(
            server.url, server.access_token, float(server.request_timeout)
        )

        try:
            # 服务端未运行且托管启用了自动启动时，先拉起并等待就绪
            await ensure_server_running(config.instance, server)
            before = await client.status()
        except SRARequestError as error:
            await self.expander.record_user_state(
                self.user_info, status="异常", reason=str(error)
            )
            return

        try:
            await client.run_config(plan_name)
        except SRARequestError as error:
            await self.expander.record_user_state(
                self.user_info, status="异常", reason=str(error)
            )
            return

        await self._follow(client, before, config.instance.run_timeout)

    async def _follow(
        self, client: SRAClient, before: dict[str, Any], timeout_minutes: int
    ) -> None:
        """等待新一轮任务进入终态；超时或用户停止时主动请求 SRA 停止。"""
        before_session = before.get("session_id")
        deadline = (
            None if timeout_minutes == 0 else time.monotonic() + timeout_minutes * 60
        )
        started = False
        last_unit = ""

        while True:
            if self.task_info.info.status == "cancelled":
                await asyncio.shield(client.stop())
                raise asyncio.CancelledError

            try:
                status = await client.status()
            except SRARequestError as error:
                await self.expander.record_user_state(
                    self.user_info,
                    status="异常",
                    reason=f"读取 SRA 任务状态失败：{error}",
                )
                return

            session = status.get("session_id")
            state = str(status.get("status") or "")
            if not started and (
                state == "running" or (session and session != before_session)
            ):
                started = True
                last_unit = ""

            if started:
                unit = display_unit(str(status.get("unit") or ""))
                if unit and unit != last_unit:
                    last_unit = unit
                    await self.user_info.add_log_record(
                        datetime.now().astimezone(),
                        LogRecord(status="运行", content=[f"SRA：{unit}\n"]),
                    )
                if state in TERMINAL_STATES:
                    await self._record_result(state, str(status.get("error") or ""))
                    return

            if deadline is not None and time.monotonic() > deadline:
                await client.stop()
                await self.expander.record_user_state(
                    self.user_info,
                    status="异常",
                    reason=f"SRA 任务超过 {timeout_minutes} 分钟未结束，已请求停止",
                )
                return

            await asyncio.sleep(POLL_INTERVAL)

    async def _record_result(self, state: str, error: str) -> None:
        now = datetime.now().astimezone()
        if state == "completed":
            await self.user_info.add_log_record(
                now, LogRecord(status="完成", content=["SRA 任务已完成\n"])
            )
            await self.user_info.set_state(status="完成")
            return
        if state == "failed":
            await self.expander.record_user_state(
                self.user_info, status="异常", reason=error or "SRA 任务失败"
            )
            return
        await self.user_info.add_log_record(
            now, LogRecord(status="已取消", content=["SRA 任务已停止\n"])
        )
        await self.user_info.set_state(status="已取消")

    async def finish(self) -> None:
        user = self.user_info
        state = user.info.status
        if self.cancelled or self.task_info.info.status == "cancelled":
            state = "已取消"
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

        if self.user_config is not None and state not in ("跳过", "已取消"):
            try:
                await Notify.push_statistics_report(
                    payload=NotifyPayload(
                        title=f"SRA · {user.info.name} · {state}",
                        text=f"托管：{self.script_info.info.name}\n结果：{state}",
                    ),
                    user_config=self.user_config,
                    task_info=self.task_info,
                )
            except Exception as error:
                logger.warning(f"SRA 统计通知提交失败：{error}")


class SRAExpander(UserExpander[SRAConfig]):
    """SRA 专项的托管展开器。"""

    def build_worker(
        self,
        user: TaskUserItem,
        config: UserEntry | None,
        *,
        device: DeviceHandle | None,
    ) -> SRAWorker:
        return SRAWorker(expander=self, user=user, config=config, device=device)
