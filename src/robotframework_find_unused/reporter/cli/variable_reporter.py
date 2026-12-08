import fnmatch
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import click
import robot.errors

from robotframework_find_unused.common.const import (
    VERBOSE_NO,
    VERBOSE_SINGLE,
    FileUseData,
    VariableData,
)
from robotframework_find_unused.common.normalize import normalize_file_path
from robotframework_find_unused.convert.convert_path import to_relative_path
from robotframework_find_unused.reporter.base.variable_reporter import VariableReporter

from .common import (
    DONE,
    ERROR,
    INDENT,
    NOTE,
    pretty_variable,
    pretty_variable_location,
)
from .partial.discover_files import PartialCliReporterDiscoverFiles

if TYPE_CHECKING:
    from robotframework_find_unused.commands.variables.options import VariableOptions


class VariableCliReporter(VariableReporter, PartialCliReporterDiscoverFiles):
    """
    CLI reporter for variable command.
    """

    def __init__(self, options: "VariableOptions") -> None:
        super().__init__(options)
        self.definition_counts: dict[str, int] = {}
        self.orphaned_file_ids: set[str] = set()
        self.only_unused_file_ids: set[str] = set()

    def on_get_variable_definitions_start(
        self,
        file_paths: list[Path],
        source_path: Path,
    ):
        click.echo("Gathering variables definitions...")

    def on_get_variable_definitions_end(
        self,
        file_paths: list[Path],
        source_path: Path,
        variables: dict[str, VariableData],
    ):
        self.definition_counts = _count_definitions_by_file(list(variables.values()))
        if len(variables) == 0:
            click.echo(
                f"{ERROR} Found {len(variables)} unique non-local variables definitions",
            )
            if self.options.verbose == VERBOSE_NO:
                click.echo(
                    f"{NOTE} Run with `--verbose --verbose` or `-vv` for more details",
                )
            sys.exit(255)
            return

        click.echo(f"{DONE} Found {len(variables)} unique non-local variables definitions")

        if self.options.verbose == VERBOSE_NO:
            return

        var_types: dict[str, list[str]] = {}
        for var in variables.values():
            if var.defined_in_type not in var_types:
                var_types[var.defined_in_type] = []
            var_types[var.defined_in_type].append(var.name)

        for defined_in_type, var_names in sorted(
            var_types.items(),
            key=lambda items: len(items[1]),
            reverse=True,
        ):
            click.echo(
                f"{INDENT}{len(var_names)} variables definitions of type '{defined_in_type}'",
            )

            if self.options.verbose == VERBOSE_SINGLE:
                continue
            for name in var_names:
                click.echo(f"{INDENT}{INDENT}{click.style(name, fg='bright_black')}")

    def on_count_variable_uses_start(
        self,
        file_paths: list[Path],
        variables: dict[str, VariableData],
    ):
        click.echo("Counting variable usage...")

    def on_count_variable_uses_end(
        self,
        file_paths: list[Path],
        variables: dict[str, VariableData],
        counted_variables: list[VariableData],
    ):
        total_uses = 0
        for var in counted_variables:
            total_uses += var.use_count

        click.echo(f"{DONE} Found {total_uses} variable uses of gathered variables")

        if self.options.verbose == VERBOSE_NO:
            return

        click.echo(f"{INDENT}Variable definitions")
        click.echo(f"{INDENT}{INDENT}Total\t{len(counted_variables)}")

        unused_variables = [var.name for var in counted_variables if var.use_count == 0]
        try:
            percentage_unused = round(len(unused_variables) / len(counted_variables) * 100, 1)
        except ZeroDivisionError:
            percentage_unused = 0

        percentage_used = round((100 - percentage_unused), 1)
        click.echo(
            f"{INDENT}{INDENT}Used\t{len(counted_variables) - len(unused_variables)}\t"
            + click.style(f"({percentage_used}%)", fg="bright_black"),
        )
        click.echo(
            f"{INDENT}{INDENT}Unused\t{len(unused_variables)}\t"
            + click.style(f"({percentage_unused}%)", fg="bright_black"),
        )

        click.echo(f"{INDENT}Variable usage")

        total_uses = 0
        for var in counted_variables:
            total_uses += var.use_count
        click.echo(f"{INDENT}{INDENT}Total\t{total_uses} " + click.style("uses", fg="bright_black"))

        try:
            average = round(total_uses / len(counted_variables), 1)
        except ZeroDivisionError:
            average = 0
        click.echo(
            f"{INDENT}{INDENT}Average\t{average} "
            + click.style("uses per gathered variable", fg="bright_black"),
        )

    def on_file_import_graph(self, files: dict[str, FileUseData]) -> None:
        self.orphaned_file_ids = self.definition_counts.keys() - {
            file_id
            for file_id, file in files.items()
            if file.used_by or file.type & {"SUITE", "SUITE_INIT"}
        }

    def on_command_end(self, counted_variables: list[VariableData]):
        unused_counts = _count_definitions_by_file(
            [var for var in counted_variables if var.use_count == 0],
        )
        self.only_unused_file_ids = {
            file_id
            for file_id, count in self.definition_counts.items()
            if unused_counts.get(file_id, 0) == count
        }
        click.echo()

        if self.options.filter_glob:
            click.echo(f"Only showing variables matching pattern '{self.options.filter_glob}'")

            pattern = self.options.filter_glob.lower()
            filtered_variables = []
            for var in counted_variables:
                if fnmatch.fnmatchcase(var.normalized_name, pattern):
                    filtered_variables.append(var)

            counted_variables = filtered_variables

        if self.options.show_all_count:
            sorted_variables = sorted(counted_variables, key=lambda var: var.normalized_name)
            sorted_variables = sorted(sorted_variables, key=lambda var: var.use_count)

            click.echo("use_count\tvariable\tdefined_in")
            for var in sorted_variables:
                click.echo(
                    "\t".join(
                        [
                            str(var.use_count),
                            pretty_variable(var),
                            click.style(self._variable_location(var), fg="bright_black"),
                        ],
                    ),
                )
        else:
            unused_variables = [var for var in counted_variables if var.use_count == 0]

            click.echo(f"Found {_count_definition_locations(unused_variables)} unused variables:")
            self._echo_variables_by_file(unused_variables)

        unused_variables = [var for var in counted_variables if var.use_count == 0]
        exit_code = _count_definition_locations(unused_variables)
        sys.exit(255 if self.had_file_import_error else min(exit_code, 200))

    def _echo_variables_by_file(self, variables: list[VariableData]) -> None:
        """
        Print variables grouped by the file they are defined in.

        A variable name can be (re)defined in multiple files (e.g. the same locator name
        in several variable files). Every definition site is printed, not just the first one
        encountered, so duplicate-but-unused definitions are not silently hidden.
        """
        by_file: dict[str, list[tuple[VariableData, int | None]]] = {}
        for var in variables:
            for defined_in, defined_at_line, _defined_in_type in _all_definition_locations(var):
                file_path = to_relative_path(self._source_path(), Path(defined_in))
                by_file.setdefault(file_path, []).append((var, defined_at_line))

        for file_path, file_entries in sorted(by_file.items()):
            flags = self._file_flags(self._source_path() / file_path)
            click.echo(INDENT + click.style(file_path, fg="bright_cyan") + flags)

            for var, defined_at_line in sorted(
                file_entries,
                key=lambda entry: _sort_by_line_then_name(entry[1], entry[0].normalized_name),
            ):
                line = ""
                if defined_at_line is not None:
                    line = click.style(f"{defined_at_line}: ", fg="bright_black")

                click.echo(INDENT + INDENT + line + pretty_variable(var))

    def _variable_location(self, var: VariableData) -> str:
        return pretty_variable_location(var, self._source_path()) + self._file_flags(
            Path(var.defined_in),
        )

    def _file_flags(self, path: Path) -> str:
        file_id = normalize_file_path(path)
        flags: list[str] = []
        if file_id in self.orphaned_file_ids:
            flags.append("[orphan-file]")
        if file_id in self.only_unused_file_ids:
            flags.append("[only unused variables]")
        return " " + " ".join(flags) if flags else ""

    def _source_path(self) -> Path:
        return Path(self.options.source_path)

    def on_file_import_error(self, error: Exception, import_str: str, import_from_path: str):
        self.had_file_import_error = True
        if isinstance(error, ImportError):
            click.echo(
                f"{ERROR} `Variables  {import_str}` <- could not find. From {import_from_path}",
            )

        if isinstance(error, robot.errors.DataError):
            click.echo(f"{ERROR} {error.message.splitlines()[0]}")
            return

        click.echo(f"{ERROR} Failed to import variables from variables file: {import_str}")
        click.echo(f"{ERROR} Something went very wrong. Details below:")
        click.echo(f"{ERROR} {error}")
        click.echo()

    def on_skipped_variable_data_file(self, path: Path):
        relative_path = to_relative_path(self._source_path(), path)
        click.echo(f"{NOTE} Skipping non-mapping data file: {relative_path}")


def _all_definition_locations(
    var: VariableData,
) -> list[tuple[str, int | None, str]]:
    """All definition sites for a variable: its primary location plus any duplicates."""
    primary = (var.defined_in, var.defined_at_line, var.defined_in_type)
    return [primary, *var.extra_definitions]


def _count_definition_locations(variables: list[VariableData]) -> int:
    return sum(len(_all_definition_locations(var)) for var in variables)


def _count_definitions_by_file(variables: list[VariableData]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for var in variables:
        if var.dictionary_root is not None:
            continue
        for defined_in, _line, _type in _all_definition_locations(var):
            file_id = normalize_file_path(Path(defined_in))
            counts[file_id] = counts.get(file_id, 0) + 1
    return counts


def _sort_by_line_then_name(line: int | None, name: str) -> tuple[int, str]:
    """Sort by definition line. Variables without a known line go last."""
    sort_line = line if line is not None else sys.maxsize
    return (sort_line, name)
