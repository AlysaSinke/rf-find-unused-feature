from pathlib import Path

import pytest
from click.testing import CliRunner

from robotframework_find_unused.cli import cli
from test.atest.utils import AcceptanceTest


class TestCommandAcceptance(AcceptanceTest):
    def test_variables_command_reports_orphaned_variable_files(self):
        """A yaml variable file that no `Variables` setting ever imports must still be reported."""
        self.run_test(
            ["variables", "./robot_test_data"],
            "./expected_output.log",
            __file__,
            expected_exit_code=1,
        )


@pytest.mark.parametrize(
    ("filename", "content"),
    [("unused.yaml", "unused widget: value\n"), ("unused.json", '{"unused widget": "value"}\n')],
)
def test_unimported_data_file_without_variable_uses(
    tmp_path: Path,
    filename: str,
    content: str,
) -> None:
    """Report unimported definitions even if no variable is used."""
    (tmp_path / "suite.robot").write_text(
        "*** Test Cases ***\nExample\n    No Operation\n",
        encoding="utf8",
    )
    (tmp_path / filename).write_text(content, encoding="utf8")

    result = CliRunner().invoke(cli, ["variables", str(tmp_path)])

    assert result.exit_code == 1, result.output
    assert "Found 0 variable uses" in result.output
    assert f"./{filename}" in result.output
    assert "${unused widget}" in result.output


def test_data_root_limits_only_unimported_files(tmp_path: Path) -> None:
    """Restrict orphan discovery without excluding imported variable files."""
    data_root = tmp_path / "data"
    data_root.mkdir()
    (data_root / "orphan.yml").write_text("orphan widget: value\n", encoding="utf8")
    (tmp_path / "ignored.yaml").write_text("ignored widget: value\n", encoding="utf8")
    (tmp_path / "imported.yaml").write_text("imported widget: value\n", encoding="utf8")
    (tmp_path / "suite.robot").write_text(
        "*** Settings ***\nVariables    imported.yaml\n"
        "*** Test Cases ***\nExample\n    No Operation\n",
        encoding="utf8",
    )

    result = CliRunner().invoke(
        cli,
        ["variables", str(tmp_path), "--variable-data-root", str(data_root)],
    )

    assert result.exit_code == 2, result.output
    assert "${orphan widget}" in result.output
    assert "${imported widget}" in result.output
    assert "${ignored widget}" not in result.output


def test_invalid_unimported_data_file_reports_error(tmp_path: Path) -> None:
    """Report invalid candidate files and fail the run."""
    (tmp_path / "suite.robot").write_text(
        "*** Test Cases ***\nExample\n    No Operation\n",
        encoding="utf8",
    )
    (tmp_path / "bad.yaml").write_text("items: [\n", encoding="utf8")
    (tmp_path / "valid.yaml").write_text("widget: value\n", encoding="utf8")

    result = CliRunner().invoke(cli, ["variables", str(tmp_path)])

    assert result.exit_code == 255, result.output
    assert "[ ERROR ]" in result.output
    assert "bad.yaml" in result.output
    assert "${widget}" in result.output


def test_unimported_non_mapping_data_file_is_skipped(tmp_path: Path) -> None:
    """Skip non-mapping data files with an explicit notice."""
    (tmp_path / "suite.robot").write_text(
        "*** Test Cases ***\nExample\n    No Operation\n",
        encoding="utf8",
    )
    (tmp_path / "items.yaml").write_text("- first\n- second\n", encoding="utf8")
    (tmp_path / "valid.yaml").write_text("widget: value\n", encoding="utf8")

    result = CliRunner().invoke(cli, ["variables", str(tmp_path)])

    assert result.exit_code == 1, result.output
    assert "Skipping non-mapping data file: ./items.yaml" in result.output
    assert "${widget}" in result.output


@pytest.mark.parametrize("output_options", [[], ["--filter", "*unused*"], ["--show-count"]])
def test_file_labels_distinguish_orphans_and_unused_definitions(
    tmp_path: Path,
    output_options: list[str],
) -> None:
    """File labels reflect all definitions, not only the displayed variable subset."""
    (tmp_path / "suite.robot").write_text(
        "*** Settings ***\nVariables    mixed.yaml\nVariables    idle.yaml\n"
        "*** Test Cases ***\nExample\n    Log    ${used widget}\n",
        encoding="utf8",
    )
    (tmp_path / "mixed.yaml").write_text(
        "used widget: value\nunused widget: value\n",
        encoding="utf8",
    )
    (tmp_path / "idle.yaml").write_text("unused label: value\n", encoding="utf8")
    (tmp_path / "orphan.yaml").write_text("unused option: value\n", encoding="utf8")

    result = CliRunner().invoke(cli, ["variables", str(tmp_path), *output_options])

    assert result.exit_code == 3, result.output
    assert "./orphan.yaml" in result.output
    lines = result.output.splitlines()
    orphan_line = next(line for line in lines if "./orphan.yaml" in line)
    idle_line = next(line for line in lines if "./idle.yaml" in line)
    mixed_lines = [line for line in lines if "./mixed.yaml" in line]
    assert "[orphan-file] [only unused variables]" in orphan_line
    assert "[only unused variables]" in idle_line
    assert "[orphan-file]" not in idle_line
    assert all("[only unused variables]" not in line for line in mixed_lines)
    assert all("[orphan-file]" not in line for line in mixed_lines)


def test_ignored_definitions_prevent_only_unused_label(tmp_path: Path) -> None:
    """An ignored definition's unknown usage must not imply that the entire file is unused."""
    (tmp_path / "suite.robot").write_text(
        "*** Settings ***\nVariables    values.yaml\n"
        "*** Test Cases ***\nExample\n    Log    ${used widget}\n",
        encoding="utf8",
    )
    (tmp_path / "values.yaml").write_text(
        "used widget: value\nunused widget: value\n",
        encoding="utf8",
    )

    result = CliRunner().invoke(
        cli,
        ["variables", str(tmp_path), "--ignore-variable", "used widget"],
    )

    assert result.exit_code == 1, result.output
    assert "./values.yaml" in result.output
    assert "[only unused variables]" not in result.output
    assert "[orphan-file]" not in result.output


def test_duplicate_name_labels_use_each_definition_file(tmp_path: Path) -> None:
    """A same-named use in one imported file does not hide an orphan's unused definition."""
    (tmp_path / "suite.robot").write_text(
        "*** Settings ***\nVariables    active.yaml\nVariables    idle.yaml\n"
        "*** Test Cases ***\nExample\n    Log    ${shared widget}\n",
        encoding="utf8",
    )
    (tmp_path / "active.yaml").write_text("shared widget: active\n", encoding="utf8")
    (tmp_path / "idle.yaml").write_text("unused widget: idle\n", encoding="utf8")
    (tmp_path / "orphan.yaml").write_text(
        "shared widget: orphan\nunused widget: orphan\n",
        encoding="utf8",
    )

    result = CliRunner().invoke(cli, ["variables", str(tmp_path)])

    assert result.exit_code == 3, result.output
    assert "./active.yaml" not in result.output
    assert "./idle.yaml [only unused variables]" in result.output
    assert "./orphan.yaml [orphan-file] [only unused variables]" in result.output


def test_implicit_feature_resources_and_literal_imports_are_not_orphans(tmp_path: Path) -> None:
    """Use the same implicit and literal runtime import edges as duplicate-scope analysis."""
    (tmp_path / "steps").mkdir()
    (tmp_path / "suite.feature").write_text(
        "Feature: Example\n  Scenario: Example\n    Given I load values\n",
        encoding="utf8",
    )
    (tmp_path / "steps" / "actions.resource").write_text(
        "*** Variables ***\n${unused widget}    value\n"
        "*** Keywords ***\nI Load Values\n    Import Variables    values.yaml\n",
        encoding="utf8",
    )
    (tmp_path / "values.yaml").write_text("unused label: value\n", encoding="utf8")

    result = CliRunner().invoke(cli, ["variables", str(tmp_path)])

    assert result.exit_code == 2, result.output
    assert "./steps/actions.resource [only unused variables]" in result.output
    assert "./values.yaml [only unused variables]" in result.output
    assert "[orphan-file]" not in result.output


# ruff: noqa: S101, PLR2004
