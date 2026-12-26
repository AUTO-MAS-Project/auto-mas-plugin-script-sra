"""验证已安装的 SRA 插件和市场元数据。"""

import json
import re
from email.parser import BytesParser
from pathlib import Path
from urllib.parse import urlsplit
from zipfile import ZipFile

import pytest

import sra_adapter


def _check_market_metadata(archive):
    [path] = [p for p in archive.namelist() if p.endswith(".dist-info/METADATA")]
    info = BytesParser().parsebytes(archive.read(path))
    for item in info.get_all("Project-URL", []):
        _, url = item.split(",", 1)
        parsed = urlsplit(url.strip())
        assert parsed.scheme in {"https", "http"} and parsed.netloc
    body = info.get_payload(decode=True).decode("utf-8")
    match = re.match(r"^\s*<!--\s*auto-mas:i18n\s+(.*?)\s*-->", body, re.DOTALL)
    assert match, "wheel 缺少插件市场多语言展示声明"
    display = json.loads(match[1])
    for locale in ("zh_CN", "en", "ja"):
        for field in ("display_name_i18n", "description_i18n"):
            value = display[field].get(locale)
            assert isinstance(value, str) and value.strip(), (field, locale)
        tags = display["tags_i18n"].get(locale)
        assert (
            isinstance(tags, list)
            and tags
            and all(isinstance(tag, str) and tag.strip() for tag in tags)
        ), locale


def test_installed_plugin():
    assert sra_adapter.PLUGIN is sra_adapter.SRAAdapterPlugin
    assert sra_adapter.PLUGIN_API_VERSION == "6"
    resources = Path(sra_adapter.__file__).parent / "i18n"
    assert {"zh-CN.json", "en-US.json", "ja-JP.json"} <= {
        p.name for p in resources.glob("*.json")
    }


def test_distribution():
    [wheel] = (Path(__file__).resolve().parents[1] / "dist").glob("*.whl")
    with ZipFile(wheel) as archive:
        _check_market_metadata(archive)
        icon = archive.read("sra_adapter/auto_mas_icon.png")
        assert icon.startswith(b"\x89PNG\r\n\x1a\n")


def test_account_and_script_translations_and_assets():
    from sra_adapter.config import SRAConfig, SRAUserConfig

    root = Path(sra_adapter.__file__).parent
    locales = [
        json.loads((root / "i18n" / f"{language}.json").read_text("utf-8"))
        for language in ("zh-CN", "en-US", "ja-JP")
    ]
    assert all(
        messages.keys() == locales[0].keys() and all(messages.values())
        for messages in locales
    )
    for scope, entry, groups in [
        (
            "script",
            SRAConfig,
            {
                "info": ("path",),
                "execution_session": ("target",),
                "game": ("game_id",),
                "run": None,
                "instance": None,
                "server": None,
            },
        ),
        (
            "user",
            SRAUserConfig,
            {
                "info": (
                    "id",
                    "password",
                    "server",
                    "mode",
                    "if_quick_config",
                    "remained_day",
                    "notes",
                ),
                "schedule": None,
            },
        ),
    ]:
        for group, names in groups.items():
            fields = entry.model_fields[group].annotation.model_fields
            for name in names or fields:
                path = f"config.{group}.{name}"
                prefix = f"plugins.sra_adapter.{scope}.{path}"
                assert (
                    f"{prefix}.label" in locales[0]
                    or f"plugins.sra_adapter.{path}.label" in locales[0]
                )
                if fields[name].annotation is int:
                    assert f"{prefix}.unit" in locales[0]
    for field in (
        "hard_time_limit",
        "routine_time_limit",
        "weekly_time_limit",
        "proxy_times_limit",
    ):
        assert (
            f"plugins.sra_adapter.script.config.run.{field}.valueLabels.0" in locales[0]
        )
    assert (
        "plugins.sra_adapter.user.config.info.remained_day.valueLabels.-1" in locales[0]
    )
    manifest = json.loads((root / "ui/manifest.json").read_text("utf-8"))
    web = manifest["pages"]["user"]["web"]
    for asset in [web["entry"], *web["styles"]]:
        assert (root / "ui" / asset).stat().st_size > 0


@pytest.mark.asyncio
async def test_script_editor_starts_with_script_and_game():
    from sra_adapter.config import SRAConfig

    script = SRAConfig.build()
    await script.activate()
    hints = script.ui.hints
    assert list(hints)[:2] == ["info", "game"]
    assert [field["field"] for field in hints["info"] if field["editable"]][:2] == [
        "name",
        "path",
    ]


@pytest.mark.asyncio
async def test_management_fields_and_tags_use_the_host_contract(monkeypatch):
    from auto_mas_core.host.core import I18n

    from sra_adapter.config import SRAUserConfig
    from sra_adapter.schedule import SERVERS

    monkeypatch.setattr(I18n, "plugin_text", lambda name, key: key)
    user = SRAUserConfig.build(
        payload={
            "info": {"password": "sample", "id": "demo", "notes": "note"},
            "schedule": {"echo_day": "mon"},
        }
    )
    await user.activate()
    hints = {hint["field"]: hint for hint in user.ui.hints["info"]}
    assert hints["password"]["secret"] and not hints["password"]["masked"]
    assert [o["value"] for o in hints["server"]["options"]] == list(SERVERS)
    assert user.info.server == "cn"

    def tags():
        data = user.model_dump(mode="json", context={"audience": "api"})["info"]
        assert data["password"] == "sample"
        return {row["text"] for row in data["tags"]}

    assert {
        "summary.unknown",
        "summary.power",
        "summary.echo_due",
        "summary.notes",
    } <= tags()
    user.info.if_quick_config = False
    user.info.last_result = "完成"
    await user.commit()
    assert tags() == {
        "summary.success",
        "summary.today",
        "summary.unlimited",
        "summary.notes",
    }

    monkeypatch.setattr(sra_adapter.schedule, "is_worker", lambda: True)
    assert not user.compute_tags()
