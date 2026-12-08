import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, TypeAlias

import robot.errors
from robot.libdocpkg.model import ArgumentSpec

VERBOSE_NO = 0
VERBOSE_SINGLE = 1
VERBOSE_DOUBLE = 2

UNKNOWN_USE_FILE_ID = "*"
"""Sentinel file id for a variable use that cannot be attributed to a specific file."""

FilterOption: TypeAlias = Literal["include", "exclude", "only"]


@dataclass
class KeywordData:
    """Data structure for Keywords"""

    name: str
    normalized_name: str
    name_parts: list[str]
    name_match_pattern: re.Pattern | None
    type: Literal[
        "CUSTOM_SUITE",
        "CUSTOM_LIBRARY",
        "CUSTOM_RESOURCE",
        "LIBRARY",
        "UNKNOWN",
    ]
    argument_use_count: None | dict[str, int]
    deprecated: None | bool
    private: bool
    use_count: int
    returns: None | bool
    """If True: Returns something. If False: Does not return anything. If None: Unknown"""

    return_use_count: int
    """If the keyword returns, how often is the return used during keyword call?"""

    arguments: ArgumentSpec | None
    library: str
    python_call_targets_normalized: set[str] | None = None


VariableDefinedInType: TypeAlias = Literal["variables_section", "variable_file", "runtime"]


@dataclass
class VariableValue:
    """Data structure for Variable resolution"""

    normalized_name: str
    value: Iterable[str]


@dataclass
class VariableData(VariableValue):
    """Data structure for Variables"""

    name: str
    type: str | None
    resolved_name: str
    use_count: int
    defined_in_type: VariableDefinedInType
    defined_in: str
    defined_at_line: int | None = None
    extra_definitions: list[tuple[str, int | None, VariableDefinedInType]] = field(
        default_factory=list,
    )
    """Additional definition sites sharing this variable's normalized name (e.g. the same
    locator name redefined in another variable file). These are never deduplicated away so
    every unused definition can still be reported, even when multiple files define the same
    variable name."""
    used_in_files: set[str] = field(default_factory=set)
    """Normalized ids of files where a use of this variable name was found. Used to narrow
    down which of several same-named definitions (see `extra_definitions`) are actually
    reachable from where the variable is used, via the project's Resource/Variables import
    graph. Contains the sentinel `UNKNOWN_USE_FILE_ID` when a use could not be attributed to
    a specific file."""
    dictionary_entries: list["VariableData"] = field(default_factory=list)
    dictionary_root: str | None = None
    dictionary_path: tuple[str, ...] = ()


@dataclass
class LibraryData:
    """Data structure for Library keywords"""

    name: str
    name_normalized: str
    keywords: list[KeywordData]
    keyword_names_normalized: set[str]
    import_error: Literal[False] | robot.errors.DataError


@dataclass
class ResolvedFileImport:
    """Data structure for resolved file imports"""

    type: Literal[
        "BUILTIN",
        "DOWNLOADED_LIBRARY",
        "FILE_PATH",
        "MODULE",
    ]
    import_string: str
    path: Path


@dataclass
class FileUseData:
    """Data structure for file imports"""

    id: str
    resolved_to: ResolvedFileImport
    type: set["FileUseType"]
    used_by: list["FileUsedByData"]

    def __hash__(self) -> int:
        """Hash by id"""
        return hash(self.id)


FileUseType: TypeAlias = Literal[
    "SUITE",
    "SUITE_INIT",
    "RESOURCE",
    "LIBRARY",
    "VARIABLE",
]


@dataclass
class FileUsedByData:
    """Data structure for which file is using a file."""

    file: FileUseData
    as_alias: str | None
    normalized_as_alias: str | None
    args: tuple[str, ...]
