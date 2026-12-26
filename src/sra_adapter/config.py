"""SRA 专项配置：纯直控。

AUTO-MAS 只负责跨游戏调度与调用，不再覆写 SRA 的账号、游戏路径与玩法配置：

- 托管（ScriptEntry）：实例运行方式（命令行优先，服务端作为第二种方式）；
- 账号（UserEntry）：只绑定一个上游已保存的方案名（读取 ``cache.json`` 的 ``ConfigNames``）。
"""

from __future__ import annotations

from typing import Annotated, Literal

from auto_mas_core import (
    ConfigCollection,
    ConfigGroup,
    ExecutablePath,
    PluginError,
    ScriptEntry,
    TagItem,
    Trigger,
    UiVisibility,
    UserEntry,
    collection,
    encrypted,
    select,
    trigger,
    trigger_field,
    ui,
    ui_visibility,
    virtual_field,
)
from auto_mas_core.host.config import CliArgumentString, UrlString
from pydantic import Field


class SRAInstanceFields(ConfigGroup):
    """SRA 实例运行方式：命令行优先，服务端作为第二种方式。"""

    run_mode: Annotated[
        Literal["cli", "server"],
        ui(widget="segmented", options=["cli", "server"], span=8),
    ] = Field(
        default="cli",
        description="cli：直接运行本机 SRA 命令行；server：连接 SRA Server HTTP API",
    )
    exe_path: Annotated[
        ExecutablePath,
        ui(span=16),
    ] = Field(
        default=None,
        description="SRA 命令行程序路径，如 SRA.exe 或 python.exe；服务端方式用于自动拉起",
    )
    arguments: Annotated[
        CliArgumentString,
        ui(span=16),
    ] = Field(
        default="",
        description="SRA 程序的前置参数；命令行程序为 python.exe 时填写 main.py",
    )
    run_timeout: Annotated[
        int,
        ui(span=8),
    ] = Field(
        default=180,
        ge=0,
        le=1440,
        description="单次任务最长等待时间（分钟），0 表示不限",
    )


class SRAServerFields(ConfigGroup):
    """SRA Server 连接设置（服务端方式）。"""

    url: Annotated[
        UrlString,
        ui(span=16),
    ] = Field(default="http://127.0.0.1:5073", description="SRA Server 服务地址")
    access_token: Annotated[
        str,
        encrypted(),
        ui(secret=True, span=8),
    ] = Field(default="", description="访问令牌；SRA 未启用鉴权时留空")
    request_timeout: Annotated[
        int,
        ui(span=8),
    ] = Field(default=30, ge=5, le=300, description="单次 HTTP 请求超时（秒）")
    auto_start: Annotated[
        bool,
        ui(span=8),
    ] = Field(
        default=True, description="服务端未运行时自动启动（需填写命令行程序路径）"
    )
    start_arguments: Annotated[
        CliArgumentString,
        ui(span=24, show_when={"server.auto_start": [True]}),
    ] = Field(
        default="serve --no-admin",
        description="服务端启动参数；自定义端口时在此补充 --port，如 serve --port 5080",
    )
    start_timeout: Annotated[
        int,
        ui(span=8, show_when={"server.auto_start": [True]}),
    ] = Field(default=90, ge=5, le=600, description="等待服务端就绪的超时（秒）")


class SRAAccountFields(ConfigGroup):
    """账号只绑定上游方案，不再填写账密或玩法细项。"""

    open_config_ui: Annotated[Trigger, ui(action_ref="@header")] = trigger(
        timeout=630, description="打开 SRA 配置界面"
    )
    plan_name: Annotated[
        str,
        select(option_source="sra_configs"),
        ui(span=16),
    ] = Field(
        default="", description="SRA 方案名；请先在上游客户端或 WebUI 中配置并保存"
    )


class SRAUserConfig(UserEntry):
    """SRA 账号配置：一个 AUTO-MAS 账号对应一个 SRA 方案。"""

    class InfoFields(UserEntry.Info):
        notes: str = Field(default="无", description="备注")
        remained_day: int = Field(
            default=-1, ge=-1, le=9999, description="剩余天数，-1 表示不限制"
        )

    class NotifyFields(UserEntry.Notify):
        if_send_statistic: Annotated[
            bool,
            ui(visibility=lambda entry: entry._notify_visibility()),
        ] = Field(default=False, description="是否发送统计信息")

    info: InfoFields = Field(default_factory=InfoFields)
    notify: NotifyFields = Field(default_factory=NotifyFields)
    account: SRAAccountFields = Field(
        default_factory=SRAAccountFields, description="SRA 方案"
    )

    @trigger_field("account.open_config_ui")
    async def open_config_ui(self) -> None:
        import asyncio
        import os
        import webbrowser
        from urllib.parse import urlsplit

        from .cli import desktop_program
        from .server import ensure_server_running

        script = self.parent.parent if self.parent is not None else None
        if not isinstance(script, SRAConfig):
            raise PluginError("未找到所属 SRA 托管")
        if script.instance.run_mode == "cli":
            program = await asyncio.to_thread(desktop_program, script.instance.exe_path)
            await asyncio.to_thread(os.startfile, str(program))
            return
        url = script.server.url.strip()
        parsed = urlsplit(url)
        if (
            parsed.scheme not in ("http", "https")
            or not parsed.hostname
            or parsed.username is not None
        ):
            raise PluginError("请填写有效的 SRA 服务地址")
        await ensure_server_running(script.instance, script.server)
        if not await asyncio.to_thread(webbrowser.open, url):
            raise PluginError("无法打开 SRA WebUI")

    @virtual_field("info.tags")
    def compute_tags(self) -> list[TagItem]:
        """在账号列表展示绑定的方案、剩余天数与备注。"""
        tags: list[TagItem] = []
        plan = self.account.plan_name.strip()
        tags.append(
            TagItem(text=f"方案：{plan}", color="blue")
            if plan
            else TagItem(text="未绑定方案", color="orange")
        )
        if self.info.remained_day >= 0:
            tags.append(
                TagItem(text=f"剩余 {self.info.remained_day} 天", color="default")
            )
        notes = self.info.notes.strip()
        if notes and notes != "无":
            tags.append(TagItem(text=notes, color="default"))
        return tags

    @ui_visibility("info.tags")
    def _hide_tags(self) -> UiVisibility:
        """宿主的标签虚拟字段在声明式表单里没有渲染器，隐藏避免显示 [object Object]。"""
        return UiVisibility.HIDE

    @ui_visibility("info.plan_id")
    def _hide_plan_id(self) -> UiVisibility:
        """纯直控不使用 MAS 计划表，方案差异全部由 SRA 侧管理。"""
        return UiVisibility.HIDE

    @ui_visibility("game.game_id")
    def _hide_game_id(self) -> UiVisibility:
        return UiVisibility.HIDE

    @ui_visibility("info.config_path")
    def _hide_config_path(self) -> UiVisibility:
        return UiVisibility.HIDE

    @ui_visibility("info.mode")
    def _hide_mode(self) -> UiVisibility:
        return UiVisibility.HIDE

    @ui_visibility("info.if_quick_config")
    def _hide_if_quick_config(self) -> UiVisibility:
        return UiVisibility.HIDE

    @ui_visibility("info.proxy_status")
    def _hide_proxy_status(self) -> UiVisibility:
        return UiVisibility.HIDE

    @ui_visibility("info.last_result")
    def _hide_last_result(self) -> UiVisibility:
        return UiVisibility.HIDE


class SRAConfig(ScriptEntry):
    """SRA 托管配置。"""

    class RunFields(ConfigGroup):
        failure_replay_enabled: bool = Field(
            default=False, description="失败时保存 OBS 回放"
        )

    instance: SRAInstanceFields = Field(
        default_factory=SRAInstanceFields, description="SRA 实例"
    )
    server: Annotated[
        SRAServerFields, ui(show_when={"instance.run_mode": ["server"]})
    ] = Field(default_factory=SRAServerFields, description="SRA 服务端")
    run: RunFields = Field(default_factory=RunFields, description="运行设置")
    users: ConfigCollection[SRAUserConfig] = collection(SRAUserConfig)

    @ui_visibility("game.game_id")
    def _hide_game_id(self) -> UiVisibility:
        return UiVisibility.HIDE
