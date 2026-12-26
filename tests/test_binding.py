"""使用 SDK 的真实配置、设备租约和账号派发，仅模拟 Windows 客户端与 SRA 执行。"""

import asyncio
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
import pytest_asyncio
from auto_mas_core import (
    Config,
    ConfigCollection,
    GameControl,
    GameDeviceEntry,
    GameEntry,
    TaskMode,
    config_manager,
)
from auto_mas_core.host.config import ConfigAggregateError
from auto_mas_core.host.core import GameManager
from auto_mas_core.utils import dpapi_decrypt
from pydantic import Field

from sra_adapter import binding, cli, expander, workspace
from sra_adapter.config import SRAConfig, SRAUserConfig
from sra_adapter.profiles import Profiles, read, write
from sra_adapter.schedule import Outcome, Task


class Client(GameEntry):
    class Info(GameEntry.Info):
        path: Path | None = None

    info: Info = Field(default_factory=Info)


class Control(GameControl):
    async def refresh(self):
        pass

    async def open(self, device_uid, *, ticket):
        pytest.fail("游戏启动交给 SRA")

    close = hide = show = minimize = maximize = open


@pytest_asyncio.fixture
async def clients(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "app_data_directory", lambda: tmp_path / "SRA")
    games = ConfigCollection[GameEntry].build([Client])
    await games.activate()
    get_collection = config_manager.get_collection
    monkeypatch.setattr(Config, "GameConfig", games)
    monkeypatch.setattr(
        config_manager,
        "get_collection",
        lambda key: games if key == "games" else get_collection(key),
    )
    monkeypatch.setattr(
        GameManager,
        "game_type_key",
        lambda game: "win_process" if game.info.type == "client" else "emulator",
    )
    result = []
    for name in ("A", "B", "emulator"):
        path = tmp_path / name / "StarRail.exe"
        path.parent.mkdir()
        path.touch()
        uid = games.add(
            Client,
            payload={
                "info": {
                    "name": name,
                    "type": "emulator" if name == "emulator" else "client",
                    "path": path,
                    "concurrent_execution": name == "B",
                }
            },
        )
        await games.commit()
        game = games[uid]
        device = game.devices.add(GameDeviceEntry)
        await game.devices.commit()
        GameManager.create_control(config=game, control_class=Control)
        result.append({"game_id": uid, "device_id": device})
    return result


def targets(entry):
    hint = next(h for h in entry.ui.hints["game"] if h["field"] == "game_id")
    return {option["value"] for option in hint["options"]}


def make_expander(script, device=None):
    task = SimpleNamespace(
        uid=uuid4(),
        mode=TaskMode.AUTO_PROXY,
        info=SimpleNamespace(status="running"),
        is_queue_task=False,
    )
    return expander.SRAExpander(
        SimpleNamespace(
            task_info=task,
            info=SimpleNamespace(params={}, name="SRA"),
            set_state=AsyncMock(),
            set_current_index=AsyncMock(),
        ),
        script,
        device=device,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["cli", "server"])
async def test_local_binding_is_required_before_dispatch(clients, mode):
    a, b, _ = clients
    script = SRAConfig.build(payload={"instance": {"run_mode": mode}})
    await script.activate()
    uid = script.users.add(SRAUserConfig, payload={"game": b})
    await script.users.commit()
    user = script.users[uid]
    owner = make_expander(script)
    owner.dispatch_users = AsyncMock()
    with pytest.raises(ValueError, match="托管设置"):
        await owner.main_task()
    owner.dispatch_users.assert_not_awaited()

    await script.update(SRAConfig.model_validate({"game": {"game_id": a["game_id"]}}))
    assert "托管设置" in await owner.check()
    await script.update(SRAConfig.model_validate({"game": a}))
    assert "未取得设备" in await owner.check()
    handle = SimpleNamespace(
        device_uid=a["device_id"],
        control=SimpleNamespace(config=Config.GameConfig[a["game_id"]]),
    )
    owner.device = handle
    assert await owner.check() is None
    item = SimpleNamespace(
        uid=uuid4(), info=SimpleNamespace(params={}, user_id=uid), set_state=AsyncMock()
    )
    owner.script_info.user_list = [item]
    for game_id in ("-", b["game_id"]):
        await user.update(
            SRAUserConfig.model_validate(
                {"game": {"game_id": game_id, "device_id": "-"}}
            )
        )
        worker = owner.build_worker(item, user, device=None)
        worker.main_logic = AsyncMock()
        with pytest.raises(ValueError, match="继承托管"):
            await worker.main_task()
        worker.main_logic.assert_not_awaited()
    await user.update(SRAUserConfig.model_validate({"game": {"game_id": "@parent"}}))
    assert await owner.build_worker(item, user, device=handle).check() is None
    user.game.unavailable_reason = "旧设备不存在"
    await user.commit()
    assert "失效" in await owner.build_worker(item, user, device=handle).check()
    handle.control.config.info.path.unlink()
    assert "不存在" in await owner.check()


@pytest.mark.asyncio
async def test_old_duplicate_binding_becomes_inheritance(clients):
    a, b, _ = clients
    uids = [str(uuid4()) for _ in range(3)]
    users = {
        "order": [{"uid": key, "type": "SRAUserConfig"} for key in uids],
        "data": {uids[0]: {"game": a}, uids[1]: {"game": b}, uids[2]: {}},
    }
    script = SRAConfig.build(payload={"game": a, "users": users})
    await script.activate()
    inherited, independent, missing = script.users.values()
    assert (inherited.game.game_id, inherited.game.device_id) == ("@parent", "-")
    assert independent.game.game_id == b["game_id"]
    assert missing.game.game_id == "-"
    assert users["data"][uids[0]]["game"] == a
    await script.update(
        SRAConfig.model_validate({"game": {"game_id": "-", "device_id": "-"}})
    )
    assert inherited.game.game_id == "-"
    assert independent.game.game_id == b["game_id"]


@pytest.mark.asyncio
@pytest.mark.parametrize("host", ["localhost", "127.0.0.2", "[::1]"])
async def test_loopback_server_requires_binding(host):
    script = SRAConfig.build(
        payload={
            "instance": {"run_mode": "server"},
            "server": {"url": f"http://{host}:5073"},
        }
    )
    await script.activate()
    assert "托管设置" in await make_expander(script).check()


@pytest.mark.asyncio
async def test_invalid_server_address_cannot_bypass_binding():
    script = SRAConfig.build(
        payload={"instance": {"run_mode": "server"}, "server": {"url": ""}}
    )
    await script.activate()
    assert "服务地址" in await make_expander(script).check()


@pytest.mark.asyncio
async def test_remote_server_never_receives_local_device(clients):
    script = SRAConfig.build(
        payload={
            "instance": {"run_mode": "server"},
            "server": {"url": "https://example.test"},
        }
    )
    await script.activate()
    owner = make_expander(script)
    assert await owner.check() is None
    uid = script.users.add(SRAUserConfig, payload={"game": clients[1]})
    await script.users.commit()
    item = SimpleNamespace(info=SimpleNamespace(params={}))
    worker = owner.build_worker(item, script.users[uid], device=None)
    assert "远程" in await worker.check()
    await script.update(SRAConfig.model_validate({"game": clients[0]}))
    assert "远程" in await owner.check()


@pytest.mark.asyncio
async def test_game_options_and_inheritance(clients):
    a, b, emulator = clients
    script = SRAConfig.build()
    await script.activate()
    assert targets(script) == {str(a["game_id"]), str(b["game_id"])}
    await script.update(SRAConfig.model_validate({"game": a}))
    uid = script.users.add(SRAUserConfig)
    await script.users.commit()
    user = script.users[uid]
    assert targets(user) == {"@parent", str(b["game_id"])}
    with pytest.raises(ConfigAggregateError, match="Windows"):
        await user.update(SRAUserConfig.model_validate({"game": emulator}))
    await user.update(SRAUserConfig.model_validate({"game": b}))
    await user.update(
        SRAUserConfig.model_validate(
            {"game": {"game_id": "@parent", "device_id": b["device_id"]}}
        )
    )
    assert user.game.device_id == "-"
    await user.update(SRAUserConfig.model_validate({"game": b}))
    assert user.game.device_id == b["device_id"]
    await script.update(SRAConfig.model_validate({"game": b}))
    assert user.game.game_id == "@parent" and user.game.device_id == "-"
    await script.update(SRAConfig.model_validate({"game": a}))
    handle = SimpleNamespace(
        device_uid=a["device_id"],
        control=SimpleNamespace(config=Config.GameConfig[a["game_id"]]),
    )
    assert binding.bound_path(script, user, handle).parent.name == "A"
    handle.device_uid = b["device_id"]
    with pytest.raises(cli.SRACliError, match="不一致"):
        binding.bound_path(script, user, handle)
    with pytest.raises(cli.SRACliError, match="未取得设备"):
        binding.bound_path(script, user, None)


@pytest.mark.asyncio
@pytest.mark.parametrize("same_client", [True, False])
@pytest.mark.parametrize("source", ["shared", "independent"])
async def test_dispatch_uses_bound_path_regardless_of_profile(
    clients, monkeypatch, tmp_path, same_client, source
):
    monkeypatch.setattr(binding, "psutil", SimpleNamespace(process_iter=lambda _: ()))
    a, b, _ = clients
    script = SRAConfig.build()
    await script.activate()
    await script.update(SRAConfig.model_validate({"game": a}))
    inherit = {"game_id": "@parent"}
    ids = [
        script.users.add(
            SRAUserConfig,
            payload={
                "info": {"id": name, "password": "sample", "if_quick_config": quick},
                "game": target,
                "schedule": {"power": False, "mail": False},
            },
        )
        for name, quick, target in [
            ("A", True, inherit),
            ("B", False, inherit if same_client else b),
        ]
    ]
    await script.users.commit()
    first, second = [script.users[uid] for uid in ids]
    original = {
        "startGame": {"game.path": "base", "enabled": False},
        "receiveRewards": {"rewards.mail": True},
    }
    store = Profiles(script, first)
    store.save("main", original)
    if source == "independent":
        second.info.mode = source
        await second.commit()
        Profiles(script, second).save(
            "main", {**original, "receiveRewards": {"rewards.mail": False}}
        )
    root = tmp_path / "SRA/configs/Default.json"
    write(root, {"name": "Default", "external": True})
    seen = []

    async def run(_, *, task, **kwargs):
        data = read(root)
        login = data["startGame"]
        username = dpapi_decrypt(login["username"])
        seen.append(
            (
                task,
                username,
                Path(login["game.path"]).parent.name,
                data["receiveRewards"]["rewards.mail"],
            )
        )
        assert login["enabled"] and not login["game.useGlobalPath"]
        if task in (Task.RUN, Task.FINISH):
            assert {k for k, v in data["missionAccomplished"].items() if v} == (
                {"enabled", "exitGame"} if username == "A" else {"exitGame"}
            )
        return Outcome("completed")

    monkeypatch.setattr(expander, "run_plan", run)
    owner = make_expander(script)
    control, ticket = await GameManager.subscribe(
        a["game_id"], subscriber_id=owner.task_info.uid
    )
    owner.device = await control.subscribe_device(ticket, a["device_id"], "SRA", None)
    assert await owner.check() is None
    first.info.remained_day = 1
    await first.commit()
    try:
        for account in (first, second):
            assert owner.can_run_user(account)
            item = SimpleNamespace(
                info=SimpleNamespace(params={}, name=account.info.id),
                add_log_record=AsyncMock(),
                set_state=AsyncMock(),
            )
            owner._user_config = account
            assert await owner._prepare_dispatch_device(item)
            worker = owner.build_worker(item, account, device=owner._user_device)
            assert await worker.check() is None
            await worker.main_logic()
            item.set_state.assert_awaited_once_with(status="完成")
            assert owner.can_run_user(account) is (account is second)
            assert read(root) == {"name": "Default", "external": True}
    finally:
        await owner._finish_dispatch_device()
        await GameManager.unsubscribe(ticket)
    assert seen == [
        (Task.START, "A", "A", False),
        (Task.REWARDS, "A", "A", False),
        (Task.FINISH, "A", "A", False),
        (Task.RUN, "B", "A" if same_client else "B", source == "shared"),
        (Task.FINISH, "B", "A" if same_client else "B", source == "shared"),
    ]
    assert store.load("main") == {**original, "name": "Default"}
    assert not store.login.exists() and not Profiles(script, second).login.exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows session")
def test_leftover_game_blocks_dispatch_even_with_same_path(tmp_path, monkeypatch):
    active = SimpleNamespace(info={"name": "StarRail.exe"})
    monkeypatch.setattr(binding.psutil, "process_iter", lambda _: [active])
    for target in (None, tmp_path / "StarRail.exe", tmp_path / "B.exe"):
        with pytest.raises(cli.SRACliError, match="仍在运行"):
            binding.check_game(target, closed=True)


@pytest.mark.skipif(os.name != "nt", reason="Windows session")
@pytest.mark.parametrize(
    "conflict", ["other_session", "other_path", "multiple", "same"]
)
def test_check_before_exit_refuses_foreign_game(tmp_path, monkeypatch, conflict):
    import win32ts

    target = tmp_path / "StarRail.exe"
    target.touch()
    other = tmp_path / "other.exe"
    other.touch()
    proc = SimpleNamespace(
        info={"name": "StarRail.exe"},
        pid=123,
        exe=lambda: str(other if conflict == "other_path" else target),
    )
    monkeypatch.setattr(
        binding,
        "psutil",
        SimpleNamespace(
            process_iter=lambda _: [proc] * (2 if conflict == "multiple" else 1),
            Error=RuntimeError,
        ),
    )
    monkeypatch.setattr(
        win32ts,
        "ProcessIdToSessionId",
        lambda pid: 2 if pid == 123 and conflict == "other_session" else 1,
    )
    if conflict == "same":
        binding.check_game(target, closed=False)
    else:
        with pytest.raises(cli.SRACliError):
            binding.check_game(target, closed=False)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mode,action,saved",
    [
        (TaskMode.SCRIPT_CONFIG, "save", True),
        (TaskMode.SCRIPT_CONFIG, "close", False),
        (TaskMode.SCRIPT_CONFIG, "timeout", False),
        (TaskMode.SCRIPT_VIEW, "close", False),
    ],
)
async def test_host_shared_config_without_accounts_or_game(
    monkeypatch, tmp_path, mode, action, saved
):
    from sra_adapter import PLUGIN

    assert mode in PLUGIN.decl.supported_modes
    monkeypatch.chdir(tmp_path)
    root = tmp_path / "SRA"
    monkeypatch.setattr(cli, "app_data_directory", lambda: root)
    monkeypatch.setattr(cli, "desktop_program", lambda _: Path("SRA.exe"))
    write(
        root / "configs/original.json",
        {"name": "original", "startGame": {"username": "secret", "game.channel": 1}},
    )
    write(root / "cache.json", {"CurrentConfigName": "original"})
    script = SRAConfig.build()
    await script.activate()
    owner = make_expander(script)
    owner.task_info.mode = mode
    owner.task_info.native_config_action = None
    assert await owner.check() is None
    assert not list(script.users.values())
    info = SimpleNamespace(
        info=SimpleNamespace(params={}, user_id="default"), set_state=AsyncMock()
    )
    worker = owner.build_worker(info, None, device=None)
    assert worker.mode == mode and worker.user_config is None
    ready = asyncio.Event()

    async def opened(_):
        path = root / "configs/Default.json"
        data = read(path)
        assert data["startGame"] == {"game.channel": 1}
        write(
            path,
            {
                **data,
                "changed": True,
                "startGame": {"password": "private", "game.channel": 0},
            },
        )
        ready.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(workspace, "_desktop_editor", opened)
    owner.script_info.user_list = [info]
    task = asyncio.create_task(worker.run())
    await asyncio.wait_for(ready.wait(), timeout=3)
    owner.task_info.native_config_action = action
    owner.task_info.info.status = "cancelled"
    task.cancel()
    if saved:
        await task
        info.set_state.assert_awaited_with(status="完成")
        assert worker.error is None
    else:
        with pytest.raises(asyncio.CancelledError):
            await task
        assert read(root / "configs/original.json")["startGame"]["username"] == "secret"
    store = Profiles(script, None)
    assert store.has_main() == saved
    if saved:
        assert store.load("main")["changed"]
        assert store.load("main")["startGame"] == {"game.channel": 0}
    assert not list(root.glob(".mas-saved-work-*"))
    assert not list(Path("data").rglob("Login"))
    assert not list(script.users.values())


@pytest.mark.asyncio
async def test_disabled_or_expired_account_can_still_edit_independent_config():
    script = SRAConfig.build()
    await script.activate()
    user = SRAUserConfig.build(
        payload={"info": {"mode": "independent", "enabled": False, "remained_day": 0}}
    )
    await user.activate()
    owner = make_expander(script)
    assert not owner.can_run_user(user)
    for mode in (TaskMode.SCRIPT_VIEW, TaskMode.SCRIPT_CONFIG):
        owner.task_info.mode = mode
        assert owner.can_run_user(user)
        assert await owner.check() is None
