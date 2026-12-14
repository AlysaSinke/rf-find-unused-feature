# ruff: noqa: S101, PLR2004

from pathlib import Path

import pytest
from click.testing import CliRunner

from robotframework_find_unused.cli import cli


@pytest.mark.parametrize("access", ["${widget.nl}", "${widget}[nl]"])
@pytest.mark.parametrize("extension", ["yaml", "json"])
def test_reports_unused_dictionary_entry(
    tmp_path: Path,
    extension: str,
    access: str,
) -> None:
    """Keep the used root and key while reporting the unused key at its own source line."""
    content = (
        "widget:\n  nl: first\n  en: second\n"
        if extension == "yaml"
        else '{\n  "widget": {\n    "nl": "first",\n    "en": "second"\n  }\n}\n'
    )
    (tmp_path / f"values.{extension}").write_text(content, encoding="utf8")
    (tmp_path / "suite.robot").write_text(
        f"*** Settings ***\nVariables    values.{extension}\n"
        f"*** Test Cases ***\nExample\n    Log    {access}\n",
        encoding="utf8",
    )

    result = CliRunner().invoke(cli, ["variables", str(tmp_path)])

    assert result.exit_code == 1, result.output
    expected_line = 3 if extension == "yaml" else 4
    assert f"{expected_line}: ${{widget}}[en]" in result.output
    assert "${widget}[nl]" not in result.output
    assert "[only unused variables]" not in result.output


@pytest.mark.parametrize(
    "access",
    ["${widget}", "&{widget}", "${widget}[${key}]", "$widget", "${${name}}", r"${widget}[n\l]"],
)
def test_whole_or_unresolved_dictionary_access_preserves_entries(
    tmp_path: Path,
    access: str,
) -> None:
    """Passing, expanding, evaluating or dynamically indexing a dictionary may use every key."""
    (tmp_path / "values.yaml").write_text("widget:\n  nl: first\n  en: second\n", encoding="utf8")
    call = f"Evaluate    {access}" if access.startswith("$widget") else f"Log    {access}"
    (tmp_path / "suite.robot").write_text(
        f"*** Settings ***\nVariables    values.yaml\n*** Test Cases ***\nExample\n    {call}\n",
        encoding="utf8",
    )

    result = CliRunner().invoke(cli, ["variables", str(tmp_path)])

    assert result.exit_code == 0, result.output
    assert "Found 0 unused variables:" in result.output


@pytest.mark.parametrize(
    "access",
    ["${widget.nl.label}", "${widget}[nl][label]", "${widget.nl}[label]"],
)
def test_nested_entries_report_unused_subtrees_once(tmp_path: Path, access: str) -> None:
    """Keep ancestors of a used key and report unused branches without repeated descendants."""
    (tmp_path / "values.yaml").write_text(
        "widget:\n  nl:\n    label: first\n    hint: unused\n  en:\n    label: second\n",
        encoding="utf8",
    )
    (tmp_path / "suite.robot").write_text(
        "*** Settings ***\nVariables    values.yaml\n"
        f"*** Test Cases ***\nExample\n    Log    {access}\n",
        encoding="utf8",
    )

    result = CliRunner().invoke(cli, ["variables", str(tmp_path)])

    assert result.exit_code == 2, result.output
    assert "4: ${widget}[nl][hint]" in result.output
    assert "5: ${widget}[en]" in result.output
    assert "${widget}[en][label]" not in result.output
    assert "2: ${widget}[nl]\n" not in result.output


@pytest.mark.parametrize("access", ["${widget}[Key]", "${widget.Key}"])
def test_dictionary_keys_remain_case_sensitive(tmp_path: Path, access: str) -> None:
    """Robot variable-name normalization must not merge dictionary keys."""
    (tmp_path / "values.yaml").write_text(
        "widget:\n  Key: first\n  key: second\n  other_key: third\n  otherkey: fourth\n",
        encoding="utf8",
    )
    (tmp_path / "suite.robot").write_text(
        "*** Settings ***\nVariables    values.yaml\n"
        f"*** Test Cases ***\nExample\n    Log    {access}\n"
        "    Log    ${widget}[other_key]\n",
        encoding="utf8",
    )

    result = CliRunner().invoke(cli, ["variables", str(tmp_path)])

    assert result.exit_code == 2, result.output
    assert "3: ${widget}[key]" in result.output
    assert "5: ${widget}[otherkey]" in result.output
    assert "${widget}[Key]" not in result.output
    assert "${widget}[other_key]" not in result.output


@pytest.mark.parametrize("declaration", ["section", "runtime", "python"])
def test_other_dictionary_definition_sources(tmp_path: Path, declaration: str) -> None:
    """Static Robot dictionary cells and imported Python mappings expose individual entries."""
    if declaration == "python":
        (tmp_path / "values.py").write_text(
            "WIDGET = {'nl': 'first', 'en': 'second'}\n",
            encoding="utf8",
        )
        settings = "*** Settings ***\nVariables    values.py\n"
        body = "*** Test Cases ***\nExample\n    Log    ${widget.nl}\n"
        expected = "${WIDGET}[en]"
    elif declaration == "section":
        settings = "*** Variables ***\n&{widget}    nl=first\n...    en=second\n"
        body = "*** Test Cases ***\nExample\n    Log    ${widget.nl}\n"
        expected = "3: ${widget}[en]"
    else:
        settings = ""
        body = (
            "*** Test Cases ***\nExample\n"
            "    VAR    &{widget}    nl=first    en=second    scope=TEST\n"
            "    Log    ${widget.nl}\n"
        )
        expected = "3: ${widget}[en]"
    (tmp_path / "suite.robot").write_text(settings + body, encoding="utf8")

    result = CliRunner().invoke(cli, ["variables", str(tmp_path)])

    assert result.exit_code == 1, result.output
    assert expected in result.output


@pytest.mark.parametrize(
    "kind",
    ["step", "table", "examples", "dynamic", "collection", "named-key"],
)
def test_feature_and_keyword_dictionary_accesses(tmp_path: Path, kind: str) -> None:
    """Feature-only uses and dynamic root names retain the selected dictionary key."""
    (tmp_path / "steps").mkdir()
    (tmp_path / "values.yaml").write_text("widget:\n  nl: first\n  en: second\n", encoding="utf8")
    feature = "Feature: Example\n  Scenario: Example\n    Given I use ${widget.nl}\n"
    keyword = "I Use ${value}\n    No Operation\n"
    if kind == "table":
        feature = (
            "Feature: Example\n  Scenario: Example\n"
            "    Given I use these values\n      | ${widget}[nl] |\n"
        )
        keyword = "I Use These Values\n    No Operation\n"
    elif kind == "examples":
        feature = (
            "Feature: Example\n  Scenario Outline: Example\n    Given I use <value>\n"
            "    Examples:\n      | value |\n      | ${widget.nl} |\n"
        )
    elif kind == "dynamic":
        feature = "Feature: Example\n  Scenario: Example\n    Given I select widget\n"
        keyword = "I Select ${kind}\n    Log    ${${kind}.nl}\n"
    elif kind in ("collection", "named-key"):
        feature = "Feature: Example\n  Scenario: Example\n    Given I read the value\n"
        key = "nl" if kind == "collection" else "key=nl"
        keyword = f"I Read The Value\n    Get From Dictionary    ${{widget}}    {key}\n"
    (tmp_path / "example.feature").write_text(feature, encoding="utf8")
    (tmp_path / "steps" / "actions.resource").write_text(
        "*** Settings ***\nVariables    ../values.yaml\n*** Keywords ***\n" + keyword,
        encoding="utf8",
    )

    result = CliRunner().invoke(cli, ["variables", str(tmp_path)])

    assert result.exit_code == 1, result.output
    assert "3: ${widget}[en]" in result.output
    assert "${widget}[nl]" not in result.output


def test_entry_uses_remain_scoped_to_their_definition_files(tmp_path: Path) -> None:
    """Using opposite keys in unrelated suites must not mark both definitions of each key used."""
    for folder, key in [("first", "nl"), ("second", "en")]:
        directory = tmp_path / folder
        directory.mkdir()
        (directory / "values.yaml").write_text(
            "widget:\n  nl: first\n  en: second\n",
            encoding="utf8",
        )
        (directory / "suite.robot").write_text(
            "*** Settings ***\nVariables    values.yaml\n"
            f"*** Test Cases ***\nExample\n    Log    ${{widget}}[{key}]\n",
            encoding="utf8",
        )

    result = CliRunner().invoke(cli, ["variables", str(tmp_path)])

    assert result.exit_code == 2, result.output
    assert "./first/values.yaml\n        3: ${widget}[en]" in result.output
    assert "./second/values.yaml\n        2: ${widget}[nl]" in result.output


@pytest.mark.parametrize("conversion", ["", ".lower()", ".upper()", ".casefold()"])
def test_dynamic_dictionary_root_with_runtime_key(tmp_path: Path, conversion: str) -> None:
    """Case conversions on a second selector must not hide a used dictionary root."""
    (tmp_path / "values.yaml").write_text(
        "alpha filter:\n  nl: first\n  be: second\nbeta filter:\n  nl: third\n",
        encoding="utf8",
    )
    (tmp_path / "example.feature").write_text(
        'Feature: Example\n  Scenario: Example\n    Given I select "alpha"\n',
        encoding="utf8",
    )
    (tmp_path / "actions.resource").write_text(
        "*** Settings ***\nVariables    values.yaml\n"
        '*** Keywords ***\nI Select "${kind}"\n'
        f"    Log    ${{${{kind}} filter.${{ENTITY{conversion}}}}}\n",
        encoding="utf8",
    )

    result = CliRunner().invoke(cli, ["variables", str(tmp_path)])

    assert result.exit_code == 1, result.output
    assert "4: &{beta filter}" in result.output
    assert "alpha filter" not in result.output


def test_unused_dictionary_is_reported_once_and_labels_remain_correct(tmp_path: Path) -> None:
    """Do not count unused children as extra top-level definitions for file-level labels."""
    (tmp_path / "values.yaml").write_text("widget:\n  nl: first\n  en: second\n", encoding="utf8")
    (tmp_path / "suite.robot").write_text(
        "*** Test Cases ***\nExample\n    No Operation\n",
        encoding="utf8",
    )

    result = CliRunner().invoke(cli, ["variables", str(tmp_path)])

    assert result.exit_code == 1, result.output
    assert "./values.yaml [orphan-file] [only unused variables]" in result.output
    assert "1: &{widget}" in result.output
    assert "${widget}[" not in result.output


@pytest.mark.parametrize(
    ("options", "expected_exit", "expected"),
    [
        (["--show-count"], 1, "0\t${widget}[en]\t./values.yaml:3"),
        (["--filter", "widget[[]en]"], 1, "3: ${widget}[en]"),
        (["--filter", "widget[[]nl]"], 0, "Found 0 unused variables:"),
    ],
)
def test_entry_filters_and_counts(
    tmp_path: Path,
    options: list[str],
    expected_exit: int,
    expected: str,
) -> None:
    """Entry findings honor existing filters and usage-count output."""
    (tmp_path / "values.yaml").write_text("widget:\n  nl: first\n  en: second\n", encoding="utf8")
    (tmp_path / "suite.robot").write_text(
        "*** Settings ***\nVariables    values.yaml\n"
        "*** Test Cases ***\nExample\n    Log    ${widget.nl}\n",
        encoding="utf8",
    )

    result = CliRunner().invoke(cli, ["variables", str(tmp_path), *options])

    assert result.exit_code == expected_exit, result.output
    assert expected in result.output
    assert "[only unused variables]" not in result.output


@pytest.mark.parametrize(
    "access",
    ["${widget.nl}", "${widget}[nl][${key}]", "${widget.nl.get('label')}"],
)
def test_subtree_consumption_preserves_children(tmp_path: Path, access: str) -> None:
    """Whole or dynamically accessed subtrees protect children without hiding unused siblings."""
    (tmp_path / "values.yaml").write_text(
        "widget:\n  nl:\n    label: first\n    hint: second\n  en:\n    label: third\n",
        encoding="utf8",
    )
    (tmp_path / "suite.robot").write_text(
        "*** Settings ***\nVariables    values.yaml\n"
        f"*** Test Cases ***\nExample\n    Log    {access}\n",
        encoding="utf8",
    )

    result = CliRunner().invoke(cli, ["variables", str(tmp_path)])

    assert result.exit_code == 1, result.output
    assert "5: ${widget}[en]" in result.output
    assert "${widget}[nl]" not in result.output


@pytest.mark.parametrize("other_definition", ["widget: scalar\n", "widget:\n  nl: third\n"])
def test_whole_use_in_an_unrelated_root_does_not_protect_dictionary_entries(
    tmp_path: Path,
    other_definition: str,
) -> None:
    """Whole uses of another same-named variable must not keep an unrelated dictionary's key."""
    for folder, contents, access in [
        ("first", "widget:\n  nl: first\n  en: second\n", "${widget.nl}"),
        ("second", other_definition, "${widget}"),
    ]:
        directory = tmp_path / folder
        directory.mkdir()
        (directory / "values.yaml").write_text(contents, encoding="utf8")
        (directory / "suite.robot").write_text(
            "*** Settings ***\nVariables    values.yaml\n"
            f"*** Test Cases ***\nExample\n    Log    {access}\n",
            encoding="utf8",
        )

    result = CliRunner().invoke(cli, ["variables", str(tmp_path)])

    assert result.exit_code == 1, result.output
    assert "./first/values.yaml\n        3: ${widget}[en]" in result.output


@pytest.mark.parametrize("keyword", ["Get Variable Value", "BuiltIn.Get Variable Value"])
@pytest.mark.parametrize("name", [r"\${SHARED_PATH}", "$SHARED_PATH", "${SHARED_PATH}"])
def test_variable_value_lookup_counts_named_reads(
    tmp_path: Path,
    keyword: str,
    name: str,
) -> None:
    """Name-based reads retain cross-resource variables and still count fallback references."""
    (tmp_path / "actions.resource").write_text(
        "*** Keywords ***\nSave Value\n    VAR    ${SHARED_PATH}    example.txt    scope=TEST\n",
        encoding="utf8",
    )
    (tmp_path / "assertions.resource").write_text(
        "*** Variables ***\n${FALLBACK}    default.txt\n"
        "*** Keywords ***\nCheck Value\n"
        f"    ${{value}} =    {keyword}    {name}    ${{FALLBACK}}\n"
        "    Log    ${value}\n",
        encoding="utf8",
    )
    (tmp_path / "suite.robot").write_text(
        "*** Settings ***\nResource    actions.resource\nResource    assertions.resource\n"
        "*** Test Cases ***\nExample\n    Save Value\n    Check Value\n",
        encoding="utf8",
    )

    result = CliRunner().invoke(cli, ["variables", str(tmp_path)])

    assert result.exit_code == 0, result.output
    assert "Found 0 unused variables:" in result.output


def test_escaped_text_and_lookup_defaults_are_not_named_reads(tmp_path: Path) -> None:
    """Only the lookup's name argument gets special handling, not arbitrary escaped text."""
    (tmp_path / "suite.robot").write_text(
        "*** Variables ***\n${LITERAL}    first\n${DEFAULT_TEXT}    second\n"
        "*** Test Cases ***\nExample\n"
        "    Log    \\${LITERAL}\n"
        "    Get Variable Value    $MISSING    \\${DEFAULT_TEXT}\n",
        encoding="utf8",
    )

    result = CliRunner().invoke(cli, ["variables", str(tmp_path)])

    assert result.exit_code == 2, result.output
    assert "${LITERAL}" in result.output
    assert "${DEFAULT_TEXT}" in result.output


@pytest.mark.parametrize("name", [r"\&{widget}", "&widget"])
def test_dictionary_lookup_by_name_preserves_entries(tmp_path: Path, name: str) -> None:
    """Reading a whole dictionary by name must keep its entries conservatively."""
    (tmp_path / "values.yaml").write_text(
        "widget:\n  first: alpha\n  second: beta\n",
        encoding="utf8",
    )
    (tmp_path / "suite.robot").write_text(
        "*** Settings ***\nVariables    values.yaml\n"
        f"*** Test Cases ***\nExample\n    Get Variable Value    {name}\n",
        encoding="utf8",
    )

    result = CliRunner().invoke(cli, ["variables", str(tmp_path)])

    assert result.exit_code == 0, result.output
    assert "Found 0 unused variables:" in result.output
