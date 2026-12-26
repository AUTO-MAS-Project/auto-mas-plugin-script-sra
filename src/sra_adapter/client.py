"""SRA Server 的 HTTP 客户端。

通过公开接口交换 Default 配置和任务状态。
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import os
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

import httpx
from auto_mas_core.utils import get_logger
from Crypto.Cipher import AES

from .cli import display_unit
from .overrides import Patch, merge_options
from .profiles import DEFAULT
from .schedule import TERMINAL_STATES, Outcome, Task

logger = get_logger("SRA 服务端")
POLL_INTERVAL = 2.0


class SRARequestError(RuntimeError):
    """SRA Server 请求失败（连接、HTTP 状态或业务错误）。"""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class SRAClient:
    """按托管配置访问 SRA Server。"""

    def __init__(
        self, base_url: str, access_token: str = "", timeout: float = 30.0
    ) -> None:
        self._token = access_token.strip()
        self.game_pending = False
        headers = {"X-Access-Token": self._token} if self._token else {}
        self._http = httpx.AsyncClient(
            base_url=base_url.strip(), timeout=timeout, headers=headers
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        try:
            response = await self._http.request(method, path, **kwargs)
        except httpx.HTTPError as error:
            raise SRARequestError(
                f"无法连接 SRA Server（{self._http.base_url}），请确认服务端已启动：{error}"
            ) from error

        try:
            payload = response.json()
        except ValueError as error:
            raise SRARequestError(
                f"SRA Server 返回了非 JSON 响应（HTTP {response.status_code}）"
            ) from error
        if not isinstance(payload, dict):
            raise SRARequestError("SRA Server 响应格式异常")

        if response.status_code >= 400:
            message = payload.get("message") or f"HTTP {response.status_code}"
            raise SRARequestError(
                f"SRA Server 请求失败：{message}", response.status_code
            )
        return payload

    async def status(self) -> dict[str, Any]:
        """读取任务状态；服务端未运行时抛出 SRARequestError。"""
        payload = await self._request("GET", "/api/task/status")
        data = payload.get("data")
        if (
            not payload.get("success")
            or not isinstance(data, dict)
            or not data.get("status")
        ):
            raise SRARequestError("SRA 未返回有效的任务状态")
        return data

    async def list_configs(self) -> list[str]:
        """列出 SRA 已保存的方案名。"""
        payload = await self._request("GET", "/api/configs")
        data = payload.get("data")
        if not payload.get("success") or not isinstance(data, list):
            raise SRARequestError("SRA 未返回有效的方案列表")
        return [str(item) for item in data if isinstance(item, str)]

    async def get_default(self) -> dict:
        response = await self._request("GET", "/api/configs/Default")
        data = response.get("data")
        if not response.get("success") or not isinstance(data, dict) or not data:
            raise SRARequestError("未能读取 SRA Server 的 Default 配置")
        return data

    def _credential(self, text: str) -> str:
        # SRA Server 的公开传输格式为 base64(12 字节 IV + 密文 + 16 字节标签)。
        if not self._token:
            raise SRARequestError("服务端切号需要访问令牌")
        iv = os.urandom(12)
        cipher = AES.new(
            hashlib.sha256(self._token.encode()).digest(), AES.MODE_GCM, nonce=iv
        )
        encrypted, tag = cipher.encrypt_and_digest(text.encode())
        return base64.b64encode(iv + encrypted + tag).decode("ascii")

    async def put_default(self, data: dict, patch: Patch | None = None) -> None:
        data = merge_options(data, patch, self._credential)
        login = dict(data.get("startGame", {}))
        if self._token:
            # 缺省凭据会让服务端保留上一个账号。新账号必须显式清空。
            login.setdefault("username", "")
            login.setdefault("password", "")
        else:
            # 未鉴权时 GET 的凭据恒为空，回传空串会清掉服务端已有密码。
            login.pop("username", None)
            login.pop("password", None)
        data = {**data, "startGame": login}
        result = await self._request("PUT", "/api/configs/Default", json=data)
        if not result.get("success") or result.get("message") != "updated":
            raise SRARequestError("SRA Server 未确认配置写入，请检查访客模式和写入权限")

    @asynccontextmanager
    async def managed_retries(self):
        """整套运行才会触发 SRA 内建重试。只临时覆写该字段，结束后还原。"""
        field = "isRetryOnTaskFailure"
        response = await self._request("GET", "/api/settings")
        data = response.get("data")
        general = data.get("general") if isinstance(data, dict) else None
        if (
            not response.get("success")
            or not isinstance(general, dict)
            or not isinstance(general.get(field), bool)
        ):
            raise SRARequestError("无法确认 SRA 服务端的重试设置")
        if not general[field]:
            yield
            return
        if (await self.status())["status"] == "running":
            raise SRARequestError("SRA 服务端已有任务运行")

        async def apply(enabled: bool):
            reply = await self._request(
                "PUT", "/api/settings", json={"general": {field: enabled}}
            )
            if not reply.get("success") or reply.get("data") != [f"general.{field}"]:
                raise SRARequestError("SRA 服务端未确认重试设置，请检查写入权限")

        try:
            await apply(False)
            yield
        finally:
            await apply(True)

    async def _start(self, task: Task) -> None:
        body = {"configName": DEFAULT}
        if task != Task.RUN:
            body["taskName"] = task.value
        endpoint = "/api/task/run" if task == Task.RUN else "/api/task/single"
        if task in (Task.START, Task.RUN):
            self.game_pending = True
        payload = await self._request("POST", endpoint, json=body)
        if not payload.get("success", False):
            raise SRARequestError(payload.get("message") or "SRA 拒绝了启动请求")

    async def stop(self) -> None:
        """请求停止当前任务；空闲时 SRA 返回 success=false，不视为失败。"""
        try:
            await self._request("POST", "/api/task/stop")
        except SRARequestError:
            pass

    async def run_plan(
        self,
        *,
        task: Task,
        timeout_minutes: int,
        is_cancelled: Callable[[], bool],
        on_unit: Callable[[str], Awaitable[None]],
    ) -> Outcome:
        """只认本次启动后的新会话。受理请求和上一轮结果均不能结算。"""
        before = await self.status()
        if before["status"] == "running":
            raise SRARequestError("SRA 服务端已有任务运行，请稍后再试")
        if is_cancelled():
            raise asyncio.CancelledError
        await self._start(task)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout_minutes * 60 if timeout_minutes else None
        session = None
        mode = "run" if task == Task.RUN else "single"

        def matches(status: dict) -> bool:
            return (
                status.get("mode", mode) == mode
                and (not status.get("configs") or status["configs"] == [DEFAULT])
                and (
                    mode == "run"
                    or not status.get("unit")
                    or display_unit(status["unit"]) == task
                )
            )

        try:
            while True:
                if is_cancelled():
                    raise asyncio.CancelledError
                status = await self.status()
                current = status.get("session_id")
                if session and current != session:
                    raise SRARequestError("SRA 服务端任务已切换，无法确认本次结果")
                if current and current != before.get("session_id"):
                    if not matches(status):
                        raise SRARequestError("SRA 服务端返回了其他任务的状态")
                    session = current
                    if unit := display_unit(str(status.get("unit") or "")):
                        await on_unit(unit)
                    if status["status"] in TERMINAL_STATES:
                        if status["status"] == "completed" and task in (
                            Task.FINISH,
                            Task.RUN,
                        ):
                            self.game_pending = False
                        return Outcome(status["status"], str(status.get("error") or ""))
                if deadline is not None and loop.time() >= deadline:
                    if session:
                        await self.stop()
                    raise SRARequestError(f"SRA 任务超过 {timeout_minutes} 分钟未结束")
                await asyncio.sleep(POLL_INTERVAL)
        except asyncio.CancelledError:
            # stop 是全局操作，取消时再次核对会话，避免停掉他人随后启动的任务。
            try:
                status = await self.status()
                current = status.get("session_id")
                if (
                    status["status"] == "running"
                    and current
                    and current != before.get("session_id")
                    and (not session or session == current)
                    and matches(status)
                ):
                    await self.stop()
            except SRARequestError as error:
                logger.warning(f"取消时无法确认 SRA 服务端会话：{error}")
            raise
