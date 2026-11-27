import contextlib
from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING

from robot.api.parsing import (
    ModelVisitor,
    Variable,
)

from robotframework_find_unused.common.const import VariableData, VariableDefinedInType
from robotframework_find_unused.common.impossible_state_error import ImpossibleStateError
from robotframework_find_unused.common.normalize import (
    normalize_file_path,
    normalize_keyword_name,
    normalize_variable_name,
)
from robotframework_find_unused.convert.convert_path import to_relative_path
from robotframework_find_unused.parse.parse_variable_file_lines import find_variable_line_numbers
from robotframework_find_unused.resolve.resolve_import_string import resolve_import_string

if TYPE_CHECKING:
    from robot.api.parsing import (
        File,
        KeywordCall,
        Var,
        VariableSection,
        VariablesImport,
    )

    from robotframework_find_unused.reporter.base.variable_reporter import VariableReporter


class RobotVisitorVariableDefinitions(ModelVisitor):
    """
    Visit file and discover variable definitions.
    """

    root_directory: Path
    discovered_files: set[Path]
    variables: dict[str, VariableData]
    current_working_file: Path | None = None
    current_working_directory: Path | None = None

    def __init__(
        self,
        root_directory: Path,
        discovered_files: set[Path] | None,
        reporter: "VariableReporter",
    ) -> None:
        self.root_directory = root_directory.absolute()
        self.discovered_files = discovered_files or set()
        self.reporter = reporter
        self.variables = {}
        self.imported_variable_file_ids: set[str] = set()
        super().__init__()

    def visit_File(self, node: "File"):  # noqa: N802
        """Keep track of the current working file"""
        if node.source is not None:
            self.current_working_file = node.source
            self.current_working_directory = self.current_working_file.parent

        return self.generic_visit(node)

    def visit_VariableSection(self, node: "VariableSection"):  # noqa: N802
        """
        Look for variable declarations in the variables section.
        """
        if self.current_working_file is None:
            msg = "Found variables section outside a supported suite/resource file"
            raise ImpossibleStateError(msg)

        for var_node in node.body:
            if not isinstance(var_node, Variable):
                continue

            self._register_variable(
                var_node.name,
                "variables_section",
                self.current_working_file,
                var_node.value,
                var_node.lineno,
            )

        return self.generic_visit(node)

    def visit_VariablesImport(self, node: "VariablesImport"):  # noqa: N802
        """
        Look for variable declarations in variable files.
        """
        if self.current_working_directory is None or self.current_working_file is None:
            msg = "Found variables file import outside a supported suite/resource file"
            raise ImpossibleStateError(msg)

        try:
            import_path = resolve_import_string(
                node.name,
                self.current_working_directory,
                self.root_directory,
                self.discovered_files,
            )
            if import_path:
                variable_file_path = Path(import_path.path)
                self.imported_variable_file_ids.add(normalize_file_path(variable_file_path))
                self._import_variable_file(variable_file_path, node.args)
        except Exception as e:  # noqa: BLE001
            from_path = to_relative_path(self.root_directory, self.current_working_file)
            self.reporter.on_file_import_error(e, node.name, from_path)

        return self.generic_visit(node)

    def visit_KeywordCall(self, node: "KeywordCall"):  # noqa: N802
        """
        Look for variables set through specific builtin keywords.
        """
        kw_name = normalize_keyword_name(node.keyword)
        if kw_name not in ("settestvariable", "setsuitevariable", "setglobalvariable"):
            return

        if self.current_working_file is None:
            msg = "Found keyword call outside a supported suite/resource file"
            raise ImpossibleStateError(msg)

        (var_name, *var_value) = node.args
        self._register_variable(
            var_name,
            "runtime",
            self.current_working_file,
            var_value,
            node.lineno,
        )

    def visit_Var(self, node: "Var"):  # noqa: N802
        """
        Look for variables set through VAR syntax.
        """
        if not node.scope or node.scope.upper() == "LOCAL":
            return

        if self.current_working_file is None:
            msg = "Found VAR syntax outside a supported suite/resource file"
            raise ImpossibleStateError(msg)

        self._register_variable(
            node.name,
            "runtime",
            self.current_working_file,
            node.value,
            node.lineno,
        )

    # def register_orphaned_variable_file(self, path: Path) -> None:
    #     """
    #     Register variables from a data file that is never imported by any `Variables` setting.

    #     Such a file's variables can never be used, so they must still be reported instead of
    #     being silently skipped because no import statement discovered them.
    #     """
    #     if normalize_file_path(path) in self.imported_variable_file_ids:
    #         return

    #     # Unlike a real `Variables` import, nothing in the project actually declared intent to
    #     # use this file as a variable file (e.g. it could be an unrelated YAML/JSON config
    #     # file such as an Ansible playbook). Skip it silently instead of surfacing a
    #     # misleading import error to the user.
    #     with contextlib.suppress(Exception):
    #         self._import_variable_file(path, ())

    def _import_variable_file(self, import_path: Path, import_args: tuple[str, ...]) -> None:
        """
        Import a file as a variable file.

        WARNING: This function uses code that is NOT in the public Robot API.
        Always wrap this function in a try-except to reduce the impact of internal Robot code
        changing.
        """
        from robot.variables.filesetter import VariableFileSetter
        from robot.variables.store import VariableStore

        var_store = VariableStore(None)
        file_setter = VariableFileSetter(var_store)

        file_setter.set(
            str(import_path),
            args=import_args,
        )

        line_numbers = find_variable_line_numbers(import_path)

        for var_name in var_store.as_dict(decoration=True):
            self._register_variable(
                var_name,
                "variable_file",
                import_path,
                [],
                line_numbers.get(normalize_variable_name(var_name)),
            )

    def _register_variable(
        self,
        name: str,
        defined_in_type: VariableDefinedInType,
        defined_in: Path,
        value: Iterable[str],
        defined_at_line: int | None = None,
    ) -> None:
        (var_name, var_type) = self._parse_var_name(name)

        name_normalized = normalize_variable_name(var_name)
        new_location = (defined_in.as_posix(), defined_at_line, defined_in_type)

        extra_definitions: list[tuple[str, int | None, VariableDefinedInType]] = []
        if name_normalized in self.variables:
            var_def = self.variables[name_normalized]
            existing_location = (
                var_def.defined_in,
                var_def.defined_at_line,
                var_def.defined_in_type,
            )

            keep_existing = var_def.defined_in_type in (
                "variables_section",
                "variable_file",
            ) or var_def.defined_in_type == defined_in_type

            if keep_existing:
                # Existing def wins as primary. Still record the new location so it is not
                # silently dropped: the same variable name may be (re)defined in multiple
                # files and each of those definitions can independently be unused.
                is_new_location = new_location != existing_location
                if is_new_location and new_location not in var_def.extra_definitions:
                    var_def.extra_definitions.append(new_location)
                return

            # New definition takes over as primary. Keep the previous primary location so it
            # is still reported instead of being discarded.
            extra_definitions = [*var_def.extra_definitions]
            if existing_location not in extra_definitions:
                extra_definitions.append(existing_location)

        self.variables[name_normalized] = VariableData(
            name=var_name,
            type=var_type,
            normalized_name=name_normalized,
            resolved_name=var_name,
            use_count=0,
            defined_in_type=defined_in_type,
            defined_in=defined_in.as_posix(),
            defined_at_line=defined_at_line,
            value=value,
            extra_definitions=extra_definitions,
        )

    def _parse_var_name(self, name: str) -> tuple[str, str | None]:
        if ": " not in name:
            return (name, None)

        (var_name, var_type) = name.split(": ")
        var_name = var_name + "}"
        var_type = var_type.removesuffix("}")
        return (var_name, var_type)
