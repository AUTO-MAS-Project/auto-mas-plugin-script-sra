"""SRA 运行环境、账号存档和按账号保存的常规配置覆写。"""

from __future__ import annotations

from typing import Annotated, Literal

from auto_mas_core import (
    ConfigCollection,
    ConfigGroup,
    ExecutablePath,
    FolderPath,
    JsonDictString,
    JsonListString,
    ScriptEntry,
    TagItem,
    Trigger,
    UiSection,
    UiVisibility,
    UserEntry,
    Virtual,
    collection,
    encrypted,
    trigger,
    trigger_field,
    ui,
    ui_visibility,
    virtual_field,
)
from auto_mas_core.host.config import CliArgumentString, UrlString, legacy
from pydantic import BaseModel, Field, TypeAdapter, field_validator

from .binding import AccountTarget, ScriptTarget, filter_targets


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
    ] = Field(default="", description="服务端托管需要访问令牌")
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


Weekday = Literal["off", "mon", "tue", "wed", "thu", "fri", "sat", "sun"]


class PowerStage(BaseModel):
    """SRA 公开的开拓力任务项，关卡使用接口返回的 ID，不使用列表下标。"""

    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    level: int = Field(ge=0)
    level_name: str = Field(alias="levelName", min_length=1)
    count: int = Field(ge=1)
    runtimes: int = Field(ge=1, le=99)
    auto_detect: bool = Field(alias="autoDetect")


_power_stages = TypeAdapter(list[PowerStage])


class EchoChoice(BaseModel):
    id: int = Field(ge=0)
    name: str = Field(min_length=1)
    category: str = Field(min_length=1)


class StrategyChoice(BaseModel):
    file: str = Field(min_length=1, pattern=r"^[^/\\:\x00]+$")
    index: int = Field(ge=0)

    @field_validator("file")
    @classmethod
    def valid_filename(cls, value: str) -> str:
        if not value.strip() or value in {".", ".."}:
            raise ValueError("攻略文件标识无效")
        return value


class SRASchedule(ConfigGroup):
    """开启常规覆写后，使用当前账号的任务选择、排期和玩法选项。"""

    power: bool = Field(default=True, description="执行开拓力任务")
    rewards: bool = Field(default=True, description="领取日常奖励")
    echo_day: Weekday = Field(default="off", description="历战余响每周起始日")
    cosmic_day: Weekday = Field(default="off", description="旷宇纷争每周起始日")

    power_stages: JsonListString = Field(default="[]", description="副本顺序")
    use_assistant: bool = Field(default=False, description="使用支援角色")
    build_target: bool = Field(default=False, description="优先完成培养目标")
    double_event: bool = Field(default=False, description="优先刷取多倍活动")
    assignments: bool = Field(default=True, description="委托派遣")
    training: bool = Field(default=True, description="每日实训")
    mail: bool = Field(default=True, description="邮件")
    honor: bool = Field(default=True, description="无名勋礼")
    odyssey: bool = Field(default=True, description="巡星之礼")
    profile: bool = Field(default=True, description="漫游签证")
    echo_stage: JsonDictString = Field(default="{}", description="挑战关卡")
    echo_count: int = Field(default=1, ge=1, le=3, description="挑战次数")
    echo_assistant: bool = Field(default=False, description="使用支援角色")

    divergent: bool = Field(default=True, description="差分宇宙")
    divergent_mode: Literal["single", "full"] = Field(
        default="full", description="差分宇宙模式"
    )
    divergent_runs: int = Field(
        default=1, ge=1, le=99999, description="差分宇宙运行次数"
    )
    divergent_technique: bool = Field(default=False, description="秘技速刷")
    divergent_limit: bool = Field(default=True, description="积分已满时跳过差分宇宙")
    currency: bool = Field(default=False, description="货币战争")
    currency_mode: Literal["standard", "overclock"] = Field(
        default="standard", description="货币战争模式"
    )
    currency_difficulty: Literal["lowest", "highest", "current"] = Field(
        default="lowest", description="货币战争难度"
    )
    currency_runs: int = Field(
        default=1, ge=1, le=99999, description="货币战争运行次数"
    )
    currency_strategy: JsonDictString = Field(default="{}", description="货币战争攻略")
    currency_limit: bool = Field(default=True, description="积分已满时跳过货币战争")

    @field_validator("echo_stage", "currency_strategy", mode="before")
    @classmethod
    def validate_choice(cls, value, info) -> str:
        if value == "{}":
            return value
        model = EchoChoice if info.field_name == "echo_stage" else StrategyChoice
        return model.model_validate_json(value, strict=True).model_dump_json()

    @field_validator("power_stages", mode="before")
    @classmethod
    def validate_stages(cls, value: str) -> str:
        rows = _power_stages.validate_json(value, strict=True)
        return _power_stages.dump_json(rows, by_alias=True).decode()


class SRAProgress(ConfigGroup):
    """按账号记录 SRA 已返回完成的周任务，与配置来源无关。"""

    echo: Annotated[str, ui(visibility=UiVisibility.HIDE)] = ""
    cosmic: Annotated[str, ui(visibility=UiVisibility.HIDE)] = ""

    day: Annotated[str, ui(visibility=UiVisibility.HIDE)] = ""
    count: Annotated[int, ui(visibility=UiVisibility.HIDE)] = 0
    echo_done: Virtual[bool] = None
    cosmic_done: Virtual[bool] = None
    reset_echo: Trigger = trigger(timeout=10, description="重置历战余响进度")
    reset_cosmic: Trigger = trigger(timeout=10, description="重置旷宇纷争进度")


class SRAUserConfig(UserEntry):
    """SRA 账号配置：存档来源和任务配置互相独立。"""

    class InfoFields(UserEntry.Info):
        mode: Annotated[
            Literal["shared", "independent"], legacy(group="account", name="source")
        ] = Field(default="shared", description="配置来源")

        @field_validator("mode", mode="before")
        @classmethod
        def migrate_source(cls, value: object) -> object:
            return "independent" if value == "native" else value

        id: Annotated[str, encrypted(), legacy(group="Info", name="Id")] = Field(
            default="", description="账号 ID", repr=False
        )
        password: Annotated[
            str,
            encrypted(),
            legacy(group="Info", name="Password"),
        ] = Field(default="", description="密码", repr=False)
        server: Annotated[
            Literal["cn", "bilibili", "asia", "europe", "america", "tw_hk_mo"],
            ui(span=24),
        ] = Field(default="cn", description="游戏服务器")
        notes: str = Field(default="无", description="备注")
        remained_day: int = Field(
            default=-1, ge=-1, le=9999, description="剩余天数，-1 表示不限制"
        )

    class NotifyFields(UserEntry.Notify):
        if_send_statistic: Annotated[
            bool,
            ui(visibility=lambda entry: entry._notify_visibility()),
        ] = Field(default=False, description="是否发送统计信息")

    game: AccountTarget = Field(default_factory=AccountTarget, description="游戏与设备")
    info: InfoFields = Field(default_factory=InfoFields)
    notify: NotifyFields = Field(default_factory=NotifyFields)
    schedule: Annotated[SRASchedule, ui(show_when={"info.if_quick_config": [True]})] = (
        Field(default_factory=SRASchedule, description="任务配置")
    )
    progress: SRAProgress = Field(default_factory=SRAProgress)

    @ui_visibility("game.device_id")
    def _inherited_device_visibility(self) -> UiVisibility:
        # 宿主表单在继承时隐藏设备；改为独立目标时允许同一笔草稿提交设备。
        return UiVisibility.SHOW

    @virtual_field("ui.hints")
    def _get_ui_hints(self):
        script = self.parent.parent if self.parent is not None else None
        return filter_targets(super()._get_ui_hints(), script, account=True)

    @virtual_field("progress.echo_done")
    def echo_done(self) -> bool:
        from .schedule import done_this_week

        return done_this_week(self.progress.echo, self.info.server)

    @virtual_field("progress.cosmic_done")
    def cosmic_done(self) -> bool:
        from .schedule import done_this_week

        return done_this_week(self.progress.cosmic, self.info.server)

    @trigger_field("progress.reset_echo")
    async def reset_echo(self) -> None:
        self.progress.echo = ""
        await self.commit()

    @trigger_field("progress.reset_cosmic")
    async def reset_cosmic(self) -> None:
        self.progress.cosmic = ""
        await self.commit()

    @virtual_field("info.tags")
    def compute_tags(self) -> list[TagItem]:
        from .schedule import account_tags

        return account_tags(self)

    @ui_visibility("info.plan_id")
    def _hide_plan_id(self) -> UiVisibility:
        """专项排期由账号覆写层持有，不引用宿主通用计划表。"""
        return UiVisibility.HIDE

    @ui_visibility("info.config_path")
    def _hide_config_path(self) -> UiVisibility:
        return UiVisibility.HIDE

    @ui_visibility("info.proxy_status")
    def _hide_proxy_status(self) -> UiVisibility:
        return UiVisibility.HIDE

    @ui_visibility("info.last_result")
    def _hide_last_result(self) -> UiVisibility:
        return UiVisibility.HIDE


class SRAConfig(ScriptEntry):
    """SRA 托管配置。"""

    ui_sections = {
        "group:instance": UiSection(collapsible=True, default_collapsed=True),
    }

    @virtual_field("ui.hints")
    def _get_ui_hints(self):
        # 宿主按提示顺序渲染。先选脚本和游戏，再配置执行会话与运行限制。
        hints = filter_targets(super()._get_ui_hints(), self, account=False)
        first = {key: hints[key] for key in ("info", "game") if key in hints}
        return first | hints

    async def _activate_from_payload(self, payload, *, regenerate_uuids=False):
        # 导入旧存档时，将同一客户端的重复引用转成继承，保留未选择的账号。
        game = payload.get("game") or {}
        target = game.get("game_id")
        users = payload.get("users") or {}
        accounts = users.get("data") or {}
        if target and target != "-" and accounts:
            data = dict(accounts)
            for key, account in accounts.items():
                binding = account.get("game") or {}
                if str(binding.get("game_id")) == str(target):
                    data[key] = {
                        **account,
                        "game": {"game_id": "@parent", "device_id": "-"},
                    }
            payload = {**payload, "users": {**users, "data": data}}
        await super()._activate_from_payload(payload, regenerate_uuids=regenerate_uuids)

    @ui_visibility("server.access_token")
    def _token_visibility(self) -> UiVisibility:
        return UiVisibility.MASKED if self.server.access_token else UiVisibility.SHOW

    game: ScriptTarget = Field(default_factory=ScriptTarget, description="游戏与设备")

    class InfoFields(ScriptEntry.Info):
        name: Annotated[str, ui(span=8)] = Field(default="SRA", description="托管名称")
        path: Annotated[FolderPath, ui(span=16), legacy(group="Info", name="Path")] = (
            Field(default=None, description="SRA 所在目录")
        )

    info: InfoFields = Field(default_factory=InfoFields)

    @property
    def runtime(self) -> SRAInstanceFields:
        # 标准安装只需目录。未选择目录时兼容旧版独立命令和源码启动参数。
        if not self.info.path:
            return self.instance
        return SRAInstanceFields(
            run_mode=self.instance.run_mode, exe_path=self.info.path / "SRA-cli.exe"
        )

    class RunFields(ConfigGroup):
        hard_time_limit: Annotated[
            int, ui(span=8), legacy(group="instance", name="run_timeout")
        ] = Field(default=180, ge=0, le=9999, description="单账号总时限")
        routine_time_limit: Annotated[int, ui(span=8)] = Field(
            default=30, ge=0, le=9999, description="日常任务超时"
        )
        weekly_time_limit: Annotated[int, ui(span=8)] = Field(
            default=90, ge=0, le=9999, description="周常任务超时"
        )
        run_times_limit: Annotated[int, ui(span=8)] = Field(
            default=3, ge=1, le=99, description="失败任务最大尝试次数"
        )
        proxy_times_limit: Annotated[int, ui(span=8)] = Field(
            default=0, ge=0, le=9999, description="每日代理次数限制"
        )
        failure_replay_enabled: Annotated[bool, ui(span=8)] = Field(
            default=False, description="失败时保存 OBS 回放"
        )

    run: RunFields = Field(default_factory=RunFields, description="运行设置")
    instance: SRAInstanceFields = Field(
        default_factory=SRAInstanceFields, description="SRA 实例"
    )
    server: Annotated[
        SRAServerFields, ui(show_when={"instance.run_mode": ["server"]})
    ] = Field(default_factory=SRAServerFields, description="SRA 服务端")
    users: ConfigCollection[SRAUserConfig] = collection(SRAUserConfig)


@SRAConfig.connect(phase="runtime", group="game", field="game_id")
async def inherit_matching_game(sender: SRAConfig, event) -> None:
    """托管改绑后，账号不再独立申请同一个客户端。"""
    if sender.game.game_id == "-":
        return
    for user in sender.users.values():
        if user.game.game_id == sender.game.game_id:
            user.game.game_id = "@parent"
            user.game.device_id = "-"
            user.game.unavailable_reason = ""
            await user.commit()
