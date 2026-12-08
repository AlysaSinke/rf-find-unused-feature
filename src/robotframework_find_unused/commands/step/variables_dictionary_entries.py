from dataclasses import replace

from robotframework_find_unused.common.const import VariableData, VariableDefinedInType
from robotframework_find_unused.common.normalize import normalize_file_path


def expand_dictionary_entries(variables: list[VariableData]) -> list[VariableData]:
    """Merge matching dictionary paths without merging case-sensitive dictionary keys."""
    entries: dict[tuple[str, tuple[str, ...]], VariableData] = {}
    for variable in variables:
        for entry in variable.dictionary_entries:
            identity = (variable.normalized_name, entry.dictionary_path)
            if identity not in entries:
                entries[identity] = replace(
                    entry,
                    dictionary_root=variable.normalized_name,
                    extra_definitions=[],
                    used_in_files=set(entry.used_in_files),
                )
                continue
            merged = entries[identity]
            location = (entry.defined_in, entry.defined_at_line, entry.defined_in_type)
            primary = (merged.defined_in, merged.defined_at_line, merged.defined_in_type)
            if location != primary and location not in merged.extra_definitions:
                merged.extra_definitions.append(location)
            merged.use_count = max(merged.use_count, entry.use_count)
            merged.used_in_files.update(entry.used_in_files)
    return [*variables, *entries.values()]


def suppress_unused_dictionary_descendants(variables: list[VariableData]) -> list[VariableData]:
    """Report an unused dictionary or subtree once, rather than repeating every child."""
    unused: dict[tuple[str, str], set[tuple[str, ...]]] = {}
    for variable in variables:
        if variable.use_count:
            continue
        root = variable.dictionary_root or variable.normalized_name
        for filename, _line, _kind in _locations(variable):
            unused.setdefault((normalize_file_path(filename), root), set()).add(
                variable.dictionary_path,
            )

    results: list[VariableData] = []
    for variable in variables:
        if variable.dictionary_root is None:
            results.append(variable)
            continue
        locations = [
            location
            for location in _locations(variable)
            if not any(
                ancestor
                in unused.get(
                    (normalize_file_path(location[0]), variable.dictionary_root),
                    set(),
                )
                for ancestor in (
                    variable.dictionary_path[:length]
                    for length in range(len(variable.dictionary_path))
                )
            )
        ]
        if locations:
            filename, line, kind = locations[0]
            results.append(
                replace(
                    variable,
                    defined_in=filename,
                    defined_at_line=line,
                    defined_in_type=kind,
                    extra_definitions=locations[1:],
                ),
            )
    return results


def _locations(variable: VariableData) -> list[tuple[str, int | None, VariableDefinedInType]]:
    return [
        (variable.defined_in, variable.defined_at_line, variable.defined_in_type),
        *variable.extra_definitions,
    ]
