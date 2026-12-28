#!/usr/bin/env python3
"""Catch assignments to for-loop control variables in core/desktops/**/*.lua.

Lua 5.5 makes the control variables of both numeric and generic for loops implicitly
<const>, so assigning to one is a compile error ("attempt to assign to const variable").
Lua 5.4 accepts the same code, so a syntax check with luac on 5.4 does not catch it.
This scanner tokenizes Lua (comments and strings skipped, long brackets handled) and
reports every assignment whose left-hand side names a for-loop control variable that is
still in scope and not shadowed by an inner local, parameter or inner loop variable.

Usage: core/tests/test-lua55-for-loop-const.py
"""

import os
import sys
import unittest

TESTS_DIR = os.path.dirname(os.path.realpath(__file__))
DESKTOPS_DIR = os.path.normpath(os.path.join(TESTS_DIR, "..", "desktops"))

KEYWORDS = {
    "and", "break", "do", "else", "elseif", "end", "false", "for", "function", "goto",
    "if", "in", "local", "nil", "not", "or", "repeat", "return", "then", "true",
    "until", "while",
}

# Longest first so multi-character operators win.
SYMBOLS = [
    "...", "..", "==", "~=", "<=", ">=", "<<", ">>", "//", "::",
    "+", "-", "*", "/", "%", "^", "#", "&", "~", "|", "<", ">", "=",
    "(", ")", "{", "}", "[", "]", ";", ":", ",", ".",
]


class Token:
    __slots__ = ("kind", "value", "line")

    def __init__(self, kind, value, line):
        self.kind = kind  # "name", "keyword", "symbol", "string", "number"
        self.value = value
        self.line = line

    def is_(self, value):
        return self.kind in ("keyword", "symbol") and self.value == value

    def __repr__(self):
        return "Token(%s, %r, %d)" % (self.kind, self.value, self.line)


def _long_bracket_level(src, i):
    """If src[i:] starts a long bracket '[' '='*n '[', return n, else None."""
    if i >= len(src) or src[i] != "[":
        return None
    j = i + 1
    while j < len(src) and src[j] == "=":
        j += 1
    if j < len(src) and src[j] == "[":
        return j - i - 1
    return None


def _skip_long_bracket(src, i, level):
    """Skip a long bracket body starting at i (just after the opening). Return index after it."""
    close = "]" + "=" * level + "]"
    end = src.find(close, i)
    if end == -1:
        return len(src)
    return end + len(close)


def _is_name_start(c):
    return c.isalpha() or c == "_" or ord(c) >= 128


def _is_name_char(c):
    return c.isalnum() or c == "_" or ord(c) >= 128


def tokenize(src):
    tokens = []
    i = 0
    line = 1
    n = len(src)
    if src.startswith("#!"):
        j = src.find("\n")
        i = n if j == -1 else j
    while i < n:
        c = src[i]
        if c == "\n":
            line += 1
            i += 1
            continue
        if c in " \t\r\f\v":
            i += 1
            continue
        if src.startswith("--", i):
            level = _long_bracket_level(src, i + 2)
            if level is not None:
                start = i + 2 + level + 2
                end = _skip_long_bracket(src, start, level)
                line += src.count("\n", i, end)
                i = end
            else:
                j = src.find("\n", i)
                i = n if j == -1 else j
            continue
        level = _long_bracket_level(src, i)
        if level is not None:
            start = i + level + 2
            end = _skip_long_bracket(src, start, level)
            tokens.append(Token("string", src[start:end], line))
            line += src.count("\n", i, end)
            i = end
            continue
        if c in "'\"":
            j = i + 1
            while j < n and src[j] != c:
                if src[j] == "\\":
                    if j + 1 < n and src[j + 1] == "\n":
                        line += 1
                    j += 2
                    continue
                if src[j] == "\n":
                    break
                j += 1
            j = min(j + 1, n)
            tokens.append(Token("string", src[i:j], line))
            i = j
            continue
        if c.isdigit() or (c == "." and i + 1 < n and src[i + 1].isdigit()):
            j = i
            if src.startswith(("0x", "0X"), i):
                j += 2
                while j < n and (src[j] in "0123456789abcdefABCDEF." or src[j] in "pP"):
                    j += 1
                    if src[j - 1] in "pP" and j < n and src[j] in "+-":
                        j += 1
            else:
                while j < n and (src[j].isdigit() or src[j] == "."):
                    j += 1
                if j < n and src[j] in "eE":
                    j += 1
                    if j < n and src[j] in "+-":
                        j += 1
                while j < n and src[j].isdigit():
                    j += 1
            tokens.append(Token("number", src[i:j], line))
            i = j
            continue
        if _is_name_start(c):
            j = i + 1
            while j < n and _is_name_char(src[j]):
                j += 1
            word = src[i:j]
            tokens.append(Token("keyword" if word in KEYWORDS else "name", word, line))
            i = j
            continue
        for sym in SYMBOLS:
            if src.startswith(sym, i):
                tokens.append(Token("symbol", sym, line))
                i += len(sym)
                break
        else:
            # Unknown character: keep it so positions stay sane.
            tokens.append(Token("symbol", c, line))
            i += 1
    return tokens


class Scope:
    __slots__ = ("kind", "locals", "forvars")

    def __init__(self, kind, forvars=()):
        self.kind = kind  # "block", "function", "repeat", "if", "for", "loop"
        self.locals = set()
        self.forvars = set(forvars)


class Scanner:
    """Walks the token stream, tracking scopes, and collects violations."""

    def __init__(self, tokens):
        self.t = tokens
        self.i = 0
        self.scopes = [Scope("block")]
        self.violations = []  # (line, name)
        self.brace_depth = 0

    # -- token helpers -------------------------------------------------------
    def peek(self, k=0):
        j = self.i + k
        return self.t[j] if j < len(self.t) else None

    def at(self, value, k=0):
        tok = self.peek(k)
        return tok is not None and tok.is_(value)

    def next(self):
        tok = self.peek()
        self.i += 1
        return tok

    # -- scopes --------------------------------------------------------------
    def push(self, kind, forvars=()):
        self.scopes.append(Scope(kind, forvars))

    def pop(self):
        if len(self.scopes) > 1:
            self.scopes.pop()

    def declare(self, name):
        self.scopes[-1].locals.add(name)

    def resolves_to_forvar(self, name):
        for scope in reversed(self.scopes):
            if name in scope.locals:
                return False
            if name in scope.forvars:
                return True
        return False

    # -- skipping balanced groups -------------------------------------------
    def skip_group(self):
        """Current token opens ( [ or {; skip to the matching closer."""
        depth = 0
        while self.peek() is not None:
            tok = self.next()
            if tok.kind == "symbol" and tok.value in "([{":
                depth += 1
            elif tok.kind == "symbol" and tok.value in ")]}":
                depth -= 1
                if depth == 0:
                    return

    # -- main loop -----------------------------------------------------------
    def run(self):
        while self.peek() is not None:
            self.step()
        return self.violations

    def step(self):
        tok = self.peek()
        if tok.kind == "keyword":
            kw = tok.value
            if kw == "local":
                self.next()
                self.parse_local()
                return
            if kw == "function":
                self.next()
                self.parse_function(is_local=False)
                return
            if kw == "for":
                self.next()
                self.parse_for()
                return
            if kw == "while":
                self.next()
                self.skip_until_do()
                self.push("loop")
                return
            if kw == "do":
                self.next()
                self.push("block")
                return
            if kw == "repeat":
                self.next()
                self.push("repeat")
                return
            if kw == "if":
                self.next()
                return
            if kw == "then":
                self.next()
                self.push("if")
                return
            if kw in ("else", "elseif"):
                self.next()
                if self.scopes[-1].kind == "if":
                    self.pop()
                if kw == "else":
                    self.push("if")
                return
            if kw == "end":
                self.next()
                self.pop()
                return
            if kw == "until":
                self.next()
                if self.scopes[-1].kind == "repeat":
                    self.pop()
                return
            self.next()
            return
        if tok.kind == "symbol":
            if tok.value == "{":
                self.brace_depth += 1
                self.next()
                return
            if tok.value == "}":
                self.brace_depth = max(0, self.brace_depth - 1)
                self.next()
                return
            if tok.value in "([":
                self.next()
                return
            self.next()
            return
        if tok.kind == "name":
            if self.try_assignment():
                return
            self.next()
            return
        self.next()

    # -- declarations --------------------------------------------------------
    def parse_local(self):
        if self.at("function"):
            self.next()
            if self.peek() is not None and self.peek().kind == "name":
                self.declare(self.next().value)
            self.parse_function_body()
            return
        while True:
            tok = self.peek()
            if tok is None or tok.kind != "name":
                break
            self.declare(self.next().value)
            # Optional attribute: <const> or <close>
            if self.at("<"):
                while self.peek() is not None and not self.at(">"):
                    self.next()
                if self.at(">"):
                    self.next()
            if self.at(","):
                self.next()
                continue
            break
        # Walk the initializer list so function bodies inside it are still scanned.
        self.walk_local_initializers()

    def walk_local_initializers(self):
        """After 'local a, b', consume '= explist' while still descending into any
        function bodies, and stop at the end of the statement."""
        if not self.at("="):
            return
        self.next()
        depth = 0
        while self.peek() is not None:
            tok = self.peek()
            if tok.kind == "symbol" and tok.value in "([{":
                depth += 1
                if tok.value == "{":
                    self.brace_depth += 1
                self.next()
                continue
            if tok.kind == "symbol" and tok.value in ")]}":
                if depth == 0:
                    return
                depth -= 1
                if tok.value == "}":
                    self.brace_depth = max(0, self.brace_depth - 1)
                self.next()
                continue
            if depth == 0 and tok.kind == "symbol" and tok.value == ";":
                return
            if depth == 0 and tok.kind == "keyword" and tok.value in (
                "end", "else", "elseif", "until",
            ):
                return
            if depth == 0 and self.initializer_ends_here():
                return
            # Everything else, including 'function', is handled by the normal walker.
            self.step()

    def initializer_ends_here(self):
        """A new statement begins here, so the local initializer list is over."""
        tok = self.peek()
        if tok.kind == "keyword" and tok.value in (
            "local", "return", "if", "while", "for", "repeat", "do", "break", "goto",
            "function",
        ):
            return True
        if tok.kind == "name":
            # Call or assignment starting a new statement: name followed by '(' '{' '['
            # ':' string, '=' ',' or '.'.
            nxt = self.peek(1)
            if nxt is None:
                return True
            if nxt.kind == "string":
                return True
            if nxt.kind == "symbol" and nxt.value in ("(", "{", "[", ":", "=", ",", "."):
                return True
            if nxt.kind == "name" or nxt.kind == "keyword":
                return True
        return False

    def parse_function(self, is_local):
        # function name [.name]* [:name] ( params ) body end
        while self.peek() is not None and not self.at("("):
            self.next()
        self.parse_function_body()

    def parse_function_body(self):
        params = []
        if self.at("("):
            self.next()
            while self.peek() is not None and not self.at(")"):
                tok = self.next()
                if tok.kind == "name":
                    params.append(tok.value)
        if self.at(")"):
            self.next()
        self.push("function")
        for p in params:
            self.declare(p)

    # -- loops ---------------------------------------------------------------
    def skip_until_do(self):
        depth = 0
        while self.peek() is not None:
            tok = self.peek()
            if depth == 0 and tok.is_("do"):
                self.next()
                return
            if tok.kind == "symbol" and tok.value in "([{":
                depth += 1
            elif tok.kind == "symbol" and tok.value in ")]}":
                depth -= 1
            elif tok.kind == "keyword" and tok.value == "function":
                # A function in the condition: consume its body fully.
                self.next()
                self.parse_function_body()
                # parse_function_body pushed a scope; the matching end pops it later
                # through the normal walk, so undo the push and let the walker see it.
                self.pop()
                self.skip_function_tokens()
                continue
            self.next()

    def skip_function_tokens(self):
        """Skip a function body that was already entered, balancing block keywords."""
        depth = 1
        while self.peek() is not None and depth:
            tok = self.next()
            if tok.kind == "keyword" and tok.value in ("function", "do", "repeat", "if"):
                depth += 1
            elif tok.kind == "keyword" and tok.value in ("end", "until"):
                depth -= 1

    def parse_for(self):
        names = []
        while self.peek() is not None and self.peek().kind == "name":
            names.append(self.next().value)
            if self.at(","):
                self.next()
                continue
            break
        if not names or not (self.at("=") or self.at("in")):
            # Not a Lua for loop (for example a template directive); ignore it.
            return
        self.skip_until_do()
        self.push("for", names)

    # -- assignments ---------------------------------------------------------
    def prev_significant(self):
        j = self.i - 1
        return self.t[j] if j >= 0 else None

    def statement_start(self):
        """True when the current token can begin a new statement. Newlines are not
        tokens, so a statement may follow any token that can end the previous one."""
        prev = self.prev_significant()
        if prev is None:
            return True
        if prev.kind in ("name", "string", "number"):
            return True
        if prev.kind == "symbol":
            return prev.value in (";", ")", "]", "}", "::")
        if prev.kind == "keyword":
            return prev.value in (
                "then", "do", "else", "repeat", "end", "until", "break",
                "true", "false", "nil",
            )
        return False

    def try_assignment(self):
        """If the current name begins an assignment statement, check its targets and
        consume through the '='. Returns True when an assignment was consumed."""
        if self.brace_depth > 0:
            # Inside a table constructor "name =" is a field, never a variable write.
            # But a nested assignment cannot occur there except inside a function body,
            # which the walker handles with its own brace depth... function bodies inside
            # constructors still carry brace_depth. Handle that below.
            pass
        if not self.statement_start():
            return False
        # Parse a varlist: var {',' var} '='
        save = self.i
        targets = []
        while True:
            target = self.parse_var()
            if target is None:
                self.i = save
                return False
            targets.append(target)
            if self.at(","):
                self.next()
                continue
            break
        if not self.at("="):
            self.i = save
            return False
        self.next()
        for kind, name, line in targets:
            if kind == "name" and self.resolves_to_forvar(name):
                self.violations.append((line, name))
        return True

    def parse_var(self):
        """Parse one assignment target. Returns (kind, name, line) where kind is
        'name' for a bare identifier or 'indexed' for t.x / t[x] / (e).x."""
        tok = self.peek()
        if tok is None:
            return None
        if tok.kind == "name":
            name = tok.value
            line = tok.line
            self.next()
            kind = "name"
        elif tok.is_("("):
            self.next()
            depth = 1
            while self.peek() is not None and depth:
                t2 = self.next()
                if t2.kind == "symbol" and t2.value == "(":
                    depth += 1
                elif t2.kind == "symbol" and t2.value == ")":
                    depth -= 1
            name, line, kind = None, tok.line, "indexed"
        else:
            return None
        suffixed = False
        while self.peek() is not None:
            if self.at("."):
                self.next()
                if self.peek() is not None and self.peek().kind == "name":
                    self.next()
                suffixed = True
                continue
            if self.at("["):
                self.skip_group()
                suffixed = True
                continue
            break
        if suffixed:
            kind = "indexed"
        return (kind, name, line)


def find_violations(src):
    return Scanner(tokenize(src)).run()


def lua_files(root):
    found = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for fn in sorted(filenames):
            if fn.endswith(".lua"):
                found.append(os.path.join(dirpath, fn))
    return found


def scan_tree(root):
    results = []
    for path in lua_files(root):
        with open(path, encoding="utf-8") as fh:
            src = fh.read()
        for line, name in find_violations(src):
            results.append((os.path.relpath(path, root), line, name))
    return results


class ForLoopConstTests(unittest.TestCase):
    def assertCaught(self, src, names):
        got = [name for _, name in find_violations(src)]
        self.assertEqual(got, names, src)

    def assertClean(self, src):
        self.assertEqual(find_violations(src), [], src)

    def test_generic_for_single_var(self):
        self.assertCaught('for part in (v .. ","):gmatch("([^,]*),") do\n  part = part:match("^%s*(.-)%s*$")\nend\n', ["part"])

    def test_generic_for_multi_var(self):
        self.assertCaught("for k, v in pairs(t) do\n  v = v + 1\n  k = nil\nend\n", ["v", "k"])

    def test_multi_target_assignment(self):
        self.assertCaught("for part in iter do\n  a, part = 1, 2\nend\n", ["part"])
        self.assertCaught("for part in iter do\n  part, a = 1, 2\nend\n", ["part"])
        self.assertCaught("for i = 1, 3 do\n  x, y, i = 1, 2, 3\nend\n", ["i"])

    def test_numeric_for(self):
        self.assertCaught("for i = 1, 10 do\n  i = i + 1\nend\n", ["i"])

    def test_inner_if(self):
        self.assertCaught("for part in iter do\n  if x then\n    part = 1\n  elseif y then\n    part = 2\n  else\n    part = 3\n  end\nend\n", ["part", "part", "part"])

    def test_nested_closure(self):
        self.assertCaught("for part in iter do\n  local f = function()\n    part = 1\n  end\nend\n", ["part"])
        self.assertCaught("for i = 1, 2 do\n  hl.on('x', function()\n    if a then i = 0 end\n  end)\nend\n", ["i"])

    def test_nested_blocks(self):
        self.assertCaught("for part in iter do\n  do\n    part = 1\n  end\n  while c do part = 2 break end\n  repeat part = 3 until d\nend\n", ["part", "part", "part"])

    def test_after_statement_on_same_line(self):
        self.assertCaught("for part in iter do f(); part = 1 end\n", ["part"])
        self.assertCaught("for part in iter do f()\npart = 1 end\n", ["part"])
        self.assertCaught("for part in iter do\n  x = f()\n  part = 1\nend\n", ["part"])

    def test_local_shadowing_allowed(self):
        self.assertClean("for part in iter do\n  local part = part:match('x')\n  part = part .. 'y'\nend\n")
        self.assertClean("for part in iter do\n  do\n    local part = 1\n    part = 2\n  end\nend\n")
        self.assertClean("for part in iter do\n  local function part()\n    part = 1\n  end\nend\n")
        # A local function with another name does not shadow the loop variable.
        self.assertCaught("for part in iter do\n  local function g()\n    part = 1\n  end\nend\n", ["part"])

    def test_shadow_ends_with_block(self):
        self.assertCaught("for part in iter do\n  do local part = 1 end\n  part = 2\nend\n", ["part"])

    def test_parameter_shadowing_allowed(self):
        self.assertClean("for part in iter do\n  local f = function(part)\n    part = 1\n  end\nend\n")

    def test_inner_loop_shadowing(self):
        # The inner loop variable shadows the outer one, and is itself a const loop variable.
        self.assertClean("for part in iter do\n  for part = 1, 2 do\n    x = part\n  end\nend\n")
        self.assertCaught("for part in iter do\n  for part = 1, 2 do\n    part = 2\n  end\nend\n", ["part"])
        # Once the inner loop ends, the outer loop variable is visible again.
        self.assertCaught("for part in iter do\n  for part = 1, 2 do\n    x = part\n  end\n  part = 3\nend\n", ["part"])
        self.assertCaught("for part in iter do\n  for part = 1, 2 do\n    part = part\n  end\nend\n", ["part"])

    def test_table_writes_allowed(self):
        self.assertClean("for part in iter do\n  t.part = 1\n  part.x = 2\n  part[1] = 3\n  part.a.b = 4\nend\n")
        self.assertClean("for _, v in ipairs({ ... }) do set[v] = true end\n")

    def test_comparisons_allowed(self):
        self.assertClean('for part in iter do\n  if part == "foo" then end\n  if part ~= 1 then end\n  if part <= 2 then end\n  if part >= 3 then end\nend\n')

    def test_table_constructor_field_allowed(self):
        self.assertClean("for part in iter do\n  local t = { part = 1 }\n  f{ part = 2 }\nend\n")

    def test_comments_and_strings_ignored(self):
        self.assertClean("for part in iter do\n  -- part = 1\n  --[[ part = 2 ]]\n  --[==[ for x in y do x = 1 end ]==]\n  local s = 'part = 3'\n  local u = \"for i = 1, 2 do i = 3 end\"\n  local w = [[\npart = 4\n]]\n  local z = [=[ part = 5 ]=]\nend\n")
        self.assertClean("-- for part in iter do part = 1 end\n")

    def test_loop_var_not_visible_after_loop(self):
        self.assertClean("for part in iter do end\npart = 1\n")

    def test_template_for_ignored(self):
        self.assertClean("<* for name, value in colors *>\n  m_{{name}} = \"x\"\n<* endfor *>\n")

    def test_reports_line_numbers(self):
        self.assertEqual(find_violations("local a = 1\n\nfor part in iter do\n  part = 2\nend\n"), [(4, "part")])

    def test_desktops_tree_has_no_violations(self):
        files = lua_files(DESKTOPS_DIR)
        self.assertTrue(files, "no .lua files under " + DESKTOPS_DIR)
        found = scan_tree(DESKTOPS_DIR)
        self.assertEqual(found, [], "assignments to for-loop control variables: %r" % (found,))


if __name__ == "__main__":
    unittest.main(verbosity=2)
