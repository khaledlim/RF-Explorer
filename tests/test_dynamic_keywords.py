import importlib
import functools
import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

from rich.console import Console

from rf_explorer import cli, core, python_doc, robot_doc, scanner


class DynamicKeywordDocumentationTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.resources = self.root / "actions.resource"
        self.resources.write_text(
            "*** Keywords ***\n"
            "Open Account\n"
            "    [Documentation]    Open an account using its identifier.\n"
            "    [Arguments]    ${identifier}    ${mode}=safe\n"
            "    No Operation\n",
            encoding="utf-8",
        )
        self.addCleanup(patch.stopall)
        patch.object(core, "KEYWORD_CACHE_DIR", self.root).start()
        patch.object(core, "KEYWORD_CACHE_PATH", self.root / "keywords.json").start()
        patch.object(sys, "path", [str(self.root), *sys.path]).start()

    def library(self, name, body):
        (self.root / (name + ".py")).write_text(body, encoding="utf-8")
        importlib.invalidate_caches()
        self.addCleanup(sys.modules.pop, name, None)
        return name

    def test_dynamic_class_resource_documentation_and_cache(self):
        name = self.library(
            "GenericDynamicLibrary",
            "class GenericDynamicLibrary:\n"
            "    def get_keyword_names(self):\n"
            "        return ['Open Account']\n"
            "    def run_keyword(self, name, args):\n"
            "        raise AssertionError('Keywords must not execute')\n"
            "    def get_keyword_source(self, name):\n"
            f"        return {str(self.resources)!r} + ':2'\n",
        )
        first = core.list_robot_keywords(name, quiet=True)
        self.assertEqual(first[0]["doc"], "Open an account using its identifier.")
        self.assertEqual([str(arg) for arg in first[0]["args"]], ["identifier", "mode=safe"])
        with patch.object(core, "LibraryDocumentation", side_effect=AssertionError("Cache miss")):
            cached = core.list_robot_keywords(name, quiet=True)
        self.assertEqual(cached[0]["doc"], first[0]["doc"])
        self.assertEqual(cached[0]["args"], ["identifier", "mode=safe"])

    def test_camel_case_dynamic_api_preserves_documentation(self):
        name = self.library(
            "CamelCaseLibrary",
            "class CamelCaseLibrary:\n"
            "    def getKeywordNames(self):\n"
            "        return ['Open Account']\n"
            "    def runKeyword(self, name, args):\n"
            "        raise AssertionError('Keywords must not execute')\n"
            "    def getKeywordDocumentation(self, name):\n"
            "        return 'Native dynamic documentation.'\n"
            "    def getKeywordArguments(self, name):\n"
            "        return ['account', 'mode=dynamic']\n"
            "    def getKeywordSource(self, name):\n"
            f"        return {str(self.resources)!r} + ':2'\n",
        )
        keywords = core.list_robot_keywords(name, quiet=True)
        self.assertEqual(keywords[0]["doc"], "Native dynamic documentation.")
        self.assertEqual([str(arg) for arg in keywords[0]["args"]], ["account", "mode=dynamic"])

    def test_module_proxy_recovers_resource_metadata(self):
        name = self.library(
            "GenericProxyLibrary",
            "from robot.api.deco import keyword\n"
            "ROBOT_AUTO_KEYWORDS = False\n"
            "@keyword('Open Account')\n"
            "def proxy(*args):\n"
            "    raise AssertionError('Keywords must not execute')\n"
            "def get_keyword_source(name):\n"
            "    return 'actions.resource:2'\n",
        )
        keywords = core.list_robot_keywords(name, quiet=True)
        self.assertEqual(keywords[0]["doc"], "Open an account using its identifier.")
        self.assertEqual([str(arg) for arg in keywords[0]["args"]], ["identifier", "mode=safe"])

    def test_unavailable_resource_does_not_break_discovery(self):
        name = self.library(
            "MissingResourceLibrary",
            "class MissingResourceLibrary:\n"
            "    def get_keyword_names(self):\n"
            "        return ['Open Account']\n"
            "    def run_keyword(self, name, args):\n"
            "        raise AssertionError('Keywords must not execute')\n"
            "    def get_keyword_source(self, name):\n"
            f"        return {str(self.root / 'missing.resource')!r} + ':2'\n",
        )
        keywords = core.list_robot_keywords(name, quiet=True)
        self.assertEqual(keywords[0]["name"], "Open Account")
        self.assertEqual(keywords[0]["doc"], "")

    def test_distribution_name_resolves_to_importable_module(self):
        module_name = self.library(
            "Generic_ProxyLibrary",
            "from robot.api.deco import keyword\n"
            "ROBOT_AUTO_KEYWORDS = False\n"
            "@keyword('Open Account')\n"
            "def proxy(*args):\n"
            "    raise AssertionError('Keywords must not execute')\n"
            "def get_keyword_source(name):\n"
            "    return 'actions.resource:2'\n",
        )
        distribution = SimpleNamespace(read_text=lambda name: module_name + "\n")
        with patch("rf_explorer.utils.md.distribution", return_value=distribution):
            keywords = core.list_robot_keywords("Generic-DistributionLibrary", quiet=True)
        self.assertEqual(keywords[0]["doc"], "Open an account using its identifier.")
        self.assertEqual([str(arg) for arg in keywords[0]["args"]], ["identifier", "mode=safe"])
        with patch.object(core, "load_robot_library_doc", side_effect=AssertionError("Cache miss")):
            cached = core.list_robot_keywords("Generic-DistributionLibrary", quiet=True)
        self.assertEqual(cached[0]["doc"], keywords[0]["doc"])
        self.assertEqual(cached[0]["library"], module_name)
        output = io.StringIO()
        with patch.object(core, "console", Console(file=output, color_system=None)), patch.object(core.inquirer, "select") as select:
            select.return_value.execute.return_value = "\u2190 Back"
            core.select_and_show(cached, "Generic-DistributionLibrary", is_python=False)
        self.assertIn("Library: " + module_name, output.getvalue())
        self.assertNotIn("Generic-DistributionLibrary", output.getvalue())

    def test_python_delegation_recovers_documentation_and_signature(self):
        name = self.library(
            "DelegatingLibrary",
            "class Client:\n"
            "    def remove_user(self, username: str = None, *, dry_run: bool = True):\n"
            "        '''Remove an inactive user.'''\n"
            "        raise AssertionError('Client calls must not execute')\n"
            "class Bridge:\n"
            "    def __getattr__(self, name):\n"
            "        return lambda *args, **kwargs: self.dispatch(Client, name, *args, **kwargs)\n"
            "    def dispatch(self, client, name, *args, **kwargs):\n"
            "        raise AssertionError('Delegated keywords must not execute')\n"
            "class DelegatingLibrary:\n"
            "    def __init__(self):\n"
            "        self.delegate = Bridge()\n"
            "        self.keyword_map = {'Remove User': 'remove_user'}\n"
            "    def get_keyword_names(self):\n"
            "        return list(self.keyword_map)\n"
            "    def run_keyword(self, name, args, kwargs=None):\n"
            "        raise AssertionError('Keywords must not execute')\n",
        )
        keywords = core.list_robot_keywords(name, quiet=True)
        self.assertEqual(keywords[0]["doc"], "Remove an inactive user.")
        self.assertEqual(keywords[0]["args"], ["username: str = None", "*", "dry_run: bool = True"])
        with patch.object(core, "load_robot_library_doc", side_effect=AssertionError("Cache miss")):
            cached = core.list_robot_keywords(name, quiet=True)
        self.assertEqual(cached, keywords)

    def test_wrapped_python_method_is_unwrapped_without_execution(self):
        def original(username=None):
            """Original documentation."""
            raise AssertionError("Original must not execute")

        @functools.wraps(original)
        def wrapper(*args, **kwargs):
            raise AssertionError("Wrapper must not execute")

        target = core._resolve_python_keyword(wrapper, "Remove User")
        self.assertIs(target, original)
        self.assertEqual(core._python_keyword_arguments(target), ["username=None"])

    def test_ambiguous_closure_does_not_choose_documentation(self):
        def first():
            """First documentation."""
            raise AssertionError("Must not execute")

        def second():
            """Second documentation."""
            raise AssertionError("Must not execute")

        def wrapper(*args, **kwargs):
            return first(*args, **kwargs) or second(*args, **kwargs)

        self.assertIsNone(core._resolve_python_keyword(wrapper, "Unknown"))


class LibraryDocumentationMenuTests(unittest.TestCase):
    def setUp(self):
        self.items = [{"name": "Open Account", "args": [], "doc": "Open account.", "library": "ImportableLibrary"}]

    def test_two_level_navigation_and_lazy_library_loading(self):
        output = io.StringIO()
        doc = SimpleNamespace(doc="Library overview.")
        with patch.object(core, "console", Console(file=output, color_system=None)), patch.object(core.inquirer, "select") as select, patch.object(core, "load_robot_library_doc", return_value=(doc, "ImportableLibrary")) as load, patch.object(core, "show_robot_library_doc") as library_view, patch.object(core, "show_robot_doc") as keyword_view, patch("builtins.input", return_value=""):
            select.return_value.execute.side_effect = [
                "Library documentation", "Keywords documentation", "Open Account", "\u2190 Back",
                "Library documentation", "\u2190 Back",
            ]
            core.select_and_show(self.items, "distribution-name", is_python=False, show_library_menu=True)
        load.assert_called_once_with("distribution-name")
        self.assertEqual(library_view.call_count, 2)
        library_view.assert_called_with(doc, "ImportableLibrary")
        keyword_view.assert_called_once_with(self.items[0], "ImportableLibrary")
        self.assertEqual(select.call_args_list[0].kwargs["choices"], ["Library documentation", "Keywords documentation", "\u2190 Back"])
        self.assertEqual(select.call_args_list[2].kwargs["choices"], ["\u2190 Back", "Open Account"])

    def test_back_does_not_load_library_documentation(self):
        with patch.object(core, "console", Console(file=io.StringIO())), patch.object(core.inquirer, "select") as select, patch.object(core, "load_robot_library_doc") as load:
            select.return_value.execute.return_value = "\u2190 Back"
            core.select_and_show(self.items, "ImportableLibrary", is_python=False, show_library_menu=True)
        load.assert_not_called()

    def test_cli_filter_bypasses_library_menu(self):
        for extra_args, expected in (([], True), (["--all"], True), (["Open"], False)):
            with self.subTest(args=extra_args), patch.object(sys, "argv", ["rf-explorer", "robot", "distribution-name", *extra_args]), patch.object(core, "list_robot_keywords", return_value=self.items), patch.object(core, "select_and_show") as browser:
                cli._cli_impl()
                browser.assert_called_once_with(self.items, "distribution-name", is_python=False, show_library_menu=expected)

    def test_library_rendering_includes_metadata_initialization_and_full_doc(self):
        output = io.StringIO()
        doc = SimpleNamespace(
            version="2.0", scope="GLOBAL", doc="Library overview.\nExamples:\nLibrary example.\nAdditional details.",
            inits=[SimpleNamespace(args=["timeout: int = 5"], doc="Constructor documentation.")],
        )
        with patch.object(robot_doc, "console", Console(file=output, color_system=None, width=100)):
            robot_doc.show_robot_library_doc(doc, "ImportableLibrary")
        for text in ("ImportableLibrary", "Version: 2.0", "Scope: GLOBAL", "Library overview.", "Library example.", "Additional details.", "Initialization", "timeout", "Constructor documentation."):
            self.assertIn(text, output.getvalue())

    def test_missing_library_doc_has_explicit_empty_state(self):
        output = io.StringIO()
        doc = SimpleNamespace(version="", scope="", doc="", inits=[])
        with patch.object(robot_doc, "console", Console(file=output, color_system=None)):
            robot_doc.show_robot_library_doc(doc, "ImportableLibrary")
        self.assertIn("No library documentation available.", output.getvalue())


class PythonDocumentationMenuTests(unittest.TestCase):
    def test_module_and_function_navigation(self):
        with patch.object(core, "console", Console(file=io.StringIO())), patch.object(core.inquirer, "select") as select, patch.object(core, "show_python_doc") as renderer, patch("builtins.input", return_value=""):
            select.return_value.execute.side_effect = [
                "Module documentation", "Functions and classes documentation", "getcwd", "\u2190 Back", "\u2190 Back",
            ]
            core.select_and_show([("getcwd", os.getcwd)], "os", is_python=True, show_library_menu=True)
        self.assertEqual(renderer.call_args_list[0].args, (os,))
        self.assertEqual(renderer.call_args_list[1].args, (os.getcwd,))
        self.assertEqual(select.call_args_list[0].kwargs["choices"], ["Module documentation", "Functions and classes documentation", "\u2190 Back"])
        self.assertEqual(select.call_args_list[2].kwargs["choices"], ["\u2190 Back", "getcwd"])

    def test_python_cli_filter_bypasses_module_menu(self):
        items = [("getcwd", os.getcwd)]
        for extra_args, expected in (([], True), (["--all"], True), (["getcwd"], False)):
            with self.subTest(args=extra_args), patch.object(sys, "argv", ["rf-explorer", "python", "os", *extra_args]), patch.object(core, "list_python_functions", return_value=items), patch.object(core, "select_and_show") as browser:
                cli._cli_impl()
                browser.assert_called_once_with(items, "os", is_python=True, show_library_menu=expected)

    def test_interactive_python_filter_bypasses_module_menu(self):
        items = [("getcwd", os.getcwd)]
        for regex, expected in (("", True), ("getcwd", False)):
            with self.subTest(regex=regex), patch.object(core, "console", Console(file=io.StringIO())), patch.object(core.inquirer, "select") as select, patch.object(core.inquirer, "text") as text, patch.object(core, "list_python_functions", return_value=items), patch.object(core, "select_and_show") as browser:
                select.return_value.execute.side_effect = ["python", KeyboardInterrupt]
                text.return_value.execute.side_effect = ["os", regex]
                core.interactive()
                browser.assert_called_once_with(items, "os", is_python=True, show_library_menu=expected)

    def test_module_rendering_includes_metadata_and_doctests_without_signature(self):
        module = ModuleType("example_module", "Module overview.\n\n>>> 1 + 1\n2\n\nAdditional details.")
        module.__version__ = "1.2"
        module.__file__ = "example_module.py"
        output = io.StringIO()
        with patch.object(python_doc, "console", Console(file=output, color_system=None, width=100)):
            python_doc.show_python_doc(module)
        for text in ("Module", "example_module", "Version: 1.2", "Source: example_module.py", "Module overview.", ">>> 1 + 1", "Additional details."):
            self.assertIn(text, output.getvalue())
        self.assertNotIn("Signature:", output.getvalue())

    def test_module_without_docstring_has_explicit_empty_state(self):
        module = ModuleType("empty_module")
        output = io.StringIO()
        with patch.object(python_doc, "console", Console(file=output, color_system=None)):
            python_doc.show_python_doc(module)
        self.assertIn("No documentation available.", output.getvalue())
        self.assertNotIn("Signature:", output.getvalue())


class OutputSuppressionTests(unittest.TestCase):
    def test_nested_suppression_restores_streams_and_robot_logger_after_exception(self):
        output, errors = io.StringIO(), io.StringIO()
        logger = scanner._ROBOT_LOGGER
        console = logger._console if logger is not None else None
        with redirect_stdout(output), redirect_stderr(errors):
            with self.assertRaises(RuntimeError):
                with scanner.suppress_output():
                    with scanner.suppress_output():
                        print("hidden stdout")
                        print("hidden stderr", file=sys.stderr)
                        if logger is not None:
                            logger.error("hidden Robot error")
                        raise RuntimeError("test restoration")
            self.assertIs(sys.stdout, output)
            self.assertIs(sys.stderr, errors)
        self.assertEqual(output.getvalue(), "")
        self.assertEqual(errors.getvalue(), "")
        if logger is not None:
            self.assertIs(logger._console, console)

    @unittest.skipUnless(os.name == "nt", "Windows console handles")
    def test_windows_handles_remain_valid_after_suppression(self):
        import ctypes
        import msvcrt
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetStdHandle.argtypes = [wintypes.DWORD]
        kernel.GetStdHandle.restype = wintypes.HANDLE
        kernel.GetHandleInformation.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel.GetHandleInformation.restype = wintypes.BOOL
        handles = [kernel.GetStdHandle(value) for value in (0xfffffff5, 0xfffffff4)]
        descriptors = [msvcrt.get_osfhandle(value) for value in (1, 2)]
        with scanner.suppress_output():
            with scanner.suppress_output():
                pass
        self.assertEqual(handles, [kernel.GetStdHandle(value) for value in (0xfffffff5, 0xfffffff4)])
        self.assertEqual(descriptors, [msvcrt.get_osfhandle(value) for value in (1, 2)])
        flags = wintypes.DWORD()
        for handle in handles:
            self.assertTrue(kernel.GetHandleInformation(handle, ctypes.byref(flags)))


if __name__ == "__main__":
    unittest.main()