"""账号与临时覆写的公开配置边界。"""

import sys
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest
from auto_mas_core.utils import dpapi_decrypt

from sra_adapter import cli, workspace
from sra_adapter.client import SRAClient
from sra_adapter.config import SRAConfig, SRAUserConfig
from sra_adapter.overrides import runtime_options
from sra_adapter.profiles import Profiles, read, write
from sra_adapter.schedule import Task, build_steps


def steps(user):
    return build_steps(user, datetime.now().astimezone())[0]


def test_direct_mode_ignores_task_overrides_and_validates_sign_in():
    user = SRAUserConfig.build()
    user.info.if_quick_config = False
    assert [s.task for s in steps(user)] == [Task.RUN]
    options = runtime_options(user, steps(user), None)
    assert options["startGame"] == {"enabled": True, "game.channel": 0}
    assert {k for k, v in options["missionAccomplished"].items() if v} == {
        "enabled",
        "exitGame",
    }
    user.info.id = "test-user"
    with pytest.raises(cli.SRACliError, match="同时填写"):
        runtime_options(user, steps(user), None)
    user.info.password = "test-pass"
    assert runtime_options(user, steps(user), Path("game.exe")) == {
        "missionAccomplished": options["missionAccomplished"],
        "startGame": {
            "enabled": True,
            "loginMethod": 0,
            "game.channel": 0,
            "username": "test-user",
            "password": "test-pass",
            "autologin": True,
            "relogin": True,
            "game.path": "game.exe",
            "game.useGlobalPath": False,
        },
    }


@pytest.mark.asyncio
async def test_legacy_source_and_timeout():
    script = SRAConfig.build(payload={"instance": {"run_timeout": 121}})
    user = SRAUserConfig.build(payload={"account": {"source": "native"}})
    await script.activate()
    await user.activate()
    assert script.run.hard_time_limit == 121
    assert user.info.mode == "independent"


@pytest.mark.asyncio
@pytest.mark.skipif(sys.platform != "win32", reason="Windows DPAPI")
async def test_account_override_never_becomes_shared_data(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    script, user = SRAConfig.build(), SRAUserConfig.build()
    user.info.id, user.info.password = "username-a", "pass-a"
    user.schedule.mail = False
    user.schedule.use_assistant = True
    user.schedule.cosmic_day = "mon"
    user.schedule.divergent = False
    user.schedule.currency = True
    user.schedule.currency_strategy = '{"file":"template2","index":1}'
    options = runtime_options(user, steps(user), None)
    path = tmp_path / "Default.json"
    store = Profiles(script, user)
    seed = {
        "startGame": {"username": "original"},
        "receiveRewards": {"rewards.mail": True},
    }
    ws = workspace.Workspace(store, seed, path=path, options=options)

    deploy = Mock(wraps=write)
    monkeypatch.setattr(workspace, "write", deploy)
    await ws.deploy("main")
    await ws.deploy("main")
    deployed = read(path)
    deploy.assert_called_once_with(path, deployed)
    assert deployed["name"] == "Default" and deployed["version"] == 4
    for key, expected in (("username", "username-a"), ("password", "pass-a")):
        assert dpapi_decrypt(deployed["startGame"][key]) == expected
        assert expected not in path.read_text(encoding="utf8")
        assert options["startGame"][key] == expected
    assert deployed["receiveRewards"]["rewards.mail"] is False
    assert deployed["trailblazePower"] == {
        "tasklist": [],
        "useAssistant": True,
        "useBuildTarget": False,
        "activity.enabled": False,
    }
    assert deployed["cosmicStrife"] == {
        "currencyWars.enabled": True,
        "currencyWars.mode": 0,
        "currencyWars.difficulty": 0,
        "currencyWars.runtimes": 1,
        "currencyWars.strategy": "template2",
        "currencyWars.strategyIndex": 1,
        "currencyWars.pointRewards": True,
        "divergentUniverse.enabled": False,
    }
    assert not store.login.exists()
    data = store.load("main")
    assert data["receiveRewards"] == {"rewards.mail": True}
    assert "startGame" not in data


@pytest.mark.asyncio
async def test_server_overrides_are_encrypted_and_never_modify_the_base(monkeypatch):
    user = SRAUserConfig.build()
    user.info.id, user.info.password = "test-account", "test-password"
    client = SRAClient("http://example.test", "test-token", 30)
    request = AsyncMock(return_value={"success": True, "message": "updated"})
    monkeypatch.setattr(client, "_request", request)
    base = {"startGame": {"username": "original"}}
    await client.put_default(base, runtime_options(user, steps(user), None))
    outgoing = request.await_args.kwargs["json"]["startGame"]
    assert outgoing["username"] and outgoing["password"]
    assert user.info.id not in str(outgoing) and user.info.password not in str(outgoing)
    assert base == {"startGame": {"username": "original"}}
    await client.put_default({})
    await client.aclose()
    assert request.await_args.kwargs["json"]["startGame"] == {
        "username": "",
        "password": "",
    }


@pytest.mark.parametrize("quick", [False, True])
@pytest.mark.parametrize(
    "server,channel,region",
    [
        ("cn", 0, None),
        ("bilibili", 1, None),
        ("asia", 2, 0),
        ("europe", 2, 1),
        ("america", 2, 2),
        ("tw_hk_mo", 2, 3),
    ],
)
def test_server_is_an_account_override_in_both_modes(quick, server, channel, region):
    user = SRAUserConfig.build()
    user.info.if_quick_config = quick
    user.info.server = server
    login = runtime_options(user, steps(user), None)["startGame"]
    expected = {"enabled": True}
    expected["game.channel"] = channel
    if region is not None:
        expected["game.server"] = region
    assert login == expected


@pytest.mark.parametrize(
    "server,hour", [("cn", 4), ("asia", 4), ("europe", 11), ("america", 17)]
)
def test_server_day_and_week_change_together(server, hour):
    from datetime import timedelta

    from sra_adapter.schedule import game_day

    user = SRAUserConfig.build()
    user.info.server = server
    user.schedule.cosmic_day = "mon"
    user.progress.cosmic = "2026-12-21"
    after = datetime.fromisoformat(f"2026-12-28T{hour:02d}:00+08:00")
    before = after - timedelta(minutes=1)
    assert game_day(before, server).day == 27 and game_day(after, server).day == 28
    assert not any(step.task == Task.COSMIC for step in build_steps(user, before)[0])
    assert any(step.task == Task.COSMIC for step in build_steps(user, after)[0])


@pytest.mark.asyncio
@pytest.mark.parametrize("version", [3, 4, 5])
async def test_cli_preserves_existing_credentials_and_unmanaged_fields(
    monkeypatch, tmp_path, version
):
    monkeypatch.chdir(tmp_path)
    user = SRAUserConfig.build()
    store = Profiles(SRAConfig.build(), user)
    path = tmp_path / "Default.json"
    login = {"username": "opaque-user", "password": "opaque-pass"}
    seed = {
        "version": version,
        "startGame": login,
        "receiveRewards": {"extra.field": 42},
    }
    ws = workspace.Workspace(
        store, seed, path=path, options=runtime_options(user, steps(user), None)
    )
    await ws.deploy("main")
    data = read(path)
    assert data["version"] == max(version, 4)
    assert data["startGame"].items() >= login.items()
    assert data["receiveRewards"]["extra.field"] == 42
    assert store.load("main")["version"] == version


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [b"", OSError("never-log-this")])
async def test_cli_encryption_failure_keeps_previous_default(
    monkeypatch, tmp_path, failure
):
    monkeypatch.chdir(tmp_path)
    user = SRAUserConfig.build()
    user.info.id, user.info.password = "synthetic", "never-log-this"
    path = tmp_path / "Default.json"
    write(path, {"external": True})
    ws = workspace.Workspace(
        Profiles(SRAConfig.build(), user),
        {},
        path=path,
        options=runtime_options(user, steps(user), None),
    )
    protect = Mock(side_effect=[b"protected-id", failure])
    monkeypatch.setitem(sys.modules, "win32crypt", Mock(CryptProtectData=protect))
    with pytest.raises(cli.SRACliError, match="加密") as error:
        await ws.deploy("main")
    assert protect.call_count == 2 and protect.call_args.args[-1] == 0
    assert "never-log-this" not in str(error.value)
    assert ws.active is None and read(path) == {"external": True}
