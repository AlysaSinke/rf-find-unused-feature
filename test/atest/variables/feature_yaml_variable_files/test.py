# ruff: noqa: S101, PLR2004

from pathlib import Path

import pytest
import robot
from click.testing import CliRunner, Result
from packaging.version import Version

from robotframework_find_unused.cli import cli
from test.atest.utils import AcceptanceTest


class TestCommandAcceptance(AcceptanceTest):
    def test_variables_feature_yaml_variable_files(self):
        self.run_test(
            ["variables", "./robot"],
            "./expected_output.log",
            __file__,
            expected_exit_code=2,
        )


@pytest.mark.parametrize("extension", ["yaml", "yml"])
@pytest.mark.parametrize(
    "scenario",
    [
        """
  Background:
    Given I use ${SHARED_LABEL}
  Scenario: Use collections
    When I use @{SHARED_ITEMS}
    Then I use ${SHARED_OPTIONS.value}
""",
        """
  Scenario: Use a data table
    Given I use these values
      | value                    |
      | ${SHARED_LABEL}          |
      | @{SHARED_ITEMS}          |
      | ${SHARED_OPTIONS}[value] |
""",
        """
  Scenario Outline: Use an examples value
    Given I use <value>
    Examples:
      | value                    |
      | ${SHARED_LABEL}          |
      | @{SHARED_ITEMS}          |
    Examples:
      | value                    |
      | ${SHARED_OPTIONS.value}  |
""",
    ],
    ids=["steps", "data-table", "examples"],
)
def test_feature_yaml_usage_keeps_definition_scope(
    tmp_path: Path,
    extension: str,
    scenario: str,
) -> None:
    """Feature-only uses must not be lost or applied to unrelated YAML definitions."""
    definitions: str = (
        "shared label: text\nshared_items: [first, second]\nshared options: {value: text}\n"
    )
    files: dict[str, str] = {
        f"feature.{extension}": definitions + "unused_note: text\n",
        f"robot.{extension}": definitions,
        f"unrelated.{extension}": definitions,
        "suite/__init__.robot": "*** Settings ***\nResource    ../feature.resource\n",
        "feature.resource": "*** Settings ***\nResource    ./variables.resource\n",
        "variables.resource": f"*** Settings ***\nVariables    ./feature.{extension}\n",
        "robot.resource": (
            f"*** Settings ***\nVariables    ./robot.{extension}\n"
            "*** Keywords ***\nUse Values\n"
            "    Log    ${shared label}\n"
            "    Log Many    @{shared_items}\n"
            "    Log    &{shared options}\n"
        ),
        "unrelated.resource": f"*** Settings ***\nVariables    ./unrelated.{extension}\n",
        "suite/nested/usage.feature": (
            "Feature: ${unused_note} is only descriptive\n"
            "  This description mentions ${unused_note}.\n"
            "  # Given I use ${unused_note}\n"
            "  # | ${unused_note} |\n" + scenario
        ),
    }
    for relative_path, content in files.items():
        path: Path = tmp_path / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf8")

    result: Result = CliRunner().invoke(cli, ["variables", str(tmp_path)])

    assert result.exit_code == 4, result.output
    assert result.output.endswith(
        "Found 4 unused variables:\n"
        f"    ./feature.{extension}\n"
        "        4: ${unused_note}\n"
        f"    ./unrelated.{extension} [only unused variables]\n"
        "        1: ${shared label}\n"
        "        2: @{shared_items}\n"
        "        3: &{shared options}\n",
    )


def test_feature_examples_resolve_yaml_selector_values(tmp_path: Path) -> None:
    """Expanded examples must feed the embedded selector, not unrelated columns."""
    files: dict[str, str] = {
        "__init__.robot": "*** Settings ***\nResource    ./steps.resource\n",
        "steps.resource": (
            "*** Settings ***\nVariables    ./variables.yaml\n"
            '*** Keywords ***\nI Choose Widget "${choice}"\n'
            "    Log    ${widget ${choice}}\n"
        ),
        "variables.yaml": "widget alpha: first\nwidget beta: second\n",
        "usage.feature": (
            "Feature: Choose a widget\n"
            "  Scenario Outline: Choose from an example\n"
            '    When I choose widget "<label>"\n'
            "    Examples:\n"
            "      | label | other |\n"
            "      | Alpha | Beta  |\n"
        ),
    }
    for relative_path, content in files.items():
        (tmp_path / relative_path).write_text(content, encoding="utf8")

    result: Result = CliRunner().invoke(cli, ["variables", str(tmp_path)])

    assert result.exit_code == 1, result.output
    assert result.output.endswith(
        "Found 1 unused variables:\n    ./variables.yaml\n        2: ${widget beta}\n",
    )


def test_feature_selector_pairs_preserve_call_and_keyword_context(tmp_path: Path) -> None:
    """Two selectors must use actual pairs, not a Cartesian product or another keyword's calls."""
    files: dict[str, str] = {
        "__init__.robot": "*** Settings ***\nResource    ./steps.resource\n",
        "steps.resource": (
            "*** Settings ***\nVariables    ./variables.yaml\n"
            "*** Keywords ***\nI Read ${state} For ${kind}\n"
            "    Log    ${anchor}\n"
            "    Log    ${${kind} ${state} label}\n"
            "I Mention ${state} For ${kind}\n"
            "    No Operation\n"
        ),
        "variables.yaml": (
            "alpha current label: first\n"
            "alpha next label: unused\n"
            "beta current label: unused\n"
            "beta next label: second\n"
            "gamma old label: unused\n"
            "anchor: value\n"
        ),
        "usage.feature": (
            "Feature: Read paired values\n"
            "  Scenario Outline: Read one pair\n"
            "    When I read <phase> for <item>\n"
            "    Examples:\n"
            "      | phase   | item  |\n"
            "      | CURRENT | ALPHA |\n"
            "      | next    | beta  |\n"
            "  Scenario: Mention another pair without reading it\n"
            "    When I mention old for gamma\n"
        ),
    }
    for relative_path, content in files.items():
        (tmp_path / relative_path).write_text(content, encoding="utf8")

    result: Result = CliRunner().invoke(cli, ["variables", str(tmp_path)])

    assert result.exit_code == 3, result.output
    assert result.output.endswith(
        "Found 3 unused variables:\n"
        "    ./variables.yaml\n"
        "        2: ${alpha next label}\n"
        "        3: ${beta current label}\n"
        "        5: ${gamma old label}\n",
    )


@pytest.mark.skipif(Version(robot.get_version()) < Version("7.0"), reason="VAR requires Robot 7")
def test_local_selector_alias_preserves_runtime_branches_and_scope(tmp_path: Path) -> None:
    """A local alias may compose runtime selectors, but cannot leak or outlive reassignment."""
    resource: Path = tmp_path / "steps.resource"
    resource.write_text(
        "*** Variables ***\n"
        "${ENV}    DEV\n"
        "${ENTITY}    ONE\n"
        "${OPTION_DEV_ONE}    first\n"
        "${OPTION_DEV_TWO}    second\n"
        "${OPTION_QA_ONE}    third\n"
        "${OPTION_QA_TWO}    fourth\n"
        "${UNRELATED_VALUE}    unused\n"
        "${SPARE_DEV_ONE}    unused\n"
        "${SPARE_QA_TWO}    unused\n"
        "${SECOND_DEV_ONE}    unused\n"
        "${SECOND_QA_TWO}    unused\n"
        "*** Keywords ***\n"
        "Use Options\n"
        "    VAR    ${ENV}    DEV\n"
        "    VAR    ${choice_key}    ${ENV}_${ENTITY}\n"
        "    Log    ${OPTION_${choice_key}}\n"
        "Other Scope\n"
        "    Log    ${SPARE_${choice_key}}\n"
        "Reassign The Alias\n"
        "    VAR    ${choice_key}    ${ENV}_${ENTITY}\n"
        "    ${choice_key} =    Get Time\n"
        "    Log    ${SECOND_${choice_key}}\n",
        encoding="utf8",
    )

    result: Result = CliRunner().invoke(cli, ["variables", str(tmp_path)])

    assert result.exit_code == 5, result.output
    assert result.output.endswith(
        "Found 5 unused variables:\n"
        "    ./steps.resource [orphan-file]\n"
        "        8: ${UNRELATED_VALUE}\n"
        "        9: ${SPARE_DEV_ONE}\n"
        "        10: ${SPARE_QA_TWO}\n"
        "        11: ${SECOND_DEV_ONE}\n"
        "        12: ${SECOND_QA_TWO}\n",
    )
