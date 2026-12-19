"""A closed interpreter for frame drawing. Python supplies only the syntax tree."""
from __future__ import annotations

import ast
import math
import operator


LANGUAGE = """用受限 Python 写 def draw(t):，t 从 0 到 1，每帧从头计算。除可选的 import math 外，顶层只放常量赋值和函数定义。辅助函数用普通参数，可有默认值。画布和自定义函数可用命名参数，内建函数优先按位置传参。先用 x,y = point 解包，再传 x,y，不写 *point 或 **kwargs。
支持数值、布尔、None、字符串、列表、元组、索引、切片、解包赋值、+= 等增量赋值、算术、比较、in、is None、and/or/not、条件表达式、if/elif/else、for/break/continue、单层列表推导式和 return。动作核验用 check(布尔条件,"说明")，assert 不计入核验。
点集用列表推导式或先写 pts = []，再用 pts += [(x,y)] 追加一点。列表仅与列表相加。按深度比较决定绘制顺序，逆序用 pts[::-1]。
内建 range（参数须为整数）、min max abs int float len round pow zip enumerate、lerp(a,b,t)、clamp(x,lo=0,hi=1)、smoothstep(t) 或 smoothstep(edge0,edge1,t)。
数学名可直接用或加 math. 前缀。支持 pi tau e sin cos tan asin acos atan atan2 hypot sqrt radians degrees floor ceil fabs exp log log10 tanh fmod pow。
禁止其他导入、属性和方法、字典、lambda、f-string、while、按索引修改和外部状态。列表最多 2048 项，画布另有点数上限。每帧最多 8192 次循环、4096 次画布调用。曲线优先用贝塞尔，采点用列表推导，避免数千次嵌套采样。数值在 ±1e12 内。源码不超过 32000 字，优先复用短函数。"""

_ITEMS = 2048
_ARGS = 32
_NUMBER = 10**12
_CONSTANTS = {"pi": math.pi, "tau": math.tau, "e": math.e}
_MATH = {
    "sin": math.sin, "cos": math.cos, "tan": math.tan, "asin": math.asin,
    "acos": math.acos, "atan": math.atan, "atan2": math.atan2, "hypot": math.hypot,
    "sqrt": math.sqrt, "radians": math.radians, "degrees": math.degrees,
    "floor": math.floor, "ceil": math.ceil, "fabs": math.fabs, "exp": math.exp,
    "log": math.log, "log10": math.log10, "tanh": math.tanh, "fmod": math.fmod,
}


def _clamp(x, lo=0, hi=1):
    return max(lo, min(x, hi))


def _lerp(a, b, t):
    if type(t) not in (int, float):
        raise ValueError("lerp requires a numeric fraction")
    return a + (b - a) * t


def _smoothstep(*args):
    if len(args) == 1:
        x = _clamp(args[0])
    elif len(args) == 3:
        start, end, t = args
        if start == end:
            raise ValueError("smoothstep 的两个边界值必须不同")
        x = _clamp((t - start) / (end - start))
    else:
        raise ValueError("请用 smoothstep(t) 或 smoothstep(edge0,edge1,t)")
    return x * x * (3 - 2 * x)


def _power(a, b):
    if abs(b) > 64:
        raise ValueError("power exponent exceeds 64")
    if a < 0 and b != int(b):
        raise ValueError("负数的非整数次幂超出实数范围。检查输入范围和浮点舍入。")
    return a ** b


def _round(x, ndigits=None):
    if ndigits is not None and abs(ndigits) > 64:
        raise ValueError("round precision exceeds 64")
    return round(x, ndigits)


def _range(*args):
    items = range(*args)
    if len(items) > _ITEMS:
        raise ValueError("range exceeds 2048 items")
    return tuple(items)


_BUILTINS = {
    **_MATH, "range": _range, "min": min, "max": max, "abs": abs, "int": int,
    "float": float, "len": len, "round": _round, "pow": _power,
    "zip": lambda *args: tuple(zip(*args)),
    "enumerate": lambda seq, start=0: tuple(enumerate(seq, start)),
    "lerp": _lerp, "clamp": _clamp, "smoothstep": _smoothstep,
}
_BINARY = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
    ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod,
    ast.Pow: _power,
}
_UNARY = {ast.USub: operator.neg, ast.UAdd: operator.pos, ast.Not: operator.not_}
_COMPARE = {
    ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge,
    ast.Eq: operator.eq, ast.NotEq: operator.ne,
    ast.Is: operator.is_, ast.IsNot: operator.is_not,
    ast.In: lambda a, b: a in b, ast.NotIn: lambda a, b: a not in b,
}
_NODES = {
    ast.Module, ast.Import, ast.alias, ast.FunctionDef, ast.arguments, ast.arg,
    ast.Assign, ast.AugAssign, ast.Return, ast.If, ast.For, ast.Assert, ast.Expr, ast.Pass,
    ast.Break, ast.Continue,
    ast.Name, ast.Load, ast.Store, ast.Constant, ast.Tuple, ast.List, ast.Subscript,
    ast.Slice, ast.ListComp, ast.comprehension, ast.BinOp, ast.UnaryOp, ast.BoolOp,
    ast.And, ast.Or, ast.Compare, ast.IfExp, ast.Call, ast.keyword, ast.Attribute,
    *_BINARY, *_UNARY, *_COMPARE,
}

_SYNTAX_HINTS = {
    ast.Starred: "不支持 * 解包参数。先写 x,y = point，再传 x,y",
    ast.GeneratorExp: "请用列表推导式，例如 min([x for x,y in pts])",
    ast.JoinedStr: "不支持 f-string。颜色用 rgb(r,g,b,a)，核验说明用普通字符串",
    ast.Lambda: "请把 lambda 改成顶层辅助函数，直接调用",
}
_ORDER_HINT = "不支持 sorted 或 .sort。请比较深度后按顺序绘制，逆序用 pts[::-1]"


def _name(name):
    if type(name) is not str or len(name) > 128 or not name.isidentifier() or name.startswith("__"):
        raise ValueError("invalid or private name")
    return name


def _scalar(value):
    kind = type(value)
    if kind is int or kind is float:
        if not -_NUMBER <= value <= _NUMBER:
            raise ValueError("number must be finite and within ±1e12")
    elif kind is str:
        if len(value) > 1024:
            raise ValueError("string exceeds 1024 characters")
    elif value is not None and kind is not bool:
        raise ValueError("unsupported value")
    return value


def _target(node):
    if isinstance(node, (ast.Tuple, ast.List)):
        for item in node.elts:
            _target(item)
    elif not isinstance(node, ast.Name):
        raise ValueError("assign only to variable names")


class Program:
    """Parse and validate every branch once. Frames share no mutable program state."""

    def __init__(self, source: str, allowed: set[str]):
        self.line = 1
        try:
            if type(source) is not str or len(source) > 32000:
                raise ValueError("expected source text up to 32000 characters")
            if type(allowed) not in (set, frozenset) or len(allowed) > 256:
                raise ValueError("expected a set of drawing function names")
            self.allowed = frozenset(_name(name) for name in allowed)
            self.tree = ast.parse(source)
            self.defs = {}
            for node in self.tree.body:
                self.line = node.lineno
                if isinstance(node, ast.FunctionDef):
                    name = _name(node.name)
                    if name in self.defs or name in _BUILTINS or name in self.allowed:
                        raise ValueError(f"duplicate or reserved function {name}")
                    self.defs[name] = node
                elif isinstance(node, ast.Import):
                    if len(node.names) != 1 or node.names[0].name != "math" or node.names[0].asname:
                        raise ValueError("only import math is allowed")
                elif not isinstance(node, ast.Assign):
                    raise ValueError("only assignments, import math and def at module level")
            self.line = self.defs["draw"].lineno if "draw" in self.defs else 1
            if "draw" not in self.defs or len(self.defs["draw"].args.args) > 1:
                raise ValueError("expected def draw(t) or def draw()")
            self._check()
        except SyntaxError as exc:
            raise ValueError(f"line {exc.lineno or 1}: {exc.msg}") from None
        except Exception as exc:
            raise ValueError(f"line {self.line}: {exc}") from None

    def _check(self):
        top = set(self.tree.body)
        math_calls = set()
        pending = [(self.tree, 0, False, 1)]
        count = 0
        while pending:
            node, depth, in_loop, self.line = pending.pop()
            if isinstance(node, (ast.expr, ast.stmt, ast.keyword, ast.arg, ast.alias)):
                self.line = node.lineno
            count += 1
            if count > 6000 or depth > 48:
                raise ValueError("语法树最多 6000 个节点、48 层。请用顶层函数或 for 循环复用重复代码")
            if type(node) not in _NODES:
                raise ValueError(_SYNTAX_HINTS.get(type(node), f"unsupported syntax {type(node).__name__}"))
            if isinstance(node, (ast.Break, ast.Continue)) and not in_loop:
                raise ValueError("break and continue require a loop")
            if isinstance(node, (ast.Import, ast.FunctionDef)) and node not in top:
                raise ValueError("imports and functions must be at module level")
            if isinstance(node, ast.FunctionDef):
                args = node.args
                if (node.decorator_list or node.returns or node.type_params or args.posonlyargs
                        or args.kwonlyargs or args.vararg or args.kwarg or len(args.args) > _ARGS):
                    raise ValueError("expected simple positional parameters")
                if len({_name(a.arg) for a in args.args if not a.annotation}) != len(args.args):
                    raise ValueError("duplicate or annotated parameter")
            elif isinstance(node, ast.Name):
                if node.id == "math":
                    raise ValueError("math is only a prefix")
                _name(node.id)
            elif isinstance(node, ast.Constant):
                _scalar(node.value)
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    _target(target)
            elif isinstance(node, (ast.For, ast.comprehension)):
                _target(node.target)
            elif isinstance(node, ast.AugAssign) and not isinstance(node.target, ast.Name):
                raise ValueError("augmented assignment requires a name")
            elif isinstance(node, ast.ListComp):
                if len(node.generators) != 1 or node.generators[0].is_async:
                    raise ValueError("use one for per comprehension")
            elif isinstance(node, ast.Call):
                if len(node.args) + len(node.keywords) > _ARGS:
                    raise ValueError("too many arguments")
                if any(k.arg is None for k in node.keywords):
                    raise ValueError("不支持 **kwargs。请逐个写出参数名和值")
                if len({_name(k.arg) for k in node.keywords}) != len(node.keywords):
                    raise ValueError("duplicate keyword")
                fn = node.func
                if isinstance(fn, ast.Name):
                    if fn.id not in self.defs and fn.id not in self.allowed and fn.id not in _BUILTINS:
                        if fn.id == "sorted":
                            raise ValueError(_ORDER_HINT)
                        if fn.id in ("list", "tuple"):
                            raise ValueError(f"不支持 {fn.id}()，可用 [x for x in items] 构造列表")
                        raise ValueError(f"unknown function {fn.id}")
                elif isinstance(fn, ast.Attribute) and (fn.attr in _MATH or fn.attr == "pow"):
                    math_calls.add(fn)
                elif isinstance(fn, ast.Attribute) and fn.attr in ("append", "extend"):
                    raise ValueError(f"不支持 .{fn.attr}()。先写 pts = []，再用 pts += [(x,y)] 追加一点，"
                                     "用 pts += more_points 拼接两个列表")
                elif isinstance(fn, ast.Attribute) and fn.attr == "sort":
                    raise ValueError(_ORDER_HINT)
                else:
                    raise ValueError("only direct calls to known functions are allowed")
            elif isinstance(node, ast.Attribute):
                if not (isinstance(node.value, ast.Name) and node.value.id == "math"
                        and (node in math_calls or node.attr in _CONSTANTS)):
                    raise ValueError("only listed math names are allowed")
                continue  # math is a syntactic prefix, never an object in scope.
            loop_body = set(node.body) if isinstance(node, ast.For) else ()
            pending.extend((child, depth + 1, in_loop or child in loop_body, self.line)
                           for child in reversed(list(ast.iter_child_nodes(node))))

    def run(self, values: dict, functions: dict):
        frame = _Frame(self)
        try:
            return frame.run(values, functions)
        except Exception as exc:
            raise ValueError(f"line {frame.line}: {exc}") from None


_NEXT = object()
_BREAK = object()
_CONTINUE = object()


class _Frame:
    def __init__(self, program):
        self.program = program
        self.line = 1
        # Distinguish evaluating arithmetic in a curve from executing a long
        # sequence of statements. Both are bounded per frame.
        self.steps = 320_000
        self.statements = 40_000
        self.iterations = 8192
        self.units = 300_000
        self.calls = 4096
        self.depth = 0
        self.scope = dict(_CONSTANTS)
        self.defaults = {}

    def _copy(self, value, depth=0):
        # Count expanded trees, including shared descendants. Repeated doubling
        # must also pay for every leaf before comparison or crossing into a callback.
        self.units -= 1 + (len(value) if type(value) is str else 0)
        if self.units < 0 or depth > 12:
            raise ValueError("frame data budget or nesting limit exceeded")
        kind = type(value)
        if kind is list or kind is tuple:
            if len(value) > _ITEMS:
                raise ValueError("sequence exceeds 2048 items")
            return kind(self._copy(item, depth + 1) for item in value)
        return _scalar(value)

    def run(self, values, functions):
        if type(values) is not dict or type(functions) is not dict:
            raise ValueError("expected frame dictionaries")
        if len(values) > 256 or len(functions) > 256:
            raise ValueError("too many frame inputs")
        for name, value in values.items():
            self.scope[_name(name)] = self._copy(value)
        self.functions = {_name(k): v for k, v in functions.items()}
        draw = self.program.defs["draw"]
        self.line = draw.lineno
        t = self.scope.get("t")
        if (draw.args.args or "t" in values) and (type(t) not in (int, float) or not 0 <= t <= 1):
            raise ValueError("expected t between 0 and 1")
        for node in self.program.tree.body:
            self.line = node.lineno
            if isinstance(node, ast.FunctionDef):
                self.defaults[node.name] = [self._read(x, self.scope) for x in node.args.defaults]
            elif isinstance(node, ast.Assign):
                self._block([node], self.scope)
        self.line = draw.lineno
        return self._invoke(draw, [t] if draw.args.args else [], {})

    def _invoke(self, fn, args, kwargs):
        if self.depth >= 16:
            raise ValueError("function call depth exceeds 16")
        params = fn.args.args
        if len(args) > len(params):
            raise ValueError(f"too many arguments to {fn.name}")
        defaults = self.defaults[fn.name]
        env = {}
        for i, param in enumerate(params):
            name = param.arg
            if i < len(args):
                env[name] = args[i]
            elif name in kwargs:
                env[name] = kwargs.pop(name)
            elif i >= len(params) - len(defaults):
                env[name] = defaults[i - len(params)]
            else:
                raise ValueError(f"missing {name} in {fn.name}")
        if kwargs:
            raise ValueError(f"unexpected or duplicate argument to {fn.name}")
        self.depth += 1
        result = self._block(fn.body, env)
        self.depth -= 1
        return None if result is _NEXT else result

    def _step(self, cost=1):
        self.steps -= cost
        if self.steps < 0:
            raise ValueError("frame step budget exceeded，减少循环采样数，用贝塞尔代替密集采点")

    def _bind(self, target, value, env):
        self._step()
        if isinstance(target, ast.Name):
            env[target.id] = value
        else:
            if len(target.elts) != len(value):
                raise ValueError("unpacking length mismatch")
            for sub, item in zip(target.elts, value):
                self._bind(sub, item, env)

    def _loop(self, loop, env):
        line = self.line
        for item in self._read(loop.iter, env):
            self.line = line
            self.iterations -= 1
            if self.iterations < 0:
                raise ValueError("frame iteration budget exceeded")
            self._bind(loop.target, item, env)
            yield None

    def _block(self, body, env):
        for node in body:
            self.line = node.lineno
            self.statements -= 1
            if self.statements < 0:
                raise ValueError("frame statement step budget exceeded，减少重复语句和嵌套循环")
            self._step()
            if isinstance(node, ast.Assign):
                value = self._read(node.value, env)
                for target in node.targets:
                    self._bind(target, value, env)
            elif isinstance(node, ast.AugAssign):
                a = self._read(node.target, env)
                env[node.target.id] = self._binary(node.op, a, self._read(node.value, env))
            elif isinstance(node, ast.Expr):
                self._read(node.value, env)
            elif isinstance(node, ast.Return):
                return self._read(node.value, env) if node.value else None
            elif isinstance(node, ast.Assert):
                if not self._read(node.test, env):
                    msg = self._read(node.msg, env) if node.msg else None
                    raise ValueError(msg if type(msg) is str else "assertion failed")
            elif isinstance(node, ast.If):
                branch = node.body if self._read(node.test, env) else node.orelse
                result = self._block(branch, env)
                if result is not _NEXT:
                    return result
            elif isinstance(node, ast.Break):
                return _BREAK
            elif isinstance(node, ast.Continue):
                return _CONTINUE
            elif isinstance(node, ast.For):
                for _ in self._loop(node, env):
                    result = self._block(node.body, env)
                    if result is _BREAK:
                        break
                    if result is not _NEXT and result is not _CONTINUE:
                        return result
                else:
                    result = self._block(node.orelse, env)
                    if result is not _NEXT:
                        return result
        return _NEXT

    def _binary(self, op, a, b):
        if isinstance(op, ast.Add) and type(a) in (list, tuple, str):
            if type(a) is not type(b):
                raise ValueError("拼接时两侧须同为列表、元组或字符串。向列表追加点用 pts += [(x,y)]")
            if type(a) is list and len(b) == 1 and type(b[0]) is tuple and len(b[0]) == 2 and all(
                    type(v) in (int, float) for v in b[0]):
                # Appending one validated, immutable point copies the list of
                # references only. Count these allocations, not another deep
                # traversal of every preceding point on each iteration.
                if len(a) >= _ITEMS:
                    raise ValueError("sequence exceeds 2048 items")
                self.units -= 1 + len(a)
                if self.units < 0:
                    raise ValueError("frame data budget exceeded，请用列表推导式一次生成点集")
                return a + b
            return self._copy(a + b)
        if type(a) not in (int, float, bool) or type(b) not in (int, float, bool):
            raise ValueError("arithmetic requires numbers")
        return _scalar(_BINARY[type(op)](a, b))

    def _call(self, node, env):
        args = [self._read(x, env) for x in node.args]
        kwargs = {k.arg: self._read(k.value, env) for k in node.keywords}
        name = node.func.id if isinstance(node.func, ast.Name) else node.func.attr
        if name in self.program.defs:
            return self._invoke(self.program.defs[name], args, kwargs)
        if name in _BUILTINS:
            fn = _BUILTINS[name]
        else:
            self.calls -= 1
            if self.calls < 0:
                raise ValueError("frame drawing call budget exceeded")
            if name not in self.program.allowed or name not in self.functions:
                raise ValueError(f"missing drawing function {name}")
            fn = self.functions[name]
        args = self._copy(args)
        kwargs = {key: self._copy(value) for key, value in kwargs.items()}
        return self._copy(fn(*args, **kwargs))

    def _read(self, node, env):
        parent = self.line
        self.line = node.lineno
        self._step()
        result = self._expr(node, env)
        self.line = parent
        return result

    def _expr(self, node, env):
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name):
            if node.id in env:
                return env[node.id]
            if node.id not in self.scope:
                raise ValueError(f"unknown variable {node.id}")
            return self.scope[node.id]
        if isinstance(node, ast.Attribute):
            return _CONSTANTS[node.attr]
        if isinstance(node, (ast.List, ast.Tuple)):
            items = [self._read(x, env) for x in node.elts]
            return self._copy(items if isinstance(node, ast.List) else tuple(items))
        if isinstance(node, ast.ListComp):
            loop = node.generators[0]
            self._step(len(env))
            local = env.copy()
            return self._copy([self._read(node.elt, local) for _ in self._loop(loop, local)
                               if all(self._read(test, local) for test in loop.ifs)])
        if isinstance(node, ast.Subscript):
            seq = self._read(node.value, env)
            key = node.slice
            if isinstance(key, ast.Slice):
                part = slice(*(self._read(x, env) if x else None for x in (key.lower, key.upper, key.step)))
                return self._copy(seq[part])
            return seq[self._read(key, env)]
        if isinstance(node, ast.BinOp):
            return self._binary(node.op, self._read(node.left, env), self._read(node.right, env))
        if isinstance(node, ast.UnaryOp):
            return _scalar(_UNARY[type(node.op)](self._read(node.operand, env)))
        if isinstance(node, ast.IfExp):
            return self._read(node.body if self._read(node.test, env) else node.orelse, env)
        if isinstance(node, ast.BoolOp):
            for item in node.values:
                value = self._read(item, env)
                if bool(value) == isinstance(node.op, ast.Or):
                    return value
            return value
        if isinstance(node, ast.Compare):
            a = self._read(node.left, env)
            for op, right in zip(node.ops, node.comparators):
                b = self._read(right, env)
                if isinstance(op, (ast.Is, ast.IsNot)) and b is not None and type(b) is not bool:
                    raise ValueError("use is only with None, True or False")
                if not _COMPARE[type(op)](self._copy(a), self._copy(b)):
                    return False
                a = b
            return True
        if isinstance(node, ast.Call):
            return self._call(node, env)
        raise ValueError("unsupported expression")
