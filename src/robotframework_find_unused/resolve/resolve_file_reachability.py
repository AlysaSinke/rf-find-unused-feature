from pathlib import Path

from robotframework_find_unused.commands.step.file_types import filter_robot_like_files
from robotframework_find_unused.common.const import FileUseData, FileUsedByData
from robotframework_find_unused.common.normalize import normalize_file_path
from robotframework_find_unused.visitors.robot import visit_robot_files
from robotframework_find_unused.visitors.robot.file_import import RobotVisitorFileImports


class _SilentFileImportReporter:
    """Import errors here are already surfaced by the main definition/keyword steps."""

    def on_file_import_error(
        self,
        error: Exception,
        import_type: str,
        import_str: str,
        import_from_path: str,
    ) -> None:
        pass


def build_file_import_graph(
    file_paths: list[Path],
    source_path: Path,
) -> dict[str, FileUseData]:
    """Build the project's file import graph (ids -> FileUseData with reverse `used_by` edges)."""
    visitor = RobotVisitorFileImports(
        source_path,
        set(file_paths),
        _SilentFileImportReporter(),
    )
    visit_robot_files(
        filter_robot_like_files(file_paths),
        visitor,
        parse_sections=("settings", "keywords", "test cases", "tasks"),
    )
    _register_feature_resources(file_paths, visitor.files)
    return visitor.files


def _register_feature_resources(file_paths: list[Path], files: dict[str, FileUseData]) -> None:
    """Include GherkinParser's implicit recursive resource imports."""
    resources: list[Path] = [
        path.resolve()
        for path in file_paths
        if path.suffix.lower() == ".resource" and not path.stem.startswith(("_", "."))
    ]
    for path in file_paths:
        if path.suffix.lower() != ".feature":
            continue
        feature: FileUseData = files[normalize_file_path(path)]
        for resource in resources:
            if resource.is_relative_to(path.resolve().parent):
                files[normalize_file_path(resource)].used_by.append(
                    FileUsedByData(
                        file=feature,
                        as_alias=None,
                        normalized_as_alias=None,
                        args=(),
                    ),
                )


def build_reachable_importers(
    files: dict[str, FileUseData],
) -> dict[str, set[str]]:
    """For each file id, find file ids that can transitively import it (includes itself)."""
    return {file_id: _bfs_reachable(file) for file_id, file in files.items()}


def build_execution_contexts(
    files: dict[str, FileUseData],
    reachable_importers: dict[str, set[str]],
) -> dict[str, set[str]]:
    """Find files whose non-local variables may be read in the same suite."""
    suite_members: dict[str, set[str]] = {}
    for file_id, importers in reachable_importers.items():
        for importer_id in importers:
            if "SUITE" in files[importer_id].type:
                suite_members.setdefault(importer_id, set()).add(file_id)

    contexts: dict[str, set[str]] = {}
    for members in suite_members.values():
        for member in members:
            contexts.setdefault(member, set()).update(members)
    return contexts


def _bfs_reachable(start_file: FileUseData) -> set[str]:
    seen = {start_file.id}
    queue = [start_file]
    while len(queue) > 0:
        current = queue.pop()
        for used_by in current.used_by:
            importer_id = used_by.file.id
            if importer_id in seen:
                continue
            seen.add(importer_id)
            queue.append(used_by.file)
    return seen
