from pathlib import Path

from robotframework_find_unused.commands.step.file_types import filter_robot_like_files
from robotframework_find_unused.common.const import VariableData
from robotframework_find_unused.common.normalize import normalize_file_path
from robotframework_find_unused.parse.parse_feature_table import (
    get_feature_table_cells,
    get_feature_table_selector_value_map,
)
from robotframework_find_unused.reporter.base.variable_reporter import VariableReporter
from robotframework_find_unused.visitors.robot import visit_robot_files
from robotframework_find_unused.visitors.robot.variable_count import (
    RobotVisitorContextLiterals,
    RobotVisitorVariableUses,
)


def step_count_variable_uses(
    file_paths: list[Path],
    variable_defs: dict[str, VariableData],
    *,
    reporter: VariableReporter,
) -> list[VariableData]:
    """
    Walk through all Robot-like files to count variable uses and show progress
    """
    reporter.on_count_variable_uses_start(file_paths, variable_defs)

    robot_like_file_paths = filter_robot_like_files(file_paths)
    feature_table_cells = _get_feature_table_cells(robot_like_file_paths)
    feature_selector_literals = _get_feature_selector_literals(robot_like_file_paths)
    context_collector = _collect_dynamic_context_literals(robot_like_file_paths)

    visitor = RobotVisitorVariableUses(
        variable_defs,
        selector_context_rows=context_collector.get_selector_context_rows(),
    )
    for selector_name, selector_values in feature_selector_literals.items():
        visitor.register_selector_context_literals(selector_name, selector_values)
    for selector_name, selector_values in (
        context_collector.get_selector_context_literals().items()
    ):
        visitor.register_selector_context_literals(selector_name, selector_values)
    visitor.register_context_literals(context_collector.get_context_literals())
    visit_robot_files(robot_like_file_paths, visitor)
    _count_feature_table_variable_uses(feature_table_cells, visitor)

    variables = list(visitor.variables.values())

    reporter.on_count_variable_uses_end(file_paths, variable_defs, variables)
    return variables


def _count_feature_table_variable_uses(
    table_cells: dict[Path, list[str]],
    visitor: RobotVisitorVariableUses,
) -> None:
    for feature_file, cells in table_cells.items():
        visitor.current_working_file = normalize_file_path(feature_file)
        visitor.count_used_vars_in_strings(cells)


def _get_feature_table_cells(file_paths: list[Path]) -> dict[Path, list[str]]:
    feature_files = [p for p in file_paths if p.suffix.lower() == ".feature"]
    return {feature_file: get_feature_table_cells(feature_file) for feature_file in feature_files}


def _get_feature_selector_literals(file_paths: list[Path]) -> dict[str, list[str]]:
    feature_files = [p for p in file_paths if p.suffix.lower() == ".feature"]
    selector_literals: dict[str, list[str]] = {}

    for feature_file in feature_files:
        selector_map = get_feature_table_selector_value_map(feature_file)
        for selector_name, values in selector_map.items():
            existing_values = selector_literals.setdefault(selector_name, [])
            existing_values.extend(values)

    return selector_literals


def _collect_dynamic_context_literals(
    file_paths: list[Path],
) -> RobotVisitorContextLiterals:
    collector = RobotVisitorContextLiterals()
    visit_robot_files(file_paths, collector)
    return collector
