"""验证 SRA 配置的声明式提示、旧配置迁移与账号标签。"""

from auto_mas_core import UiVisibility

from sra_adapter.config import SRAConfig, SRAUserConfig


def _hint(model, group, field):
    return next(
        hint for hint in model._cfg_ui_hints[group] if hint.get("field") == field
    )


def test_declarative_hints_use_host_capabilities():
    run_mode = _hint(SRAConfig, "instance", "run_mode")
    assert run_mode["component"] == "segmented"
    assert [option["value"] for option in run_mode["options"]] == ["cli", "server"]
    assert _hint(SRAConfig, "instance", "exe_path")["path_extensions"] == [
        "exe",
        "bat",
        "cmd",
        "com",
    ]
    assert _hint(SRAConfig, "server", "start_arguments")["show_when"] == {
        "server.auto_start": [True]
    }
    assert _hint(SRAConfig, "server", "start_timeout")["show_when"] == {
        "server.auto_start": [True]
    }
    assert _hint(SRAUserConfig, "account", "open_config_ui")["action_ref"] == "@header"
    assert (
        _hint(SRAUserConfig, "account", "plan_name")["option_source"] == "sra_configs"
    )


def test_string_fields_validate_with_host_rules():
    script = SRAConfig.model_validate(
        {
            "instance": {"arguments": '"unclosed'},
            "server": {"url": "127.0.0.1:5073"},
        }
    )
    assert script.instance.arguments == ""
    assert script.server.url == ""


def test_user_tags_and_notify_visibility():
    user = SRAUserConfig.model_validate(
        {
            "info": {"notes": "备注", "remained_day": 5},
            "account": {"plan_name": "Default"},
        }
    )
    assert [tag.text for tag in user.compute_tags()] == [
        "方案：Default",
        "剩余 5 天",
        "备注",
    ]
    assert user._ui_visibility("notify", "if_send_statistic") is UiVisibility.DISABLE
    user.notify.enabled = True
    assert user._ui_visibility("notify", "if_send_statistic") is UiVisibility.SHOW
