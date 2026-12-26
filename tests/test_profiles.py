"""隔离原生数据，验证桌面配置会话和执行共用的保存边界。"""

import asyncio
import json
from pathlib import Path

import pytest

from sra_adapter import cli, workspace
from sra_adapter.config import SRAConfig, SRAUserConfig
from sra_adapter.profiles import Profiles, desktop_workspace, read, write


@pytest.fixture
def root(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    root = tmp_path / "SRA"
    monkeypatch.setattr(cli, "app_data_directory", lambda: root)
    monkeypatch.setattr(cli, "desktop_program", lambda _: Path("SRA.exe"))
    write(
        root / "cache.json",
        {
            "ConfigNames": ["old", "current"],
            "CurrentConfigName": "current",
            "CurrentConfigIndex": 1,
            "extra": 42,
        },
    )
    for name in ("old", "current"):
        write(
            root / f"configs/{name}.json",
            {"name": name, "unknown": name, "startGame": {"username": "seed"}},
        )
    return root


@pytest.mark.asyncio
@pytest.mark.parametrize("default", [True, False])
async def test_account_editor_uses_one_default_and_separates_logins(
    monkeypatch, root, default
):
    if default:
        write(
            root / "configs/Default.json", {"name": "Default", "unknown": "preferred"}
        )
    original = {file: file.read_bytes() for file in root.rglob("*.json")}
    script = SRAConfig.build()
    await script.activate()
    ids = [script.users.add(SRAUserConfig) for _ in range(2)]
    await script.users.commit()
    first, second = [script.users[uid] for uid in ids]
    expected = "preferred" if default else "current"

    async def editor(_):
        assert [p.name for p in (root / "configs").iterdir()] == ["Default.json"]
        assert read(root / "cache.json") == {
            "ConfigNames": ["Default"],
            "CurrentConfigName": "Default",
            "CurrentConfigIndex": 0,
            "extra": 42,
        }
        path = root / "configs/Default.json"
        data = read(path)
        assert data["name"] == "Default"
        assert data["unknown"] == expected
        if expected == "shared":
            assert "startGame" not in data
        write(
            path,
            {
                **data,
                "unknown": "shared",
                "startGame": {"username": expected, "cloudAccountId": expected},
            },
        )
        with pytest.raises(cli.SRACliError):
            with desktop_workspace():
                pytest.fail("应拒绝并行编辑")

    monkeypatch.setattr(workspace, "_desktop_editor", editor)
    await workspace.edit(script, first)
    expected = "shared"
    await workspace.edit(script, second)
    for user, identity in (
        (first, "preferred" if default else "current"),
        (second, "shared"),
    ):
        async with workspace.workspace(script, user) as ws:
            await ws.deploy("main")
            data = read(root / "configs/Default.json")
            assert data["unknown"] == "shared"
            assert data["startGame"] == {
                "username": identity,
                "cloudAccountId": identity,
            }
    [backup] = root.glob(".mas-before-*")
    assert all(
        (backup / path.relative_to(root)).read_bytes() == contents
        for path, contents in original.items()
    )
    assert [p.name for p in (root / "configs").iterdir()] == ["Default.json"]
    assert read(root / "configs/Default.json")["unknown"] == (
        "preferred" if default else "current"
    )
    assert not (root / ".mas-original").exists()
    assert not any(
        "startGame" in p.read_text()
        for p in (Path("data") / str(script.uid) / "Default").rglob("*.json")
    )


@pytest.mark.asyncio
async def test_cancel_restores_original_and_cannot_overwrite_independent(
    monkeypatch, root
):
    script = SRAConfig.build()
    user = SRAUserConfig.build()
    shared = Profiles(script, user)
    shared.save("main", {"value": "shared"})
    user.info.mode = "independent"
    independent = Profiles(script, user)
    independent.save("main", {"value": "own"})

    async def cancel(_):
        working = root / "configs/Default.json"
        assert read(working)["value"] == "own"
        working.write_text("{")
        raise asyncio.CancelledError

    monkeypatch.setattr(workspace, "_desktop_editor", cancel)
    with pytest.raises(asyncio.CancelledError):
        await workspace.edit(script, user)
    assert independent.load("main")["value"] == "own"
    assert shared.load("main")["value"] == "shared"
    assert read(root / "cache.json")["CurrentConfigName"] == "current"
    assert read(root / "configs/current.json")["unknown"] == "current"


def test_recover_interrupted_takeover_before_checking_current(root):
    backup = root / ".mas-original"
    backup.mkdir()
    (root / "configs").rename(backup / "configs")
    (root / "cache.json").rename(backup / "cache.json")
    write(root / "configs/Default.json", {"unknown": "interrupted"})
    with desktop_workspace(running=True) as (_, seed):
        assert seed["unknown"] == "current"
    assert read(root / "cache.json")["ConfigNames"] == ["old", "current"]
    assert read(root / "configs/current.json")["unknown"] == "current"
    assert not (root / "configs/Default.json").exists()


def test_unknown_current_never_picks_a_random_account(root):
    cache = root / "cache.json"
    cache.write_text(json.dumps({"CurrentConfigName": "missing"}))
    with pytest.raises(cli.SRACliError):
        with desktop_workspace():
            pytest.fail("无法确认当前方案时不能启动")
    assert read(cache)["CurrentConfigName"] == "missing"
    assert (root / "configs/current.json").exists()


@pytest.mark.asyncio
async def test_host_restore_recovers_shared_gameplay_without_replacing_login(root):
    from auto_mas_core import RestoreContext
    from auto_mas_core.host.utils_common_config import restore

    from sra_adapter import PLUGIN

    script = SRAConfig.build()
    await script.activate()
    uid = script.users.add(SRAUserConfig)
    await script.users.commit()
    user = script.users[uid]
    store = Profiles(script, user)
    service = restore.build_restore_service(
        RestoreContext(None, script, str(script.uid), str(uid)),
        list(PLUGIN.decl.restore_pools),
    )
    store.save("main", {"value": 1, "startGame": {"username": "first"}})
    [item] = await service.list("mas")
    store.save("main", {"value": 2, "startGame": {"username": "second"}})
    store.save("echo", {"value": 3})
    await service.restore("mas", item["time"])
    assert store.load("main") == {
        "value": 1,
        "name": "Default",
        "startGame": {"username": "second"},
    }
    with pytest.raises(cli.SRACliError):
        store.load("echo")


@pytest.mark.asyncio
async def test_restore_source_and_account_overrides_without_crossing_accounts(root):
    from auto_mas_core import RestoreContext
    from auto_mas_core.host.utils_common_config import restore

    from sra_adapter import PLUGIN

    script = SRAConfig.build()
    await script.activate()
    first, second = [script.users.add(SRAUserConfig) for _ in range(2)]
    await script.users.commit()
    user = script.users[first]
    peer = script.users[second]

    def service(uid):
        return restore.build_restore_service(
            RestoreContext(None, script, str(script.uid), str(uid)),
            list(PLUGIN.decl.restore_pools),
        )

    user.info.server = "europe"
    user.schedule.echo_day = "wed"
    user.schedule.mail = False
    user.info.id = "private-account"
    user.info.password = "private-password"
    await user.commit()
    shared = Profiles(script, user)
    shared.save(
        "main",
        {
            "startGame": {
                "game.path": "shared",
                "game.channel": 1,
                "username": "credential",
            }
        },
    )
    [snapshot] = await service(first).list("mas")
    assert snapshot["base"] == "shared"
    assert not await service(second).list("mas")
    assert Profiles(script, peer).load("main")["startGame"] == {
        "game.path": "shared",
        "game.channel": 1,
    }
    for path in shared.backups.rglob("*.json"):
        data = path.read_text("utf8")
        assert "private-" not in data and "credential" not in data

    user.info.mode = "independent"
    user.info.server = "cn"
    user.info.if_quick_config = False
    user.schedule.mail = True
    user.schedule.echo_day = "off"
    user.progress.echo = "keep"
    await user.commit()
    own = Profiles(script, user)
    own.save("main", {"startGame": {"game.path": "independent", "username": "newer"}})
    assert own.load("main")["startGame"]["game.path"] == "independent"
    await service(first).restore("mas", snapshot["time"])
    assert user.info.mode == "shared" and user.info.if_quick_config
    assert user.info.server == "europe" and peer.info.server == "cn"
    assert user.schedule.echo_day == "wed" and not user.schedule.mail
    assert peer.schedule.echo_day == "off" and peer.schedule.mail
    assert user.progress.echo == "keep" and user.info.password == "private-password"
    assert shared.load("main")["startGame"] == {
        "game.path": "shared",
        "game.channel": 1,
        "username": "newer",
    }
    assert own.load("main")["startGame"]["game.path"] == "independent"
    assert [p.name for p in shared.directory.iterdir()] == ["Default.json"]


@pytest.mark.asyncio
async def test_restore_shared_without_borrowing_account_or_credentials(root):
    from auto_mas_core import RestoreContext
    from auto_mas_core.host.utils_common_config import restore

    from sra_adapter import PLUGIN

    script = SRAConfig.build()
    await script.activate()
    store = Profiles(script, None)
    service = restore.build_restore_service(
        RestoreContext(None, script, str(script.uid)), list(PLUGIN.decl.restore_pools)
    )
    store.save("main", {"value": "before", "startGame": {"username": "private"}})
    [backup] = await service.list("shared")
    store.save("main", {"value": "after"})
    await service.restore("shared", backup["time"])
    assert store.load("main") == {"name": "Default", "value": "before"}
    assert not list(script.users.values())
    assert not any(
        "private" in f.read_text(encoding="utf8") for f in store.backups.rglob("*.json")
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["success", "failed", "cancelled", "timeout"])
@pytest.mark.parametrize("default", [True, False])
async def test_task_restores_native_files_byte_for_byte(root, default, outcome):
    if default:
        (root / "configs/Default.json").write_bytes(
            b'\xef\xbb\xbf{ "name": "Default", "unknown": 1 }\r\n'
        )
    (root / "configs/notes.txt").write_bytes(b"untouched")
    write(root / "settings.json", {"general": {"isRetryOnTaskFailure": False}})
    before = {
        f.relative_to(root): f.read_bytes() for f in root.rglob("*") if f.is_file()
    }
    script, user = SRAConfig.build(), SRAUserConfig.build()
    try:
        async with workspace.workspace(
            script, user, options={"startGame": {"enabled": True}}
        ) as ws:
            assert all(
                (root / ".mas-original" / name).read_bytes() == data
                for name, data in before.items()
                if name.name != "settings.json"
            )
            await ws.deploy("main")
            assert read(root / "cache.json")["ConfigNames"] == ["Default"]
            assert read(root / "configs/Default.json")["startGame"]["enabled"]
            ws.echo = {"trailblazePower": {"enabled": True}}
            await ws.deploy("echo")
            if outcome == "cancelled":
                raise asyncio.CancelledError
            if outcome == "timeout":
                raise TimeoutError
            # 业务失败会正常退出上下文，和成功一样需要恢复。
            if outcome == "success":
                await ws.deploy("main")
    except (asyncio.CancelledError, TimeoutError):
        if outcome not in ("cancelled", "timeout"):
            raise
    assert {f.name for f in (root / "configs").iterdir()} == {
        name.name for name in before if name.parent == Path("configs")
    }
    assert all((root / name).read_bytes() == data for name, data in before.items())
    assert not (root / ".mas-original").exists()
    assert not list(root.glob(".mas-before-*"))


@pytest.mark.asyncio
async def test_first_run_removes_temporary_selection_and_directory(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    root = tmp_path / "SRA"
    monkeypatch.setattr(cli, "app_data_directory", lambda: root)
    async with workspace.workspace(
        SRAConfig.build(), SRAUserConfig.build(), options={}
    ) as ws:
        await ws.deploy("main")
        assert (root / "configs/Default.json").is_file()
    assert not (root / "configs").exists()
    assert not (root / "cache.json").exists()
