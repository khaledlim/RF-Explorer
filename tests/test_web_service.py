import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from rf_explorer.web import service


class WebServiceTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        for name, value in (("DATA_DIR", self.root), ("STATE_FILE", self.root / "server.json")):
            patcher = patch.object(service, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_status_reports_stopped_without_running_server(self):
        with patch.object(service.console, "print") as output:
            self.assertEqual(service.status([]), 3)
        self.assertIn("stopped", output.call_args.args[0])
        self.assertIn("not running", output.call_args.args[0])

    def test_status_reports_last_pid_after_stop(self):
        service.STATE_FILE.write_text(json.dumps({"pid": 7048, "port": 8765, "url": "http://127.0.0.1:8765", "stopped": True}), encoding="utf-8")
        with patch.object(service, "_responds") as responds, patch.object(service.console, "print") as output:
            self.assertEqual(service.status([]), 3)
        responds.assert_not_called()
        self.assertIn("RF Explorer stopped (PID 7048).", output.call_args.args[0])

    def test_status_reports_running_server(self):
        service.STATE_FILE.write_text(json.dumps({"pid": 42, "port": 8765, "url": "http://127.0.0.1:8765"}), encoding="utf-8")
        with patch.object(service, "_responds", return_value=True), patch.object(service.console, "print") as output:
            self.assertEqual(service.status([]), 0)
        self.assertIn("running", output.call_args.args[0])
        self.assertIn("http://127.0.0.1:8765", output.call_args.args[0])

    def test_start_does_not_spawn_a_second_server(self):
        state = {"pid": 42, "port": 8765, "url": "http://127.0.0.1:8765"}
        with patch.object(service, "running_state", return_value=state), \
                patch.object(service.subprocess, "Popen") as popen, patch.object(service.console, "print"):
            self.assertEqual(service.start([]), 0)
        popen.assert_not_called()

    def test_stop_terminates_recorded_server_and_clears_state(self):
        state = {"pid": 4242, "port": 8765, "url": "http://127.0.0.1:8765"}
        service.STATE_FILE.write_text(json.dumps(state), encoding="utf-8")
        with patch.object(service, "running_state", return_value=state), \
                patch.object(service, "_responds", return_value=False), \
                patch.object(service.subprocess, "run") as run, patch.object(service.os, "kill") as kill, \
                patch.object(service.console, "print"):
            self.assertEqual(service.stop([]), 0)
        if os.name == "nt":
            self.assertIn("4242", run.call_args.args[0])
        else:
            kill.assert_called_once()
        self.assertTrue(service.read_state()["stopped"])
        self.assertEqual(service.read_state()["pid"], 4242)

    def test_stop_without_server_is_harmless(self):
        with patch.object(service.subprocess, "run") as run, patch.object(service.console, "print") as output:
            self.assertEqual(service.stop([]), 0)
        run.assert_not_called()
        self.assertIn("not running", output.call_args.args[0])

    def test_server_hides_request_logs_unless_requested(self):
        from rf_explorer.web import app

        def check_state(*args, **kwargs):
            self.assertEqual(json.loads(service.STATE_FILE.read_text(encoding="utf-8"))["pid"], os.getpid())

        for argv, access_log in ((['--port', '8799'], False), (['--port', '8799', '--logs'], True)):
            with patch("uvicorn.run", side_effect=check_state) as run, patch.object(app, "create_app"), \
                    patch("builtins.print"):
                app.main(argv)
            self.assertEqual(run.call_args.kwargs["access_log"], access_log)
            self.assertEqual(run.call_args.kwargs["log_level"], "info")
            self.assertTrue(service.read_state()["stopped"])


if __name__ == "__main__":
    unittest.main()
