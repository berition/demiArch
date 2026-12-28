#!/usr/bin/env python3
"""Undefined-name regression check for the GTK3 Python apps (demiArch #575).

Commit c6d5d9f added `with dg.preserve_scroll(...)` inside render() of the
Network, Bluetooth, and Sound panels, where demiarch_gtk is only stored as
self.dg. The resulting NameError left those panels blank.

This test:
- runs a stdlib AST undefined-name checker over core/desktops/shared/hypr/*.py
  and fails on any name that is read but never bound in its scope, an enclosing
  scope, the module, or builtins;
- checks the checker itself on small snippets covering scopes, comprehensions,
  lambdas, classes, global/nonlocal, except-as, imports, walrus, and match;
- confirms the checker reports `dg` in the three panel render() methods when
  the bare `dg.` reference is put back;
- renders the Network, Bluetooth, and Sound panels under Xvfb with mocked state
  and checks that render() fills the list instead of raising NameError.

  xvfb-run -a python3 core/tests/test-python-undefined-names-575.py
"""
import ast
import builtins
import glob
import importlib.util
import os
import sys
import time
import unittest

sys.dont_write_bytecode = True

HERE = os.path.dirname(os.path.realpath(__file__))
HYPR = os.path.join(os.path.dirname(HERE), "desktops", "shared", "hypr")

BUILTINS = set(dir(builtins)) | {
    "__name__", "__file__", "__doc__", "__package__", "__spec__",
    "__loader__", "__builtins__", "__path__", "__annotations__",
}
COMPS = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
FUNCS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)


class _Scope:
    def __init__(self, kind, parent, node):
        self.kind = kind  # module, function, class, comprehension
        self.parent = parent
        self.node = node
        self.bound = set()
        self.declared_global = set()
        self.declared_nonlocal = set()
        self.loads = []  # (name, lineno)
        self.children = []


def _target_names(target, out):
    if isinstance(target, ast.Name):
        out.add(target.id)
    elif isinstance(target, (ast.Tuple, ast.List)):
        for elt in target.elts:
            _target_names(elt, out)
    elif isinstance(target, ast.Starred):
        _target_names(target.value, out)


def _pattern_names(pattern, out):
    for node in ast.walk(pattern):
        if isinstance(node, ast.MatchAs) and node.name:
            out.add(node.name)
        elif isinstance(node, ast.MatchStar) and node.name:
            out.add(node.name)
        elif isinstance(node, ast.MatchMapping) and node.rest:
            out.add(node.rest)


class _Collector:
    """Build a scope tree and record every name load and binding."""

    def build(self, tree):
        module = _Scope("module", None, tree)
        self.module = module
        for stmt in tree.body:
            self.stmt(stmt, module)
        return module

    # -- helpers -----------------------------------------------------------
    def enclosing_binding_scope(self, scope):
        # Walrus targets and comprehension bodies bind in the nearest real scope.
        while scope.kind == "comprehension":
            scope = scope.parent
        return scope

    def bind(self, scope, name):
        target = self.enclosing_binding_scope(scope)
        if name in target.declared_global:
            self.module.bound.add(name)
        else:
            target.bound.add(name)

    def load(self, scope, name, lineno):
        scope.loads.append((name, lineno))

    def annotation(self, node, scope):
        if node is not None and not self.future_annotations:
            self.expr(node, scope)

    # -- statements --------------------------------------------------------
    future_annotations = False

    def block(self, stmts, scope):
        for stmt in stmts:
            self.stmt(stmt, scope)

    def stmt(self, node, scope):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for dec in node.decorator_list:
                self.expr(dec, scope)
            self.arguments(node.args, scope, bind_defaults=True)
            self.annotation(node.returns, scope)
            self.bind(scope, node.name)
            inner = _Scope("function", scope, node)
            scope.children.append(inner)
            self.arguments(node.args, inner, bind_defaults=False)
            self.block(node.body, inner)
        elif isinstance(node, ast.ClassDef):
            for dec in node.decorator_list:
                self.expr(dec, scope)
            for base in node.bases:
                self.expr(base, scope)
            for kw in node.keywords:
                self.expr(kw.value, scope)
            self.bind(scope, node.name)
            inner = _Scope("class", scope, node)
            scope.children.append(inner)
            self.block(node.body, inner)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                self.bind(scope, (alias.asname or alias.name).split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            if node.module == "__future__" and any(a.name == "annotations" for a in node.names):
                self.future_annotations = True
            for alias in node.names:
                if alias.name == "*":
                    # Star imports make static resolution impossible; mark the module.
                    self.module.bound.add("*")
                else:
                    self.bind(scope, alias.asname or alias.name)
        elif isinstance(node, ast.Global):
            target = self.enclosing_binding_scope(scope)
            target.declared_global.update(node.names)
        elif isinstance(node, ast.Nonlocal):
            self.enclosing_binding_scope(scope).declared_nonlocal.update(node.names)
        elif isinstance(node, ast.Assign):
            self.expr(node.value, scope)
            for target in node.targets:
                self.assign_target(target, scope)
        elif isinstance(node, ast.AnnAssign):
            if node.value is not None:
                self.expr(node.value, scope)
            self.annotation(node.annotation, scope)
            if isinstance(node.target, ast.Name) and (node.value is not None or scope.kind != "class"
                                                      or True):
                # Annotation-only names still declare the name for readers in that scope.
                self.assign_target(node.target, scope)
            elif not isinstance(node.target, ast.Name):
                self.assign_target(node.target, scope)
        elif isinstance(node, ast.AugAssign):
            self.expr(node.value, scope)
            if isinstance(node.target, ast.Name):
                self.load(scope, node.target.id, node.lineno)
            self.assign_target(node.target, scope)
        elif isinstance(node, (ast.For, ast.AsyncFor)):
            self.expr(node.iter, scope)
            self.assign_target(node.target, scope)
            self.block(node.body, scope)
            self.block(node.orelse, scope)
        elif isinstance(node, ast.While):
            self.expr(node.test, scope)
            self.block(node.body, scope)
            self.block(node.orelse, scope)
        elif isinstance(node, ast.If):
            self.expr(node.test, scope)
            self.block(node.body, scope)
            self.block(node.orelse, scope)
        elif isinstance(node, (ast.With, ast.AsyncWith)):
            for item in node.items:
                self.expr(item.context_expr, scope)
                if item.optional_vars is not None:
                    self.assign_target(item.optional_vars, scope)
            self.block(node.body, scope)
        elif isinstance(node, ast.Try) or isinstance(node, getattr(ast, "TryStar", ())):
            self.block(node.body, scope)
            for handler in node.handlers:
                if handler.type is not None:
                    self.expr(handler.type, scope)
                if handler.name:
                    self.bind(scope, handler.name)
                self.block(handler.body, scope)
            self.block(node.orelse, scope)
            self.block(node.finalbody, scope)
        elif isinstance(node, ast.Match):
            self.expr(node.subject, scope)
            for case in node.cases:
                names = set()
                _pattern_names(case.pattern, names)
                for name in names:
                    self.bind(scope, name)
                self.pattern_loads(case.pattern, scope)
                if case.guard is not None:
                    self.expr(case.guard, scope)
                self.block(case.body, scope)
        elif isinstance(node, ast.Delete):
            for target in node.targets:
                self.assign_target(target, scope, bind=False)
        elif isinstance(node, ast.Expr):
            self.expr(node.value, scope)
        elif isinstance(node, ast.Return):
            if node.value is not None:
                self.expr(node.value, scope)
        elif isinstance(node, ast.Raise):
            if node.exc is not None:
                self.expr(node.exc, scope)
            if node.cause is not None:
                self.expr(node.cause, scope)
        elif isinstance(node, ast.Assert):
            self.expr(node.test, scope)
            if node.msg is not None:
                self.expr(node.msg, scope)
        elif isinstance(node, (ast.Break, ast.Continue, ast.Pass)):
            pass
        else:
            # Anything else (e.g. type aliases in 3.12+) is walked generically.
            for child in ast.iter_child_nodes(node):
                if isinstance(child, ast.stmt):
                    self.stmt(child, scope)
                elif isinstance(child, ast.expr):
                    self.expr(child, scope)

    def assign_target(self, target, scope, bind=True):
        if isinstance(target, ast.Name):
            if bind:
                self.bind(scope, target.id)
        elif isinstance(target, (ast.Tuple, ast.List)):
            for elt in target.elts:
                self.assign_target(elt, scope, bind)
        elif isinstance(target, ast.Starred):
            self.assign_target(target.value, scope, bind)
        elif isinstance(target, ast.Attribute):
            self.expr(target.value, scope)
        elif isinstance(target, ast.Subscript):
            self.expr(target.value, scope)
            self.expr(target.slice, scope)

    def arguments(self, args, scope, bind_defaults):
        every = list(args.posonlyargs) + list(args.args) + list(args.kwonlyargs)
        if args.vararg:
            every.append(args.vararg)
        if args.kwarg:
            every.append(args.kwarg)
        if bind_defaults:
            for default in list(args.defaults) + [d for d in args.kw_defaults if d is not None]:
                self.expr(default, scope)
            for arg in every:
                self.annotation(arg.annotation, scope)
        else:
            for arg in every:
                scope.bound.add(arg.arg)

    def pattern_loads(self, pattern, scope):
        # Value patterns (Color.RED, point.x) and class names are loads.
        for node in ast.walk(pattern):
            if isinstance(node, ast.MatchValue):
                self.expr(node.value, scope)
            elif isinstance(node, ast.MatchClass):
                self.expr(node.cls, scope)

    # -- expressions -------------------------------------------------------
    def expr(self, node, scope):
        if isinstance(node, ast.Name):
            if isinstance(node.ctx, ast.Load):
                self.load(scope, node.id, node.lineno)
            else:
                self.bind(scope, node.id)
        elif isinstance(node, ast.Lambda):
            self.arguments(node.args, scope, bind_defaults=True)
            inner = _Scope("function", scope, node)
            scope.children.append(inner)
            self.arguments(node.args, inner, bind_defaults=False)
            self.expr(node.body, inner)
        elif isinstance(node, COMPS):
            inner = _Scope("comprehension", scope, node)
            scope.children.append(inner)
            first = True
            for gen in node.generators:
                if first:
                    self.expr(gen.iter, scope)  # outermost iterable runs in the enclosing scope
                    first = False
                else:
                    self.expr(gen.iter, inner)
                targets = set()
                _target_names(gen.target, targets)
                inner.bound.update(targets)
                self.assign_target(gen.target, inner, bind=False)
                for cond in gen.ifs:
                    self.expr(cond, inner)
            if isinstance(node, ast.DictComp):
                self.expr(node.key, inner)
                self.expr(node.value, inner)
            else:
                self.expr(node.elt, inner)
        elif isinstance(node, ast.NamedExpr):
            self.expr(node.value, scope)
            target_scope = self.enclosing_binding_scope(scope)
            if isinstance(scope, _Scope) and scope.kind == "comprehension":
                # A walrus in a comprehension binds in the containing function/module,
                # and is visible inside the comprehension as a free variable.
                if node.target.id in target_scope.declared_global:
                    self.module.bound.add(node.target.id)
                else:
                    target_scope.bound.add(node.target.id)
                scope.loads.append(("\0walrus:" + node.target.id, node.lineno))
            else:
                self.bind(scope, node.target.id)
        elif isinstance(node, ast.IfExp):
            self.expr(node.test, scope)
            self.expr(node.body, scope)
            self.expr(node.orelse, scope)
        else:
            for child in ast.iter_child_nodes(node):
                if isinstance(child, ast.expr):
                    self.expr(child, scope)
                elif isinstance(child, (ast.comprehension,)):
                    pass
                else:
                    for grand in ast.walk(child):
                        if isinstance(grand, ast.expr) and grand is not child:
                            pass
                    if isinstance(child, ast.arguments):
                        pass


def _resolves(scope, name):
    """True when name is bound in scope or somewhere it can be looked up."""
    current = scope
    first = True
    while current is not None:
        if name in current.declared_global and current.kind != "module":
            return name in current_module_bound(scope) or name in BUILTINS
        if current.kind == "class" and not first:
            # Nested functions and classes cannot see a class body's names,
            # but a class nested directly in a class body can see the outer class? No.
            current = current.parent
            continue
        if name in current.bound and name not in current.declared_nonlocal:
            return True
        first = False
        current = current.parent
    return name in BUILTINS


def current_module_bound(scope):
    while scope.parent is not None:
        scope = scope.parent
    return scope.bound


def undefined_names(source, filename="<string>"):
    tree = ast.parse(source, filename)
    collector = _Collector()
    collector.future_annotations = False
    module = collector.build(tree)
    if "*" in module.bound:
        return []
    found = []

    def visit(scope):
        walrus = set()
        for name, _lineno in scope.loads:
            if name.startswith("\0walrus:"):
                walrus.add(name[len("\0walrus:"):])
        for name, lineno in scope.loads:
            if name.startswith("\0walrus:"):
                continue
            if name in scope.declared_global and scope.kind != "module":
                if name not in module.bound and name not in BUILTINS:
                    found.append((filename, lineno, name, scope))
                continue
            if _resolves(scope, name):
                continue
            # Walrus bound in an enclosing scope is recorded there already.
            found.append((filename, lineno, name, scope))
        for child in scope.children:
            visit(child)

    visit(module)
    return [(f, line, name, _scope_name(scope)) for f, line, name, scope in found]


def _scope_name(scope):
    node = scope.node
    return getattr(node, "name", scope.kind)


def scan_file(path):
    with open(path, encoding="utf-8") as fh:
        return undefined_names(fh.read(), os.path.basename(path))


class UndefinedNameCheckerTests(unittest.TestCase):
    def names(self, source):
        return sorted(name for _f, _l, name, _s in undefined_names(source))

    def test_snippets_have_no_false_positives(self):
        clean = [
            "import os\nprint(os.getcwd())\n",
            "from os import path as p\nprint(p)\n",
            "x = 1\ndef f():\n    return x\n",
            "def f(a, b=1, *c, d=2, **e):\n    return a, b, c, d, e\n",
            "def f():\n    y = 1\n    def g():\n        return y\n    return g\n",
            "def f():\n    y = 1\n    def g():\n        nonlocal y\n        y = 2\n    g()\n",
            "z = 0\ndef f():\n    global z\n    z = 1\n    return z\n",
            "class A:\n    x = 1\n    y = x + 1\n    def m(self):\n        return self.y\n",
            "vals = [i * 2 for i in range(3)]\nprint(vals)\n",
            "vals = [j for row in [[1]] for j in row]\n",
            "d = {k: v for k, v in [(1, 2)]}\ns = {q for q in [1]}\ng = (w for w in [1])\n",
            "f = lambda a, b=2: a + b\n",
            "try:\n    pass\nexcept ValueError as err:\n    print(err)\n",
            "if (n := 3) > 1:\n    print(n)\n",
            "print([y for x in [1] if (y := x)])\nprint(y)\n",
            "def f(v):\n    match v:\n        case [a, *rest]:\n            return a, rest\n        case {'k': b, **others}:\n            return b, others\n        case int() as c if c > 1:\n            return c\n        case _:\n            return None\n",
            "with open('x') as fh:\n    print(fh)\n",
            "print(__file__, __name__)\n",
            "a, (b, *c) = 1, (2, 3, 4)\nprint(a, b, c)\n",
            "total = 0\nfor total in range(3):\n    pass\nprint(total)\n",
        ]
        for source in clean:
            with self.subTest(source=source):
                self.assertEqual(self.names(source), [])

    def test_snippets_report_undefined_names(self):
        bad = {
            "def f():\n    return missing\n": ["missing"],
            "class A:\n    dg = 1\n    def m(self):\n        return dg\n": ["dg"],
            "def f(dg):\n    pass\ndef g():\n    return dg\n": ["dg"],
            "print([q for q in items])\n": ["items"],
            "print(later)\nlater = 1\n": [],  # bound at module level; order is not checked
            "try:\n    pass\nexcept OSError:\n    print(handler_missing)\n": ["handler_missing"],
            "f = lambda: unbound_lambda\n": ["unbound_lambda"],
            "def f():\n    global nowhere\n    return nowhere\n": ["nowhere"],
        }
        for source, expected in bad.items():
            with self.subTest(source=source):
                self.assertEqual(self.names(source), expected)

    def test_hypr_python_files_have_no_undefined_names(self):
        files = sorted(glob.glob(os.path.join(HYPR, "*.py")))
        self.assertGreater(len(files), 10)
        problems = []
        for path in files:
            problems.extend(scan_file(path))
        self.assertEqual(
            [],
            [(f, line, name, scope) for f, line, name, scope in problems],
            "undefined names in core/desktops/shared/hypr",
        )

    def test_checker_catches_bare_dg_in_panel_render(self):
        for filename in ("network-manager.py", "bluetooth.py", "sound.py"):
            path = os.path.join(HYPR, filename)
            with open(path, encoding="utf-8") as fh:
                source = fh.read()
            fixed = "self.dg.preserve_scroll(self.dg.scrolled_ancestor(self.body))"
            self.assertIn(fixed, source, filename)
            reverted = source.replace(fixed, "dg.preserve_scroll(dg.scrolled_ancestor(self.body))")
            hits = [name for _f, _l, name, scope in undefined_names(reverted, filename)
                    if scope == "render"]
            self.assertEqual(hits, ["dg", "dg"], filename)


def load(name):
    spec = importlib.util.spec_from_file_location(
        name.replace("-", "_"), os.path.join(HYPR, name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def pump(GLib, seconds=0.4):
    end = time.monotonic() + seconds
    context = GLib.MainContext.default()
    while time.monotonic() < end:
        while context.pending():
            context.iteration(False)
        time.sleep(0.005)


def labels(widget, Gtk):
    found = []
    if isinstance(widget, Gtk.Label):
        found.append(widget.get_text())
    if isinstance(widget, Gtk.Container):
        for child in widget.get_children():
            found.extend(labels(child, Gtk))
    return found


SOUND_STATE = {
    "available": True,
    "error": "",
    "sinks": [{"name": "alsa_output.pci", "description": "Speakers", "mute": False,
               "volume": 40, "default": True, "index": 1}],
    "sources": [{"name": "alsa_input.pci", "description": "Microphone", "mute": False,
                 "volume": 30, "default": True, "index": 2}],
    "streams": [],
}
BT_STATE = {
    "available": True,
    "error": "",
    "adapter": {"name": "Adapter", "address": "00:00:00:00:00:00", "powered": True},
    "devices": [{"name": "Headphones", "address": "11:22:33:44:55:66", "paired": True,
                 "connected": True, "trusted": True, "icon": "audio-headset"}],
}
NM_STATE = {
    "nm_available": True,
    "error": "",
    "wifi_enabled": True,
    "has_wifi": True,
    "active_connections": [],
    "wifi_networks": [],
    "vpn_profiles": [],
    "saved_profiles": [],
}


class PanelRenderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import gi
        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        from gi.repository import Gdk, GLib, Gtk
        if not Gtk.init_check()[0]:
            raise unittest.SkipTest("no display")
        sys.path.insert(0, HYPR)
        import demiarch_gtk as dg
        dg.init(dg.PANEL_CLASS)
        cls.Gtk, cls.Gdk, cls.GLib, cls.dg = Gtk, Gdk, GLib, dg

    def tearDown(self):
        for win in list(self.Gtk.Window.list_toplevels()):
            win.destroy()
        pump(self.GLib, 0.05)

    def render_panel(self, module_name, cls_name, args, state, collect_name="collect_state"):
        module = load(module_name)
        # Keep background refreshes from touching the real audio, Bluetooth, or NM tools.
        setattr(module, collect_name, lambda *a, **k: state)
        cls = getattr(module, cls_name)
        app = cls(*args, anchor="southeast")
        app.win.show_all()
        pump(self.GLib, 0.6)
        app.render(state)
        pump(self.GLib, 0.2)
        children = app.body.get_children()
        self.assertGreater(len(children), 0, module_name + ": render() left the list empty")
        text = " ".join(labels(app.body, self.Gtk))
        self.assertNotIn("Refreshing", text)
        return app, text

    def test_sound_render(self):
        _app, text = self.render_panel(
            "sound", "SoundWindow", (self.dg, self.Gtk, self.Gdk), SOUND_STATE)
        self.assertIn("Speakers", text)

    def test_bluetooth_render(self):
        _app, text = self.render_panel(
            "bluetooth", "BluetoothWindow", (self.dg, self.Gtk, self.GLib), BT_STATE)
        self.assertIn("Headphones", text)

    def test_network_render(self):
        _app, text = self.render_panel(
            "network-manager", "NetworkManagerWindow",
            (self.dg, self.Gtk, self.Gdk, self.GLib), NM_STATE)
        self.assertIn("Active Connections", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
