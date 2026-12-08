# ruff: noqa: S101, PLR2004

from pathlib import Path

import pytest
import robot
from click.testing import CliRunner, Result
from packaging.version import Version

from robotframework_find_unused.cli import cli
from test.atest.utils import AcceptanceTest


class TestCommandAcceptance(AcceptanceTest):
    def test_variables_command_narrows_duplicate_uses_by_import_scope(self):
        """A same-named variable used via one import chain must not hide an unused sibling."""
        self.run_test(
            ["variables", "./robot_test_data"],
            "./expected_output.log",
            __file__,
            expected_exit_code=1,
        )


@pytest.mark.skipif(Version(robot.get_version()) < Version("7.0"), reason="VAR requires Robot 7")
@pytest.mark.parametrize(
    "writer_location",
    ["suite", "resource", "resource-with-default", "resource-with-yaml-default"],
)
def test_runtime_value_is_read_in_the_same_execution_context(
    tmp_path: Path,
    writer_location: str,
) -> None:
    """Suite/test values can flow to another resource, but not to an unrelated test suite."""
    files: dict[str, str] = {
        "active/steps/reader.resource": (
            "*** Variables ***\n${shared value}    fallback\n"
            "*** Keywords ***\nI Read The Value\n    Log    ${shared value}\n"
        ),
        "other/usage.robot": (
            "*** Test Cases ***\nOther Suite\n"
            "    VAR    ${shared value}    unrelated    scope=TEST\n"
        ),
    }
    if writer_location == "suite":
        files["active/usage.robot"] = (
            "*** Settings ***\nResource    ./steps/reader.resource\n"
            "*** Test Cases ***\nPublish And Read\n"
            "    VAR    ${shared value}    active    scope=SUITE\n"
            "    I Read The Value\n"
        )
    else:
        files["active/steps/writer.resource"] = (
            "*** Keywords ***\nI Publish The Value\n"
            "    VAR    ${shared value}    active    scope=TEST\n"
        )
        files["active/usage.feature"] = (
            "Feature: Publish and read\n"
            "  Scenario: Share a test value between resources\n"
            "    Given I publish the value\n"
            "    Then I read the value\n"
        )
        if writer_location in ("resource-with-default", "resource-with-yaml-default"):
            files["active/steps/reader.resource"] = (
                "*** Keywords ***\nI Read The Value\n    Log    ${shared value}\n"
            )
            if writer_location == "resource-with-default":
                settings: str = "*** Variables ***\n${shared value}    initial\n"
            else:
                settings = "*** Settings ***\nVariables    ./values.yaml\n"
                files["active/steps/values.yaml"] = "shared value: initial\n"
            files["active/steps/writer.resource"] = settings + files["active/steps/writer.resource"]
            files["active/usage.feature"] = (
                "Feature: Read defaults and runtime values\n"
                "  Scenario: Read before and after publishing\n"
                "    Given I read the value\n"
                "    When I publish the value\n"
                "    Then I read the value\n"
            )
    for relative_path, content in files.items():
        path: Path = tmp_path / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf8")

    result: Result = CliRunner().invoke(cli, ["variables", str(tmp_path)])

    assert result.exit_code == 1, result.output
    assert result.output.endswith(
        "Found 1 unused variables:\n"
        "    ./other/usage.robot [only unused variables]\n"
        "        3: ${shared value}\n",
    )
