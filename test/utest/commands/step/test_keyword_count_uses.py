# ruff: noqa: S101

from pathlib import Path

from robotframework_find_unused.commands.step.keyword_count_uses import (
    _count_python_imported_keyword_uses,
    _count_python_internal_keyword_uses,
)
from robotframework_find_unused.common.const import KeywordData
from robotframework_find_unused.common.normalize import normalize_keyword_name


def _make_python_keyword(name: str, library: str) -> KeywordData:
    return KeywordData(
        name=name,
        normalized_name=normalize_keyword_name(name),
        name_parts=[normalize_keyword_name(name)],
        name_match_pattern=None,
        type="CUSTOM_LIBRARY",
        argument_use_count={},
        deprecated=False,
        private=False,
        use_count=0,
        returns=None,
        return_use_count=0,
        arguments=None,
        library=library,
    )


def test_python_internal_keyword_helpers_are_marked_used() -> None:
    parser = _make_python_keyword("Parse Csv To Dataframe", "csv_parser")
    getter = _make_python_keyword("Get Cell Value From Dataframe", "csv_parser")
    getter.use_count = 3
    getter.python_call_targets_normalized = {
        normalize_keyword_name("Parse Csv To Dataframe"),
    }

    _count_python_internal_keyword_uses([parser, getter])

    assert parser.use_count == 1
    assert getter.use_count == 3


def test_python_internal_keyword_usage_propagates_transitively() -> None:
    first = _make_python_keyword("First", "demo_lib")
    second = _make_python_keyword("Second", "demo_lib")
    third = _make_python_keyword("Third", "demo_lib")

    first.use_count = 1
    first.python_call_targets_normalized = {normalize_keyword_name("Second")}
    second.python_call_targets_normalized = {normalize_keyword_name("Third")}

    _count_python_internal_keyword_uses([first, second, third])

    assert second.use_count == 1
    assert third.use_count == 1


def test_python_internal_keyword_usage_propagates_across_libraries() -> None:
    orchestrator = _make_python_keyword("Run Journals", "journal_runner")
    run_batch = _make_python_keyword("Run Batch Process", "run_batch")
    batch_id = _make_python_keyword("Get New Batch Job Id", "run_batch")

    orchestrator.use_count = 1
    orchestrator.python_call_targets_normalized = {
        normalize_keyword_name("Run Batch Process"),
    }
    run_batch.python_call_targets_normalized = {
        normalize_keyword_name("Get New Batch Job Id"),
    }

    _count_python_internal_keyword_uses([orchestrator, run_batch, batch_id])

    assert run_batch.use_count == 1
    assert batch_id.use_count == 1


def test_python_imported_calls_mark_keywords_as_used(tmp_path: Path) -> None:
    send_alert = _make_python_keyword("Send Alert", "send_alert")
    listener = tmp_path / "alert_listener.py"
    listener.write_text(
        (
            "import send_alert as alert\n\n"
            "def close():\n"
            "    alert.send_alert('subject', 'message')\n"
        ),
        encoding="utf8",
    )

    _count_python_imported_keyword_uses([listener], [send_alert])

    assert send_alert.use_count == 1


def test_python_module_level_local_calls_mark_keywords_as_used(
    tmp_path: Path,
) -> None:
    main_keyword = _make_python_keyword("Main", "script_tool")

    script = tmp_path / "script_tool.py"
    script.write_text(
        ("def main():\n    return 0\n\nif __name__ == '__main__':\n    main()\n"),
        encoding="utf8",
    )

    _count_python_imported_keyword_uses([script], [main_keyword])

    assert main_keyword.use_count == 1


def test_python_module_level_call_propagates_to_local_helper(
    tmp_path: Path,
) -> None:
    helper_keyword = _make_python_keyword(
        "Import Features To Test Plan",
        "test_plan_manager",
    )

    script = tmp_path / "test_plan_manager.py"
    script.write_text(
        (
            "def import_features_to_test_plan():\n"
            "    return 0\n\n"
            "def main():\n"
            "    import_features_to_test_plan()\n"
            "    return 0\n\n"
            "if __name__ == '__main__':\n"
            "    main()\n"
        ),
        encoding="utf8",
    )

    _count_python_imported_keyword_uses([script], [helper_keyword])

    assert helper_keyword.use_count == 1


def test_python_test_methods_count_local_helpers_transitively(tmp_path: Path) -> None:
    """Test-runner entry points use local helpers even without a Robot keyword caller."""
    first = _make_python_keyword("Create Sample", "test_widget")
    second = _make_python_keyword("Build Sample", "test_widget")
    unused = _make_python_keyword("Unused Helper", "test_widget")
    script = tmp_path / "test_widget.py"
    script.write_text(
        "def create_sample():\n"
        "    return build_sample()\n"
        "def build_sample():\n"
        "    return 1\n"
        "def unused_helper():\n"
        "    return 2\n"
        "class WidgetTests:\n"
        "    def test_create(self):\n"
        "        create_sample()\n",
        encoding="utf8",
    )

    _count_python_imported_keyword_uses([script], [first, second, unused])

    assert first.use_count == 1
    assert second.use_count == 1
    assert unused.use_count == 0


def test_python_non_test_methods_do_not_mark_local_helpers_used(tmp_path: Path) -> None:
    """Uncalled class methods are not implicitly test entry points."""
    helper = _make_python_keyword("Unused Helper", "widget_test")
    script = tmp_path / "widget_test.py"
    script.write_text(
        "def unused_helper():\n"
        "    return 1\n"
        "class WidgetTests:\n"
        "    def helper_method(self):\n"
        "        unused_helper()\n",
        encoding="utf8",
    )

    _count_python_imported_keyword_uses([script], [helper])

    assert helper.use_count == 0


def test_python_test_method_does_not_mark_another_module_used(tmp_path: Path) -> None:
    """An unresolved local call must not suppress a similarly named external keyword."""
    external = _make_python_keyword("Create Sample", "other_module")
    script = tmp_path / "test_widget.py"
    script.write_text(
        "class WidgetTests:\n    def test_create(self):\n        create_sample()\n",
        encoding="utf8",
    )

    _count_python_imported_keyword_uses([script], [external])

    assert external.use_count == 0


def test_async_test_method_in_suffix_named_file_counts_local_helper(tmp_path: Path) -> None:
    """Test-method entry points also include async methods in *_test.py modules."""
    helper = _make_python_keyword("Create Sample", "widget_test")
    script = tmp_path / "widget_test.py"
    script.write_text(
        "def create_sample():\n"
        "    return 1\n"
        "class WidgetTests:\n"
        "    async def test_create(self):\n"
        "        create_sample()\n",
        encoding="utf8",
    )

    _count_python_imported_keyword_uses([script], [helper])

    assert helper.use_count == 1


def test_test_named_method_in_non_test_module_does_not_count(tmp_path: Path) -> None:
    """A similarly named method in an ordinary library is not a test-runner entry point."""
    helper = _make_python_keyword("Unused Helper", "widget")
    script = tmp_path / "widget.py"
    script.write_text(
        "def unused_helper():\n"
        "    return 1\n"
        "class Widget:\n"
        "    def test_something(self):\n"
        "        unused_helper()\n",
        encoding="utf8",
    )

    _count_python_imported_keyword_uses([script], [helper])

    assert helper.use_count == 0
