"""PR/collection contract; no host, network or plugin code is needed."""

import subprocess
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

import changelog

OLD = "1.0.5"
NEW = "1.0.6"
HISTORY = "# 更新日志\n\n## [1.0.5]\n\n- 已发内容\n"


class ChangelogTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.write("CHANGELOG.md", HISTORY)
        self.write("changelog.d/README.md", "说明")
        self.version(OLD)
        self.git("init", "-q")
        self.git("config", "core.autocrlf", "false")
        self.git("config", "user.name", "Fixture")
        self.git("config", "user.email", "12+fixture@users.noreply.github.com")
        self.base = self.commit("base")

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        return path

    def version(self, version):
        self.write("pyproject.toml", f'[project]\nversion = "{version}"\n')

    def git(self, *args):
        return subprocess.check_output(["git", "-C", self.root, *args])

    def commit(self, title):
        self.git("add", ".")
        self.git("commit", "-qm", title)
        return self.git("rev-parse", "HEAD").decode().strip()

    def test_ordinary_pr(self):
        self.write("frontend/src/panel.test.ts", "# test fixture")
        self.commit("test only")
        changelog.validate_pr(self.root, self.base, False)
        self.write("src/sra_adapter/example.py", "# fixture")
        self.commit("plugin")
        with self.assertRaisesRegex(ValueError, "恰好新增一个"):
            changelog.validate_pr(self.root, self.base, False)
        changelog.validate_pr(self.root, self.base, False, skip_changelog=True)
        note = self.write("changelog.d/11.fix.md", "修复任务状态显示")
        base_with_note = self.commit("fix")
        changelog.validate_pr(self.root, self.base, False)
        self.write("changelog.d/12.fix.md", "又一个变化")
        with self.assertRaisesRegex(ValueError, "恰好新增一个"):
            changelog.validate_pr(self.root, self.base, False, skip_changelog=True)
        note.unlink()
        with self.assertRaisesRegex(ValueError, "已有碎片"):
            changelog.validate_pr(self.root, base_with_note, False, skip_changelog=True)
        self.version(NEW)
        with self.assertRaisesRegex(ValueError, "版本号"):
            changelog.validate_pr(self.root, self.base, False, skip_changelog=True)

    def test_release(self):
        self.write("changelog.d/11.fix.md", "修复任务状态显示")
        self.commit("fix (#89)")
        self.git("config", "user.email", "person@example.invalid")
        self.write("changelog.d/12.feat.md", "author: alice, @bob\n新增功能")
        self.write("changelog.d/13.change.md", "调整设置")
        base = self.commit("notes")
        day = date(2026, 12, 31)
        with self.assertRaisesRegex(ValueError, "已有日志"):
            changelog.collect(self.root, day)
        self.version(NEW)
        self.assertEqual(changelog.collect(self.root, day), 3)
        self.assertEqual(changelog.collect(self.root, day), 0)
        output = (self.root / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertTrue(output.endswith(HISTORY.split("\n\n", 1)[1]))
        self.assertIn(f"## [{NEW}] - {day}", output)
        self.assertIn("修复任务状态显示 (#89) by @fixture", output)
        self.assertIn("新增功能 (#12) by @alice by @bob", output)
        self.assertIn("调整设置 (#13)\n", output)
        self.assertNotIn("example.invalid", output)
        changelog.validate_pr(self.root, base, True)
        self.write("CHANGELOG.md", output + "\n- 意外改写\n")
        with self.assertRaisesRegex(ValueError, "不一致"):
            changelog.validate_pr(self.root, base, True)


if __name__ == "__main__":
    unittest.main()
