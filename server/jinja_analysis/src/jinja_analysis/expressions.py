"""Scoped expression normalization. Jinja, not VODLoft, evaluates constants."""
from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy

from jinja2 import Environment, nodes
from jinja2.runtime import EvalContext, Undefined
from jinja2.sandbox import ImmutableSandboxedEnvironment, SandboxedEnvironment
from jinja2.visitor import NodeTransformer

from .filters import VOLATILE_FILTERS


EMIT_FILTER = "__vodloft_analysis_emit"
JINJA_UNDEFINED_FILTER = "__vodloft_analysis_undefined"
INTERNAL_FILTERS = frozenset({EMIT_FILTER, JINJA_UNDEFINED_FILTER})


class ExpressionAnalysisLimit(Exception):
    pass


def jinja_undefined_value() -> Undefined:
    """Return Jinja's standard implicit-conditional Undefined value.

    Jinja deliberately uses the base Undefined class for an inline conditional
    without an else, even when the template environment uses StrictUndefined.
    """
    return Undefined(
        hint="the inline if-expression evaluated to false and no else section was defined",
    )


def _jinja_undefined(_value: object) -> Undefined:
    return jinja_undefined_value()


def jinja_undefined_expression(*, lineno: int | None = None) -> nodes.Filter:
    """Create the private symbolic expression for Jinja's implicit Undefined."""
    return nodes.Filter(
        nodes.Const(None),
        JINJA_UNDEFINED_FILTER,
        [],
        [],
        None,
        None,
        lineno=lineno,
    )


def is_jinja_undefined_expression(node: nodes.Node) -> bool:
    return isinstance(node, nodes.Filter) and node.name == JINJA_UNDEFINED_FILTER


def _check_size(node: nodes.Node, limit: int = 2048) -> None:
    pending = [node]
    while pending:
        limit -= 1
        if limit < 0:
            raise ExpressionAnalysisLimit("Jinja analysis reached its expression-size limit")
        current = pending.pop()
        if isinstance(current, nodes.Const) and isinstance(current.value, str) and len(current.value) > 8192:
            raise ExpressionAnalysisLimit("Jinja analysis reached its constant-size limit")
        pending.extend(current.iter_child_nodes())


def expression_key(value: object) -> tuple:
    """A structural key without source locations, object reprs or environments."""
    if isinstance(value, nodes.Node):
        return (type(value).__name__, getattr(value, "_analysis_scope", None),
                *(expression_key(getattr(value, field)) for field in value.fields))
    if isinstance(value, (list, tuple)):
        return (type(value).__name__, *(expression_key(item) for item in value))
    if isinstance(value, dict):
        return ("dict", *(sorted((expression_key(k), expression_key(v)) for k, v in value.items())))
    return (type(value).__name__, value)


def expression_dependencies(node: nodes.Node) -> frozenset[str]:
    """Original input dependencies survive alias substitution/constant folding."""
    dependencies = set(getattr(node, "_analysis_dependencies", ()))
    if isinstance(node, nodes.Name):
        dependencies.add(node.name.removeprefix("__vodloft_input_"))
    if isinstance(node, nodes.Filter) and node.name in VOLATILE_FILTERS:
        dependencies.add("@" + node.name)
    if isinstance(node, nodes.Call):
        dependencies.add("@call")
    for child in node.iter_child_nodes():
        dependencies.update(expression_dependencies(child))
    return frozenset(dependencies)


# What a sandbox copies of the caller's environment: everything that changes how a template is read or a value printed.
_SETTINGS = (
    "block_start_string", "block_end_string", "variable_start_string", "variable_end_string", "comment_start_string",
    "comment_end_string", "line_statement_prefix", "line_comment_prefix", "trim_blocks", "lstrip_blocks",
    "newline_sequence", "keep_trailing_newline", "undefined", "finalize", "autoescape",
)


def analysis_environment(environment: Environment) -> Environment:
    """The environment the analysis folds constants in: the caller's, always sandboxed.

    Folding evaluates parts of a template that may come from another program's settings, so it reads attributes
    the way a sandboxed render would, also when the caller hands in a plain environment.
    """
    if isinstance(environment, SandboxedEnvironment):
        result = environment.overlay()
    else:
        result = ImmutableSandboxedEnvironment(**{name: getattr(environment, name) for name in _SETTINGS})
        result.tests = dict(environment.tests)
    result.filters = dict(environment.filters)
    result.filters[EMIT_FILTER] = environment.finalize or str
    result.filters[JINJA_UNDEFINED_FILTER] = _jinja_undefined
    return result


def depends_on_runtime(node: nodes.Node) -> bool:
    if isinstance(node, (nodes.Call, nodes.Name)):
        return True
    if isinstance(node, nodes.Filter) and node.name in VOLATILE_FILTERS:
        return True
    return any(depends_on_runtime(child) for child in node.iter_child_nodes())


class NormalizeExpression(NodeTransformer):
    def __init__(self, environment: Environment, bindings: Mapping[str, nodes.Expr]):
        self.environment = environment
        self.bindings = bindings

    def visit_Name(self, node: nodes.Name, *args, **kwargs):
        # A binding was normalized when assigned. Revisiting it here would make
        # later assignments retroactively change earlier aliases.
        if node.ctx == "load" and not getattr(node, "_analysis_input", False) and node.name in self.bindings:
            _check_size(self.bindings[node.name])
            return deepcopy(self.bindings[node.name])
        return node

    def generic_visit(self, node: nodes.Node, *args, **kwargs):
        node = super().generic_visit(node, *args, **kwargs)
        if isinstance(node, nodes.Expr) and not isinstance(node, (nodes.Const, nodes.TemplateData)):
            if not depends_on_runtime(node):
                if isinstance(node, nodes.Pow):
                    raise ExpressionAnalysisLimit("Exponentiation is not constant-folded during analysis")
                if isinstance(node, nodes.Mul) and isinstance(node.left, nodes.Const) and isinstance(node.right, nodes.Const):
                    left, right = node.left.value, node.right.value
                    if isinstance(left, int) and isinstance(right, (str, list, tuple)):
                        left, right = right, left
                    if isinstance(left, (str, list, tuple)) and isinstance(right, int) and len(left) * max(0, right) > 8192:
                        raise ExpressionAnalysisLimit("Jinja analysis reached its constant-size limit")
                try:
                    value = node.as_const(EvalContext(self.environment))
                    constant = nodes.Const.from_untrusted(value).set_lineno(node.lineno)
                    constant._analysis_dependencies = expression_dependencies(node)
                    return constant
                except (nodes.Impossible, ArithmeticError, TypeError, ValueError):
                    pass
        return node


def normalize_expression(
    node: nodes.Expr, bindings: Mapping[str, nodes.Expr], environment: Environment,
) -> nodes.Expr:
    _check_size(node)
    result = NormalizeExpression(environment, bindings).visit(deepcopy(node))
    _check_size(result)
    return result


def emitted_expression(node: nodes.Expr) -> nodes.Expr:
    """Represent finalization inside a captured block/macro without executing it."""
    return nodes.Filter(node, EMIT_FILTER, [], [], None, None)
