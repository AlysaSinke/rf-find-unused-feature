import functools
import re
from pathlib import Path

import yaml

from robotframework_find_unused.common.normalize import normalize_variable_name

YAML_SUFFIXES = (".yaml", ".yml")
JSON_SUFFIXES = (".json",)

# Top level YAML key, e.g. `my key:` or `"my key":`
YAML_KEY_PATTERN = re.compile(r"""^(?P<key>'[^']*'|"[^"]*"|[^\s#'"-][^:]*)\s*:(\s|$)""")

# Top level JSON key, e.g. `"my key":`
JSON_KEY_PATTERN = re.compile(r"""^\s{0,4}"(?P<key>[^"]+)"\s*:""")


@functools.cache
def find_variable_line_numbers(path: Path) -> dict[str, int]:
    """
    Find the line number of every variable defined in a variable file.

    Returns a mapping of normalized variable name to 1-based line number.
    Returns an empty mapping for file types without a usable text structure,
    such as Python variable files.
    """
    suffix = path.suffix.casefold()
    if suffix in YAML_SUFFIXES:
        pattern = YAML_KEY_PATTERN
    elif suffix in JSON_SUFFIXES:
        pattern = JSON_KEY_PATTERN
    else:
        return {}

    try:
        content = path.read_text(encoding="utf8")
    except (OSError, UnicodeDecodeError):
        return {}

    line_numbers: dict[str, int] = {}
    for line_number, line in enumerate(content.splitlines(), start=1):
        match = pattern.match(line)
        if not match:
            continue

        key = match.group("key").strip().strip("'\"")
        if not key:
            continue

        normalized_key = normalize_variable_name(key)
        line_numbers.setdefault(normalized_key, line_number)

    return line_numbers


@functools.cache
def find_dictionary_entry_line_numbers(path: Path) -> dict[tuple[str, ...], int]:
    """Locate nested YAML/JSON keys, normalizing only the top-level variable name."""
    if path.suffix.casefold() not in (*YAML_SUFFIXES, *JSON_SUFFIXES):
        return {}
    node = yaml.compose(path.read_text(encoding="utf8"))
    lines: dict[tuple[str, ...], int] = {}
    if isinstance(node, yaml.MappingNode):
        for key, value in node.value:
            if isinstance(key, yaml.ScalarNode):
                root = normalize_variable_name(key.value)
                _collect_dictionary_lines(value, (root,), lines, set())
    return lines


def _collect_dictionary_lines(
    node: yaml.Node,
    prefix: tuple[str, ...],
    lines: dict[tuple[str, ...], int],
    ancestors: set[int],
) -> None:
    if not isinstance(node, yaml.MappingNode) or id(node) in ancestors:
        return
    for key, value in node.value:
        if not isinstance(key, yaml.ScalarNode) or key.tag != "tag:yaml.org,2002:str":
            continue
        path = (*prefix, key.value)
        lines[path] = key.start_mark.line + 1
        _collect_dictionary_lines(value, path, lines, ancestors | {id(node)})
