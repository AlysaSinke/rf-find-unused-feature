from pathlib import Path

from robotframework_find_unused.parse.parse_variable_file_lines import (
    find_dictionary_entry_line_numbers,
    find_variable_line_numbers,
)


def test_find_line_numbers_in_yaml_file(tmp_path: Path):
    variable_file = tmp_path / "values.yaml"
    variable_file.write_text(
        """
# comment
first value: alpha
second_value: beta
nested group:
  inner value: gamma
"third value": delta
""".lstrip(),
        encoding="utf8",
    )

    actual = find_variable_line_numbers(variable_file)

    assert actual == {
        "firstvalue": 2,
        "secondvalue": 3,
        "nestedgroup": 4,
        "thirdvalue": 6,
    }


def test_find_line_numbers_in_json_file(tmp_path: Path):
    variable_file = tmp_path / "values.json"
    variable_file.write_text(
        """
{
    "first value": "alpha",
    "second_value": ["beta"],
    "third value": {
        "inner value": "gamma"
    }
}
""".lstrip(),
        encoding="utf8",
    )

    actual = find_variable_line_numbers(variable_file)

    assert actual["firstvalue"] == 2
    assert actual["secondvalue"] == 3
    assert actual["thirdvalue"] == 4


def test_find_line_numbers_ignores_unsupported_file_type(tmp_path: Path):
    variable_file = tmp_path / "values.py"
    variable_file.write_text("FIRST_VALUE = 'alpha'\n", encoding="utf8")

    assert find_variable_line_numbers(variable_file) == {}


def test_find_line_numbers_of_missing_file(tmp_path: Path):
    assert find_variable_line_numbers(tmp_path / "missing.yaml") == {}


def test_dictionary_key_lines_preserve_nested_keys(tmp_path: Path) -> None:
    """Normalize variable roots but keep case, spaces and underscores in dictionary keys."""
    variable_file = tmp_path / "values.yaml"
    variable_file.write_text(
        "Widget Root:\n  Key_Name:\n    child key: first\n  keyname: second\n",
        encoding="utf8",
    )

    actual = find_dictionary_entry_line_numbers(variable_file)
    expected = {
        ("widgetroot", "Key_Name"): 2,
        ("widgetroot", "Key_Name", "child key"): 3,
        ("widgetroot", "keyname"): 4,
    }
    assert actual == expected


def test_dictionary_key_lines_do_not_recurse_into_yaml_cycles(tmp_path: Path) -> None:
    """Recursive YAML aliases must not make source-location discovery recurse forever."""
    variable_file = tmp_path / "values.yaml"
    variable_file.write_text("widget: &root\n  recursive: *root\n", encoding="utf8")

    actual = find_dictionary_entry_line_numbers(variable_file)
    assert actual == {("widget", "recursive"): 2}
