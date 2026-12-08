# ruff: noqa: S101

from pathlib import Path

from click.testing import CliRunner

from robotframework_find_unused.cli import cli
from test.atest.utils import AcceptanceTest


class TestCommandAcceptance(AcceptanceTest):
    def test_keywords_command_with_inner_keywords(self):
        self.run_test(
            ["keywords", "./robot", "--show-count", "--library", "include"],
            "./expected_output.log",
            __file__,
        )


def test_keywords_command_recognizes_test_method_helper(tmp_path: Path) -> None:
    """CLI excludes a test-method helper while still reporting unrelated functions."""
    (tmp_path / "test_widget.py").write_text(
        "import unittest\n"
        "def create_sample():\n"
        "    return 1\n"
        "def unused_helper():\n"
        "    return 2\n"
        "class SampleTests(unittest.TestCase):\n"
        "    def test_sample(self):\n"
        "        create_sample()\n",
        encoding="utf8",
    )

    result = CliRunner().invoke(cli, ["keywords", str(tmp_path)])

    assert result.exit_code == 1, result.output
    assert "Unused Helper" in result.output
    assert "Create Sample" not in result.output
