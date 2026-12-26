"""Evaluate a small, data-only Boolean expression language for DAG routing."""
import ast
import json
import math
import operator


_MISSING = object()
_ROOTS = {'outputs', 'trigger'}
_LITERALS = {'true': True, 'false': False, 'null': None}
_COMPARISONS = {
    ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt,
    ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge,
}


def _path(node):
    parts = []
    while isinstance(node, (ast.Attribute, ast.Subscript)):
        if isinstance(node, ast.Attribute):
            key = node.attr
        elif isinstance(node.slice, ast.Constant) and type(node.slice.value) is str:
            key = node.slice.value
        else:
            raise ValueError('Branch paths use names or literal string keys.')
        if not key or key.startswith('_') or len(key) > 100:
            raise ValueError('Invalid branch path key.')
        parts.append(key)
        node = node.value
    if not isinstance(node, ast.Name) or node.id not in _ROOTS or not parts:
        raise ValueError('Branch data must come from outputs or trigger.')
    return (node.id, *reversed(parts))


def _scalar(value):
    return value is None or type(value) in (str, bool, int) or type(value) is float and math.isfinite(value)


def _literal(node):
    if isinstance(node, ast.Constant) and _scalar(node.value):
        return node.value
    if isinstance(node, ast.Name) and node.id in _LITERALS:
        return _LITERALS[node.id]
    if (isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub) and isinstance(node.operand, ast.Constant)
            and type(node.operand.value) in (int, float) and _scalar(node.operand.value)):
        return -node.operand.value
    return _MISSING


def _check(node, predecessors):
    if _literal(node) is not _MISSING:
        return
    if isinstance(node, (ast.Attribute, ast.Subscript)):
        root, first, *_ = _path(node)
        if root == 'outputs' and first not in predecessors:
            raise ValueError('Branch conditions may only read outputs from dependency ancestors.')
        return
    if isinstance(node, ast.BoolOp) and isinstance(node.op, (ast.And, ast.Or)):
        for value in node.values:
            _check(value, predecessors)
        return
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        _check(node.operand, predecessors)
        return
    if isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in _COMPARISONS:
        _check(node.left, predecessors)
        _check(node.comparators[0], predecessors)
        return
    raise ValueError('Unsupported branch condition. Use data paths, literals, comparisons and Boolean operators.')


def compile_condition(expression, predecessors):
    if not isinstance(expression, str) or not expression.strip() or len(expression) > 512:
        raise ValueError('Branch conditions must be nonempty strings up to 512 characters.')
    try:
        tree = ast.parse(expression.strip(), mode='eval')
    except (SyntaxError, ValueError, RecursionError):
        raise ValueError('Invalid branch condition syntax.') from None
    if sum(1 for _ in ast.walk(tree)) > 96:
        raise ValueError('Branch condition is too complex.')
    _check(tree.body, predecessors)
    return tree.body


def _truth(value):
    return value if type(value) is bool else _MISSING


def _compare(kind, left, right):
    if not _scalar(left) or not _scalar(right):
        return _MISSING
    numeric = type(left) in (int, float) and type(right) in (int, float)
    comparable = type(left) is type(right) or numeric
    if kind in (ast.Eq, ast.NotEq):
        equal = comparable and left == right
        return equal if kind is ast.Eq else not equal
    if numeric or type(left) is str and type(right) is str:
        return _COMPARISONS[kind](left, right)
    return _MISSING


def _evaluate(node, context):
    literal = _literal(node)
    if literal is not _MISSING:
        return literal
    if isinstance(node, (ast.Attribute, ast.Subscript)):
        root, key, *parts = _path(node)
        value = context[root].get(key, _MISSING)
        if root == 'outputs' and parts:
            value = _output(value)
        for part in parts:
            value = value.get(part, _MISSING) if isinstance(value, dict) else _MISSING
        return value
    if isinstance(node, ast.BoolOp):
        target = isinstance(node.op, ast.Or)
        unknown = False
        for expression in node.values:
            value = _truth(_evaluate(expression, context))
            if value is target:
                return target
            unknown |= value is _MISSING
        return _MISSING if unknown else not target
    if isinstance(node, ast.UnaryOp):
        value = _truth(_evaluate(node.operand, context))
        return _MISSING if value is _MISSING else not value
    return _compare(type(node.ops[0]), _evaluate(node.left, context), _evaluate(node.comparators[0], context))


def _output(value):
    if not isinstance(value, str) or len(value) > 64_000:
        return value
    try:
        parsed = json.loads(value)
        return parsed if isinstance(parsed, dict) else value
    except (ValueError, RecursionError):
        return value


def matches(tree, trigger, outputs):
    return _evaluate(tree, {'trigger': trigger if isinstance(trigger, dict) else {}, 'outputs': outputs}) is True
