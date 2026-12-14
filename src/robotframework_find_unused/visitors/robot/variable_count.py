import ast
import re
from collections import Counter
from collections.abc import Iterable
from typing import TYPE_CHECKING

from robot.api.parsing import (
    KeywordCall,
    ModelVisitor,
    Token,
    Variable,
)
from robot.parsing.model.statements import Statement
from robot.variables.search import search_variable

from robotframework_find_unused.common.const import UNKNOWN_USE_FILE_ID, VariableData
from robotframework_find_unused.common.normalize import (
    normalize_file_path,
    normalize_keyword_name,
    normalize_variable_name,
)
from robotframework_find_unused.parse.parse_variable import get_variables_in_string
from robotframework_find_unused.resolve.resolve_variables import (
    SUPPORTED_BUILTIN_VARS,
    resolve_variable_name,
)

if TYPE_CHECKING:
    from robot.api.parsing import (
        Arguments,
        File,
        For,
        If,
        Keyword,
        TemplateArguments,
        TestCase,
        Var,
        VariableSection,
        While,
    )


class RobotVisitorVariableUses(ModelVisitor):
    """
    Visit file and count variable usage.
    """

    variables: dict[str, VariableData]

    # Details: https://robotframework.org/robotframework/latest/RobotFrameworkUserGuide.html#special-variable-syntax
    _pattern_eval_variable = re.compile(r"\$(\w+)")
    # Details: https://robotframework.org/robotframework/latest/RobotFrameworkUserGuide.html#inline-python-evaluation
    _pattern_inline_eval = re.compile(r"\${{(.+?)}}")
    _pattern_feature_outline_arg = re.compile(r"<([^<>]+)>")
    # Trailing extended syntax (`${file_type.lower()}`) is not part of the selector name.
    _pattern_dynamic_name_template = re.compile(r"^(.*)\$\{([a-z0-9]+)[^{}]*\}(.*)$")
    _pattern_dynamic_name_template_raw = re.compile(
        r"^[\$@&%]\{(.*)\$\{([^{}]+)\}(.*)\}$",
    )
    _pattern_selector_case_conversion = re.compile(r"\.(?:lower|upper|casefold)\(\)$")

    def __init__(
        self,
        variable_defs: dict[str, VariableData],
        *,
        selector_context_rows: dict[tuple[str, str], list[dict[str, str]]] | None = None,
    ) -> None:
        self.variables = variable_defs
        self.current_working_file: str | None = None
        self.current_keyword: str = ""
        self.local_aliases: dict[str, str] = {}
        self.alias_lines: set[int] = set()
        self.selector_context_rows: dict[tuple[str, str], list[dict[str, str]]] = (
            selector_context_rows if selector_context_rows is not None else {}
        )
        self.context_literals_normalized: set[str] = set()
        self.selector_context_literals_normalized: dict[str, set[str]] = {}
        self.selector_context_literals_all_normalized: set[str] = set()
        super().__init__()

    def visit_File(self, node: "File"):  # noqa: N802
        """Keep track of the current working file"""
        if node.source is not None:
            self.current_working_file = normalize_file_path(node.source)

        return self.generic_visit(node)

    def visit_Keyword(self, node: "Keyword") -> None:  # noqa: N802
        """Keep local selector aliases inside their defining keyword."""
        self._visit_local_scope(node)

    def visit_TestCase(self, node: "TestCase") -> None:  # noqa: N802
        """Keep local selector aliases inside their defining test."""
        self._visit_local_scope(node)

    def _visit_local_scope(self, node: "Keyword | TestCase") -> None:
        previous: tuple[str, dict[str, str], set[int]] = (
            self.current_keyword,
            self.local_aliases,
            self.alias_lines,
        )
        self.current_keyword = normalize_keyword_name(node.name)
        self.local_aliases = {}
        self.alias_lines = self._find_alias_lines(node)
        try:
            self.generic_visit(node)
        finally:
            self.current_keyword, self.local_aliases, self.alias_lines = previous

    def _find_alias_lines(self, node: "Keyword | TestCase") -> set[int]:
        """Only infer straight-line scalar aliases with a single assignment."""
        writes: Counter[str] = Counter()
        for child in ast.walk(node):
            if not isinstance(child, Statement):
                continue
            values: list[str] = [
                token.value.rstrip(" =") for token in child.get_tokens(Token.VARIABLE, Token.ASSIGN)
            ]
            if isinstance(child, KeywordCall) and child.args:
                keyword: str = normalize_keyword_name(child.keyword).removeprefix("builtin.")
                if keyword in (
                    "setlocalvariable",
                    "settestvariable",
                    "setsuitevariable",
                    "setglobalvariable",
                ):
                    values.append(child.args[0])
            for value in values:
                if value.startswith("${"):
                    writes[normalize_variable_name(value)] += 1

        lines: set[int] = set()
        for statement in node.body:
            if not isinstance(statement, Statement) or statement.get_token("VAR") is None:
                continue
            name = statement.get_token(Token.VARIABLE)
            if name is not None and writes[normalize_variable_name(name.value.rstrip(" ="))] == 1:
                lines.add(statement.lineno)
        return lines

    def _replace_local_aliases(self, text: str) -> str:
        remaining: str = text
        parts: list[str] = []
        for variable in get_variables_in_string(text):
            before, remaining = remaining.split(variable, maxsplit=1)
            name: str = normalize_variable_name(variable)
            replacement: str = (
                variable
                if self._is_runtime_selector_template(name)
                else self.local_aliases.get(name, variable)
            )
            parts.extend((before, replacement))
        parts.append(remaining)
        return "".join(parts)

    def register_context_literals(self, values: Iterable[str]) -> None:
        """
        Register plain-text values that can help resolve dynamic variable names.
        """
        for value in values:
            value = value.strip()
            if value == "":
                continue

            self.context_literals_normalized.add(
                normalize_variable_name(value, strip_decoration=False),
            )

    def register_selector_context_literals(
        self,
        selector_name: str,
        values: Iterable[str],
    ) -> None:
        """
        Register selector-scoped literals (for example from feature table columns).
        """
        selector_name_normalized = normalize_variable_name(
            selector_name,
            strip_decoration=False,
        )
        if selector_name_normalized == "":
            return

        selector_values = self.selector_context_literals_normalized.setdefault(
            selector_name_normalized,
            set(),
        )
        for value in values:
            value = value.strip()
            if value == "":
                continue
            normalized_value = normalize_variable_name(
                value,
                strip_decoration=False,
            )
            selector_values.add(normalized_value)
            self.selector_context_literals_all_normalized.add(normalized_value)

    def visit_VariableSection(self, node: "VariableSection"):  # noqa: N802
        """
        Look for used variables in variable definitions.
        """
        for var_node in node.body:
            if not isinstance(var_node, Variable):
                continue
            self._count_used_vars_in_args(var_node.value)

        return self.generic_visit(node)

    def visit_Arguments(self, node: "Arguments"):  # noqa: N802
        """
        Look for used variables in the default value of keyword arguments.
        """
        arguments = node.values

        for argument in arguments:
            if "=" not in argument:
                # Argument has no default. We don't care about it.
                continue

            argument_default = argument.split("=", 1)[1]
            self._count_used_vars_in_args([argument_default])

        return self.generic_visit(node)

    def visit_KeywordCall(self, node: "KeywordCall"):  # noqa: N802
        """
        Look for used variables called keyword arguments.
        """
        keyword_name_normalized = normalize_keyword_name(node.keyword)

        # Feature steps are parsed as keyword calls where placeholders are often in the keyword
        # name itself instead of argument columns.
        self._count_used_vars_in_args([node.keyword])

        if keyword_name_normalized == "evaluate":
            self._count_used_vars_in_eval(node.args[0])
        elif keyword_name_normalized in (
            "settestvariable",
            "setsuitevariable",
            "setglobalvariable",
        ):
            self._count_used_vars_in_args(node.args[1:])
        elif (
            keyword_name_normalized in ("getvariablevalue", "builtin.getvariablevalue")
            and node.args
        ):
            self._count_used_variable_name(node.args[0])
            self._count_used_vars_in_args(node.args[1:])
        elif (
            keyword_name_normalized in ("getfromdictionary", "collections.getfromdictionary")
            and len(node.args) > 1
            and not get_variables_in_string(node.args[1])
            and "]" not in node.args[1]
            and "\\" not in node.args[1]
        ):
            key = node.args[1].removeprefix("key=")
            self._count_used_vars_in_args([node.args[0] + "[" + key + "]"])
            self._count_used_vars_in_args(node.args[1:])
        else:
            self._count_used_vars_in_args(node.args)

        return self.generic_visit(node)

    def visit_TemplateArguments(self, node: "TemplateArguments"):  # noqa: N802
        """
        Look for used variables in templated tests.
        """
        self._count_used_vars_in_args(node.args)

        return self.generic_visit(node)

    def visit_For(self, node: "For"):  # pyright: ignore[reportIncompatibleMethodOverride] # noqa: N802  # ty: ignore[invalid-method-override]
        """
        Look for used variables in for loop conditions.
        """
        self._count_used_vars_in_args(node.values)

        return self.generic_visit(node)

    def visit_If(self, node: "If"):  # pyright: ignore[reportIncompatibleMethodOverride] # noqa: N802  # ty: ignore[invalid-method-override]
        """
        Look for used variables in if/else/elseif statement conditions.
        """
        if node.condition:
            self._count_used_vars_in_eval(node.condition)

        return self.generic_visit(node)

    def visit_While(self, node: "While"):  # pyright: ignore[reportIncompatibleMethodOverride] # noqa: N802
        """
        Look for used variables in while loop conditions.
        """
        if node.condition:
            self._count_used_vars_in_eval(node.condition)

        return self.generic_visit(node)

    def visit_Var(self, node: "Var") -> None:  # noqa: N802
        """
        Look for used variables in values assigned with VAR syntax.
        """
        self._count_used_vars_in_args(node.value)

        scope: str = node.scope.upper() if node.scope else "LOCAL"
        if (
            node.lineno in self.alias_lines
            and scope == "LOCAL"
            and node.name.startswith("${")
            and len(node.value) == 1
        ):
            self.local_aliases[normalize_variable_name(node.name.rstrip(" ="))] = (
                self._replace_local_aliases(node.value[0])
            )

        return self.generic_visit(node)

    def count_used_vars_in_strings(self, values: Iterable[str]) -> None:
        """
        Count variable use for free-form strings outside Robot AST nodes.
        """
        self._count_used_vars_in_args(values)

    def _count_used_vars_in_eval(self, eval_str: str) -> None:
        """
        Count used variables found in a python evaluation context
        """
        used_vars = self._get_used_vars_in_eval(eval_str)
        used_vars = self._filter_supported_vars(used_vars)
        for name in used_vars:
            self._count_variable_use(name)

    def _get_used_vars_in_eval(self, eval_str: str) -> list[str]:
        """
        Return a list of used variables in a given evaluated Python expression
        """
        eval_str = eval_str.strip()
        used_vars = self._get_used_vars_in_args([eval_str])

        match = self._pattern_eval_variable.findall(eval_str)
        for var in match:
            used_vars.append("${" + normalize_variable_name(var) + "}")

        return used_vars

    def _count_used_vars_in_args(self, args: Iterable[str]) -> None:
        """
        Count used variables found in a list of arguments
        """
        used_vars = self._get_used_vars_in_args(args)
        used_vars = self._filter_supported_vars(used_vars)
        for name in used_vars:
            self._count_variable_use(name)

    def _count_used_variable_name(self, name: str) -> None:
        """Count a variable passed by name to a builtin lookup keyword."""
        name = name.removeprefix("\\")
        if len(name) > 1 and name[0] in "$@&" and name[1] != "{":
            name = f"{name[0]}{{{name[1:]}}}"
        self._count_used_vars_in_args([name])

    def _get_used_vars_in_args(self, args: Iterable[str]) -> list[str]:
        """
        Return a list of used variables in a given list of strings
        """
        used_vars = []
        for arg in args:
            remaining = arg
            while remaining:
                match = search_variable(remaining, identifiers="$@&%", ignore_errors=True)
                if not match:
                    break
                used_vars.append(match.match)
                remaining = match.after

            for outline_arg in self._pattern_feature_outline_arg.findall(arg):
                outline_arg = outline_arg.strip()
                if outline_arg == "":
                    continue
                used_vars.append("${" + outline_arg + "}")

            eval_match = self._pattern_inline_eval.findall(arg)
            for inline_eval in eval_match:
                used_vars += self._get_used_vars_in_eval(inline_eval)

        return used_vars

    def _filter_supported_vars(self, variables: list[str]) -> list[str]:
        """
        Filter out unsupported variables and some Robot builtin stuff.
        """
        filtered = []
        for original_var in variables:
            formatted_var, items = self._dictionary_reference(original_var)
            if self.local_aliases:
                formatted_var = (
                    formatted_var[:2]
                    + self._replace_local_aliases(
                        formatted_var[2:-1],
                    )
                    + formatted_var[-1:]
                )
            var = normalize_variable_name(formatted_var)
            unresolved_template_var = var

            try:
                float(var)
                # Is a number, not a variable name.
                # Details: https://robotframework.org/robotframework/latest/RobotFrameworkUserGuide.html#number-variables
                continue
            except ValueError:
                pass

            if var in SUPPORTED_BUILTIN_VARS:
                continue

            (var, used_vars) = resolve_variable_name(var, self.variables)
            for v in used_vars:
                self._count_variable_use(v)
                self._count_dictionary_entries(v, ())

            selectors: list[str] = get_variables_in_string(formatted_var[2:-1])
            if len(selectors) > 1:
                dynamic_candidates = self._expand_paired_selectors(formatted_var[2:-1], selectors)
            else:
                dynamic_candidates = self._expand_dynamic_name_candidates(
                    formatted_var,
                    unresolved_template_var,
                    var,
                )
            if len(dynamic_candidates) > 0:
                filtered.extend(
                    self._count_dictionary_candidates(dynamic_candidates, formatted_var, items),
                )
                continue

            extended_var = var
            if not var.isalnum():
                # Potential extended variable syntax
                var = self._normalize_extended_variable_syntax(var)

            self._count_dictionary_access(var, extended_var, formatted_var, items)
            filtered.append(var)

        return filtered

    def _dictionary_reference(self, original_var: str) -> tuple[str, tuple[str, ...]]:
        reference = search_variable(original_var, identifiers="$@&%", ignore_errors=True)
        items = tuple(reference.items)
        if items:
            self._count_used_vars_in_args(items)
            return f"{reference.identifier}{{{reference.base}}}", items
        return original_var, ()

    def _count_dictionary_candidates(
        self,
        candidates: list[str],
        reference: str,
        items: tuple[str, ...],
    ) -> list[str]:
        roots: list[str] = []
        for candidate in candidates:
            root = self._normalize_extended_variable_syntax(candidate)
            self._count_dictionary_access(root, candidate, reference, items)
            roots.append(root)
        return roots

    def _count_dictionary_access(
        self,
        root: str,
        extended_name: str,
        reference: str,
        items: tuple[str, ...],
    ) -> None:
        if root not in self.variables or not self.variables[root].dictionary_entries:
            return
        path: list[str] = []
        if extended_name != root:
            suffix = extended_name[len(root) :]
            body = reference[2:-1]
            raw_suffix = next(
                (
                    body[index:]
                    for index, character in enumerate(body)
                    if character == "."
                    and normalize_variable_name(body[index:], strip_decoration=False) == suffix
                ),
                "",
            )
            if not raw_suffix or get_variables_in_string(raw_suffix):
                self._count_dictionary_entries(root, ())
                return
            for key in raw_suffix[1:].split("."):
                if not key.isidentifier():
                    self._count_dictionary_entries(root, tuple(path))
                    return
                path.append(key)
        for item in items:
            if get_variables_in_string(item) or "\\" in item:
                break
            path.append(item)
        self._count_dictionary_entries(root, tuple(path))

    def _count_dictionary_entries(self, root: str, keys: tuple[str, ...]) -> None:
        if root not in self.variables:
            return
        for entry in self.variables[root].dictionary_entries:
            path = entry.dictionary_path
            if path[: len(keys)] == keys or keys[: len(path)] == path:
                entry.use_count += 1
                entry.used_in_files.add(self.current_working_file or UNKNOWN_USE_FILE_ID)

    def _expand_dynamic_name_candidates(
        self,
        formatted_var: str,
        unresolved_template_var: str,
        resolved_var: str,
    ) -> list[str]:
        """
        Expand dynamic variable-name patterns to all matching concrete variable names.

        Example:
            unresolved_template_var="originalmifirreportfile${entity}"
            matches candidates like "originalmifirreportfilenl" and
            "originalmifirreportfilebe".
        """
        if "${" not in unresolved_template_var:
            return []

        raw_match = self._pattern_dynamic_name_template_raw.match(formatted_var)
        if not raw_match:
            return []

        (raw_prefix, raw_template_var_name, raw_suffix) = raw_match.groups()
        has_separator_boundary = (
            raw_prefix.endswith(("_", ".", "-"))
            or raw_prefix.endswith(" ")
            or raw_suffix.startswith(("_", ".", "-"))
            or raw_suffix.startswith(" ")
        )
        if not has_separator_boundary and not (
            raw_prefix == "" and raw_suffix == ""
        ):
            return []

        match = self._pattern_dynamic_name_template.match(unresolved_template_var)
        if not match:
            return []

        (prefix, template_var_name, suffix) = match.groups()
        is_fully_dynamic = prefix == "" and suffix == ""

        # Guard against obvious non-variable selectors like `${HELLO_${1}}`
        # and `${HELLO_${True}}`.
        if template_var_name.isdigit():
            return []

        if template_var_name in SUPPORTED_BUILTIN_VARS:
            return []

        candidates = [
            var_name
            for var_name in self._dictionary_candidate_names()
            if var_name.startswith(prefix) and var_name.endswith(suffix)
        ]

        is_runtime_branch_selector = (
            len(candidates) > 1
            and self._is_runtime_selector_template(template_var_name)
            and (
                not is_fully_dynamic
                or formatted_var.startswith(("@{", "&{"))
            )
        )

        context_filtered_candidates = self._filter_candidates_with_context_literals(
            candidates,
            prefix,
            suffix,
            template_var_name,
            raw_template_var_name,
        )

        # Runtime selector templates are commonly configured per profile/run.
        # For branch names with a static part (e.g. REPORT_PATH_${ENTITY} or
        # ${ENTITY}_REPORT_PATH), count all matching branches instead of
        # narrowing to the branch the current configuration happens to select.
        if is_runtime_branch_selector:
            return candidates

        if len(context_filtered_candidates) > 0:
            return context_filtered_candidates

        # Guard against fully dynamic names like `${${field_name}}` when no
        # reliable context narrowed the candidate set.
        if is_fully_dynamic:
            if resolved_var != unresolved_template_var and resolved_var in self.variables:
                return [resolved_var]
            root_candidates = [candidate for candidate in candidates if candidate in self.variables]
            if len(root_candidates) == 1:
                return root_candidates
            return []

        if resolved_var != unresolved_template_var and resolved_var in self.variables:
            return [resolved_var]

        if len(candidates) == 1:
            return candidates

        if len(candidates) == 0:
            return []

        # Keep unresolved runtime selectors safe for patterns like
        # `@{${ENV}_GROUP_IDS}` where no selector value is defined.
        if (
            resolved_var == unresolved_template_var
            and self._is_runtime_selector_template(template_var_name)
        ):
            return candidates

        # Ambiguous dynamic template with multiple possible matches and no
        # reliable selector context; avoid marking all candidates as used.
        return []

    def _expand_paired_selectors(self, body: str, selectors: list[str]) -> list[str]:
        parts: list[str] = []
        remaining: str = body
        names: list[str] = []
        for selector in selectors:
            before, remaining = remaining.split(selector, maxsplit=1)
            parts.append(normalize_variable_name(before, strip_decoration=False))
            names.append(
                self._pattern_selector_case_conversion.sub("", normalize_variable_name(selector)),
            )
        parts.append(normalize_variable_name(remaining, strip_decoration=False))

        if all(self._is_runtime_selector_template(name) for name in names) and not any(
            char.isalnum() for part in parts for char in part
        ):
            return []

        scope: tuple[str, str] = (self.current_working_file or "", self.current_keyword)
        rows: list[dict[str, str]] = self.selector_context_rows.get(scope, [])
        patterns: set[str] = set()
        for row in [*rows, {}]:
            pattern: str | None = self._paired_selector_pattern(parts, names, row)
            if pattern is not None:
                patterns.add(pattern)
        compiled: list[re.Pattern[str]] = [re.compile(pattern) for pattern in patterns]
        return [
            name
            for name in self._dictionary_candidate_names()
            if any(pattern.fullmatch(name) for pattern in compiled)
        ]

    def _dictionary_candidate_names(self) -> list[str]:
        names = list(self.variables)
        for root, variable in self.variables.items():
            for entry in variable.dictionary_entries:
                if all(key.isidentifier() for key in entry.dictionary_path):
                    names.append(
                        root
                        + "."
                        + normalize_variable_name(
                            ".".join(entry.dictionary_path),
                            strip_decoration=False,
                        ),
                    )
        return list(dict.fromkeys(names))

    def _paired_selector_pattern(
        self,
        parts: list[str],
        names: list[str],
        row: dict[str, str],
    ) -> str | None:
        pattern: str = re.escape(parts[0])
        runtime_groups: dict[str, str] = {}
        for index, name in enumerate(names):
            if self._is_runtime_selector_template(name):
                if name in runtime_groups:
                    pattern += f"(?P={runtime_groups[name]})"
                else:
                    group: str = f"selector_{len(runtime_groups)}"
                    runtime_groups[name] = group
                    pattern += f"(?P<{group}>.+?)"
            else:
                literal: str | None = self._selector_literal(name, row)
                if literal is None:
                    return None
                pattern += re.escape(literal)
            pattern += re.escape(parts[index + 1])
        return pattern

    def _selector_literal(self, name: str, row: dict[str, str]) -> str | None:
        literal: str | None = row.get(name)
        if literal is None:
            embedded_names: set[str] = {
                normalize_variable_name(variable)
                for variable in get_variables_in_string(self.current_keyword)
            }
            if name in embedded_names or name not in self.variables:
                return None
            values: tuple[str, ...] = tuple(self.variables[name].value)
            if len(values) != 1:
                return None
            literal = values[0]
        if get_variables_in_string(literal) or self._pattern_feature_outline_arg.search(literal):
            return None
        return normalize_variable_name(literal, strip_decoration=False)

    def _is_runtime_selector_template(self, template_var_name: str) -> bool:
        template_var_name_normalized = normalize_variable_name(
            template_var_name,
            strip_decoration=False,
        )
        return template_var_name_normalized in {
            "env",
            "environment",
            "entity",
            "month",
        }

    def _filter_candidates_with_context_literals(
        self,
        candidates: list[str],
        prefix: str,
        suffix: str,
        template_var_name: str,
        raw_template_var_name: str,
    ) -> list[str]:
        """
        Keep dynamic-name candidates whose variable-specific segment appears in context literals.

        Context literals are loaded from feature table values and help map selectors such as
        `${asset class ${asset class id}}` to concrete variables like
        `${asset class business values}`.
        """
        template_var_name_normalized = normalize_variable_name(
            template_var_name,
            strip_decoration=False,
        )

        selector_signal_candidates: list[str] = []

        selector_scoped_literals = self.selector_context_literals_normalized.get(
            template_var_name_normalized,
            set(),
        )

        # Selector-scoped literals are strongest signal (same semantic column).
        selector_filtered = self._filter_candidates_against_literals(
            candidates,
            prefix,
            suffix,
            selector_scoped_literals,
        )
        if len(selector_filtered) > 0:
            selector_signal_candidates.extend(selector_filtered)

        for alias_selector_name in self._get_selector_alias_names(
            raw_template_var_name,
        ):
            alias_literals = self.selector_context_literals_normalized.get(
                alias_selector_name,
                set(),
            )
            alias_filtered = self._filter_candidates_against_literals(
                candidates,
                prefix,
                suffix,
                alias_literals,
            )
            if len(alias_filtered) > 0:
                selector_signal_candidates.extend(alias_filtered)

        boolean_filtered = self._filter_boolean_candidates_with_selector_literals(
            candidates,
            prefix,
            suffix,
        )
        if len(boolean_filtered) > 0:
            selector_signal_candidates.extend(boolean_filtered)

        # Literals captured for this selector describe every value the selector can take,
        # so unrelated literals from other selectors must not widen the result.
        if len(selector_signal_candidates) > 0:
            return list(dict.fromkeys(selector_signal_candidates))

        # Generic literals (unattributed captures) are fallback.
        return self._filter_candidates_against_literals(
            candidates,
            prefix,
            suffix,
            self.context_literals_normalized,
        )

    def _filter_candidates_against_literals(
        self,
        candidates: list[str],
        prefix: str,
        suffix: str,
        literals: set[str],
    ) -> list[str]:
        if len(literals) == 0:
            return []

        filtered = []
        prefix_len = len(prefix)
        suffix_len = len(suffix)

        for candidate in candidates:
            if suffix_len > 0:
                middle = candidate[prefix_len:-suffix_len]
            else:
                middle = candidate[prefix_len:]

            if middle in literals:
                filtered.append(candidate)

        return filtered

    def _filter_boolean_candidates_with_selector_literals(
        self,
        candidates: list[str],
        prefix: str,
        suffix: str,
    ) -> list[str]:
        if len(candidates) == 0:
            return []

        boolean_literals = {"yes", "no"}
        if len(self.selector_context_literals_all_normalized & boolean_literals) == 0:
            return []

        filtered = []
        prefix_len = len(prefix)
        suffix_len = len(suffix)

        for candidate in candidates:
            if suffix_len > 0:
                middle = candidate[prefix_len:-suffix_len]
            else:
                middle = candidate[prefix_len:]

            if middle in boolean_literals:
                if middle in self.selector_context_literals_all_normalized:
                    filtered.append(candidate)
                continue

            return []

        return filtered

    def _get_selector_alias_names(self, raw_template_var_name: str) -> list[str]:
        """
        Return ordered fallback selector aliases for selector-scoped feature columns.

        Examples:
        - `${classification id ${classification id}}` -> `id`
        - `${region of activity ${region of activity}}` -> `region`
        """
        aliases: list[str] = []

        # Pattern: "<noun> of ..." often maps to feature columns like "<noun>".
        of_match = re.match(r"^\s*([a-z0-9]+)\s+of\b", raw_template_var_name.casefold())
        if of_match is not None:
            alias = normalize_variable_name(
                of_match.group(1),
                strip_decoration=False,
            )
            if alias != "":
                aliases.append(alias)

        # Last-token fallback supports patterns like "classification id" -> "id".
        tokens = [
            token
            for token in re.split(r"[^a-z0-9]+", raw_template_var_name.casefold())
            if token != ""
        ]
        if len(tokens) > 1:
            alias = normalize_variable_name(tokens[-1], strip_decoration=False)
            if alias != "" and alias not in aliases:
                aliases.append(alias)

        return aliases

    def _normalize_extended_variable_syntax(self, var: str) -> str:
        if var in self.variables:
            return var

        dict_root_match = self._match_dictionary_root_for_extended_var(var)
        if dict_root_match is not None:
            return dict_root_match

        var_name = var
        while len(var_name) > 0:
            # Remove all trailing alphanumeric
            while len(var_name) > 0 and var_name[-1].isalnum():
                var_name = var_name[0:-1]
            if len(var_name) == 0:
                break

            # Remove single trailing special char
            var_name = var_name[0:-1]
            if len(var_name) == 0:
                break

            if var_name in self.variables:
                return var_name

        # Could not find var. Don't modify.
        return var

    def _match_dictionary_root_for_extended_var(self, var: str) -> str | None:
        """
        Fallback for dynamic dotted syntax where selectors resolve to prefixed roots.

        Example: `${${ENV}.${ENTITY}.${account_type}_ACCOUNT_PERSON_ID}` may become
        `accbe.nl.self...` while the imported dictionary variable is `&{ACC}`.
        In that case, map root `accbe` back to known dict root `acc`.
        """
        if "." not in var:
            return None

        root = var.split(".", maxsplit=1)[0]
        root_normalized = normalize_variable_name(root)
        if root_normalized == "":
            return None

        dict_candidates = [
            normalized_name
            for normalized_name, data in self.variables.items()
            if data.name.startswith("&{")
        ]
        if len(dict_candidates) == 0:
            return None

        matching = [
            candidate
            for candidate in dict_candidates
            if root_normalized.startswith(candidate)
        ]
        if len(matching) == 0:
            return None

        # Prefer the most specific root if multiple prefixes match.
        matching = sorted(matching, key=len, reverse=True)
        return matching[0]

    def _count_variable_use(self, normalized_name: str) -> None:
        """
        Count the variable.
        """
        if normalized_name not in self.variables:
            # Unknown variable definition. Ignore
            return
        self.variables[normalized_name].use_count += 1
        self.variables[normalized_name].used_in_files.add(
            self.current_working_file or UNKNOWN_USE_FILE_ID,
        )


class RobotVisitorContextLiterals(ModelVisitor):
    """
    Collect plain-text context literals from embedded-argument keyword calls.
    """

    _embedded_patterns: list[tuple[re.Pattern[str], list[str], tuple[str, str]]]
    _normalized_calls: list[str]
    _pattern_bdd_prefix = re.compile(r"^(given|when|then|and|but)\s+", re.IGNORECASE)

    def __init__(self) -> None:
        self._embedded_patterns = []
        self._normalized_calls = []
        self.current_working_file: str = ""
        super().__init__()

    def visit_File(self, node: "File") -> None:  # noqa: N802
        """Associate captured selector rows with the resource that defines the keyword."""
        self.current_working_file = normalize_file_path(node.source) if node.source else ""
        self.generic_visit(node)

    def visit_Keyword(self, node: "Keyword") -> None:  # noqa: N802
        """Collect embedded patterns with their defining scope."""
        pattern = self._build_embedded_capture_pattern(node.name)
        if pattern is not None:
            scope: tuple[str, str] = (
                self.current_working_file,
                normalize_keyword_name(node.name),
            )
            self._embedded_patterns.append((*pattern, scope))

        return self.generic_visit(node)

    def visit_KeywordCall(self, node: "KeywordCall") -> None:  # noqa: N802
        """Collect call names with and without their BDD prefixes."""
        self._normalized_calls.append(normalize_keyword_name(node.keyword))

        stripped_keyword = self._pattern_bdd_prefix.sub("", node.keyword, count=1)
        if stripped_keyword != node.keyword:
            self._normalized_calls.append(normalize_keyword_name(stripped_keyword))

        return self.generic_visit(node)

    def get_context_literals(self) -> list[str]:
        """Return captured literals for the existing single-selector inference."""
        values: set[str] = set()
        for literals in self.get_selector_context_literals().values():
            values.update(literals)

        return list(values)

    def get_selector_context_literals(self) -> dict[str, list[str]]:
        """
        Return captured literals grouped by the embedded argument they were captured from.

        A call to `Add Identification ${identification} With Value ${value}` registers its
        first argument under selector `identification`, so a dynamic name like
        `${identification ${identification}}` only resolves to the values that are really
        passed to that keyword.
        """
        values: dict[str, set[str]] = {}
        for rows in self.get_selector_context_rows().values():
            for row in rows:
                for selector_name, value in row.items():
                    values.setdefault(selector_name, set()).add(value)
        return {name: list(literals) for name, literals in values.items()}

    def get_selector_context_rows(self) -> dict[tuple[str, str], list[dict[str, str]]]:
        """Keep values from the same call together instead of combining unrelated selector pairs."""
        rows: dict[tuple[str, str], list[dict[str, str]]] = {}
        for call in self._normalized_calls:
            for pattern, selector_names, scope in self._embedded_patterns:
                match = pattern.fullmatch(call)
                if not match:
                    continue
                row: dict[str, str] = {
                    name: value
                    for name, value in zip(selector_names, match.groups(), strict=True)
                    if name and value
                }
                rows.setdefault(scope, []).append(row)
        return rows

    def _build_embedded_capture_pattern(
        self,
        keyword_name: str,
    ) -> tuple[re.Pattern[str], list[str]] | None:
        normalized = normalize_keyword_name(keyword_name)
        embedded_vars = get_variables_in_string(normalized)
        if len(embedded_vars) == 0:
            return None

        pattern = "^"
        remaining = normalized
        selector_names = []
        for embedded_var in embedded_vars:
            (prefix, remaining) = remaining.split(embedded_var, maxsplit=1)
            pattern += re.escape(prefix)
            pattern += "(.+?)"
            selector_names.append(normalize_variable_name(embedded_var))
        pattern += re.escape(remaining)
        pattern += "$"
        return (re.compile(pattern), selector_names)
