"""验证已安装的 SRA 插件和市场元数据。"""

import json
import re
from email.parser import BytesParser
from pathlib import Path
from urllib.parse import urlsplit
from zipfile import ZipFile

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
