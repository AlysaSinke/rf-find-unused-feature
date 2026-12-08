from pathlib import Path

from robotframework_find_unused.common.const import UNKNOWN_USE_FILE_ID, FileUseData, VariableData
from robotframework_find_unused.common.normalize import normalize_file_path
from robotframework_find_unused.resolve.resolve_file_reachability import (
    build_execution_contexts,
    build_file_import_graph,
    build_reachable_importers,
)


def step_narrow_duplicate_variable_uses(
    file_paths: list[Path],
    source_path: Path,
    variables: list[VariableData],
    *,
    file_import_graph: dict[str, FileUseData] | None = None,
) -> list[VariableData]:
    """
    Split "used" duplicate-named variable definitions from unused ones.

    The use-counting step merges all definitions that share a normalized variable name,
    even when they live in unrelated files (e.g. the same locator name redefined per page).
    That merge means a single real use anywhere in the project marks every same-named
    definition as used. This step uses the Resource/Variables import graph to check, for
    each duplicate definition, whether any recorded use can reach it directly or share its
    suite's variable context. This includes values passed between separately imported
    resources. Definitions outside those contexts are split off into an unused entry.
    """
    duplicate_roots = {
        var.normalized_name: {var.defined_in, *(location[0] for location in var.extra_definitions)}
        for var in variables
        if var.dictionary_root is None and var.extra_definitions
    }
    duplicate_variables = [
        var for var in variables if var.extra_definitions or var.dictionary_root in duplicate_roots
    ]
    if len(duplicate_variables) == 0:
        return variables

    files = (
        file_import_graph
        if file_import_graph is not None
        else build_file_import_graph(file_paths, source_path)
    )
    reachable_importers = build_reachable_importers(files)
    execution_contexts = build_execution_contexts(files, reachable_importers)

    additional_variables: list[VariableData] = []
    for var in duplicate_variables:
        additional_variables.extend(
            _narrow_variable(
                var,
                reachable_importers,
                execution_contexts,
                alternate_definitions=duplicate_roots.get(var.dictionary_root or ""),
            ),
        )

    return variables + additional_variables


def _narrow_variable(
    var: VariableData,
    reachable_importers: dict[str, set[str]],
    execution_contexts: dict[str, set[str]],
    *,
    alternate_definitions: set[str] | None = None,
) -> list[VariableData]:
    if var.use_count == 0 or UNKNOWN_USE_FILE_ID in var.used_in_files:
        # Nothing to narrow, or a use could not be attributed to a specific file.
        return []

    locations = [(var.defined_in, var.defined_at_line, var.defined_in_type), *var.extra_definitions]
    reachable_locations = []
    unreachable_locations = []
    for location in locations:
        defined_in_file_id = normalize_file_path(Path(location[0]))
        reachable = reachable_importers.get(defined_in_file_id, {defined_in_file_id})
        reachable = reachable | execution_contexts.get(defined_in_file_id, set())
        if reachable & var.used_in_files:
            reachable_locations.append(location)
        else:
            unreachable_locations.append(location)

    # A same-named root in another scope may not define this dictionary key.
    if (
        not reachable_locations
        and alternate_definitions
        and any(
            (reachable_importers.get(file_id, {file_id}) | execution_contexts.get(file_id, set()))
            & var.used_in_files
            for file_id in (normalize_file_path(path) for path in alternate_definitions)
        )
    ):
        var.use_count = 0
        var.used_in_files.clear()
        return []

    if len(reachable_locations) == 0 or len(unreachable_locations) == 0:
        # Either all definitions are reachable from a use, or none are. Leave the
        # existing conservative merge as-is to avoid introducing false positives.
        return []

    (var.defined_in, var.defined_at_line, var.defined_in_type) = reachable_locations[0]
    var.extra_definitions = reachable_locations[1:]

    unreachable_primary = unreachable_locations[0]
    unreachable_var = VariableData(
        name=var.name,
        type=var.type,
        normalized_name=var.normalized_name,
        resolved_name=var.resolved_name,
        use_count=0,
        defined_in_type=unreachable_primary[2],
        defined_in=unreachable_primary[0],
        defined_at_line=unreachable_primary[1],
        value=var.value,
        extra_definitions=unreachable_locations[1:],
        dictionary_entries=var.dictionary_entries,
        dictionary_root=var.dictionary_root,
        dictionary_path=var.dictionary_path,
    )
    return [unreachable_var]
