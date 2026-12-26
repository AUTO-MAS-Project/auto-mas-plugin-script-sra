"""验证副本目录缓存与 SRA 公开 tasklist 之间的边界。"""

import asyncio
import json
import time
from datetime import datetime
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from sra_adapter import stages
from sra_adapter.config import SRAConfig, SRASchedule, SRAUserConfig
from sra_adapter.overrides import runtime_options
from sra_adapter.schedule import build_steps

ENTRY = {
    "id": "calyx_golden",
    "name": "拟造花萼（金）",
    "level": 15,
    "levelName": "回忆之蕾",
    "count": 3,
    "runtimes": 2,
    "autoDetect": False,
}


def script_at(root):
    (root / "python").mkdir(parents=True)
    for file in ("python/python.exe", "main.py", "SRA-cli.exe"):
        (root / file).touch()
    return SRAConfig.build(payload={"info": {"path": str(root)}})


@pytest.mark.asyncio
async def test_catalog_reuses_persisted_list_and_falls_back_for_same_install(
    tmp_path, monkeypatch
):
    a, b = script_at(tmp_path / "A"), script_at(tmp_path / "B")
    await a.activate()
    await b.activate()
    config = stages.SRAPluginConfig.build()
    await config.activate()
    service = stages.StageService(config)

    async def query(command):
        await asyncio.sleep(0)
        return stages.Catalog(
            checked_at=time.time(),
            strategies=[stages.Strategy(file="template", title="Guide")],
            stages={
                "calyx_golden": {
                    "name": "拟造花萼（金）",
                    "cost": 10,
                    "max_count": 24,
                    "levels": [{"id": 15, "name": "回忆之蕾"}],
                }
            },
        )

    fetch = AsyncMock(side_effect=query)
    monkeypatch.setattr(stages, "fetch_catalog", fetch)
    first, second = await asyncio.gather(service.read(a, False), service.read(a, False))
    assert first == second and first.data["calyx_golden"].levels[0].id == 15
    assert fetch.await_count == 1
    saved = config.stage_cache.content
    restored = stages.SRAPluginConfig.build(payload={"stage_cache": {"content": saved}})
    await restored.activate()
    service = stages.StageService(restored)
    fetch.side_effect = TimeoutError()
    assert await service.read(a, False) == first
    assert fetch.await_count == 1
    retry = await service.read(a, True)
    assert (
        retry.stale
        and retry.data == first.data
        and restored.stage_cache.content == saved
    )
    fetch.side_effect = None
    fetch.return_value = (await query(None)).model_copy(update={"strategies": None})
    assert await service.read(a, True) == retry
    assert restored.stage_cache.content == saved
    fetch.side_effect = TimeoutError()
    with pytest.raises(TimeoutError):
        await service.read(b, False)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["shared", "independent"])
async def test_stages_only_affect_an_enabled_override(mode):
    rows = [ENTRY, dict(ENTRY, level=1, levelName="另一关", autoDetect=True)]
    user = SRAUserConfig.build(payload={"info": {"mode": mode}})
    await user.activate()

    def patch():
        steps, _ = build_steps(user, datetime.now().astimezone())
        return runtime_options(user, steps, None)

    async def change(group, **values):
        await user.update(SRAUserConfig.model_validate({group: values}))

    await change("schedule", power_stages=json.dumps(rows))
    assert patch()["trailblazePower"]["tasklist"] == rows
    await change("info", if_quick_config=False)
    assert "trailblazePower" not in patch()
    await change("info", if_quick_config=True)
    await change("schedule", power=False)
    assert "trailblazePower" not in patch()
    await change("schedule", power=True)
    assert patch()["trailblazePower"]["tasklist"] == rows
    await change("schedule", power_stages="[]")
    assert patch()["trailblazePower"]["tasklist"] == []


@pytest.mark.parametrize(
    "invalid", [{"count": 0}, {"runtimes": 100}, {"level": -1}, {"autoDetect": "false"}]
)
def test_reject_invalid_stage(invalid):
    with pytest.raises(ValidationError):
        SRASchedule(power_stages=json.dumps([{**ENTRY, **invalid}]))


def test_parse_catalog_only_keeps_public_choices():
    stages_data = {
        "echo_of_war": {
            "name": "历战余响",
            "cost": 30,
            "max_count": 3,
            "levels": [{"id": 9, "name": "坏灭的喜剧"}],
        }
    }
    strategies = [{"file": "template", "title": "Guide", "share_code": "private"}]
    output = b"noise\n{bad json}\n" + b"\n".join(
        json.dumps({"success": True, "data": data}).encode()
        for data in (stages_data, strategies)
    )
    catalog = stages.parse_catalog(output)
    assert catalog.stages["echo_of_war"].levels[0].id == 9
    assert catalog.strategies == [stages.Strategy(file="template", title="Guide")]
    assert "private" not in catalog.model_dump_json()


@pytest.mark.parametrize(
    "values",
    [
        {"echo_stage": '{"id":1}'},
        {"echo_count": 4},
        {"currency_strategy": '{"file":"../other","index":0}'},
        {"currency_strategy": '{"file":"template","index":-1}'},
        {"divergent_runs": 0},
    ],
)
def test_reject_invalid_weekly_choice(values):
    with pytest.raises(ValidationError):
        SRASchedule(**values)
