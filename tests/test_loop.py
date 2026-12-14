import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch


script = Path(__file__).resolve().parents[1] / "scripts/prediction_loop.py"
spec = importlib.util.spec_from_file_location("auto", script)
auto = importlib.util.module_from_spec(spec)
spec.loader.exec_module(auto)
loop_spec = importlib.util.spec_from_file_location("loop", script.with_name("loop.py"))
loop = importlib.util.module_from_spec(loop_spec)
with patch.dict(sys.modules, {"prediction_loop": auto}):
    loop_spec.loader.exec_module(loop)


class Predictions(unittest.TestCase):
    def test_start_reports_only_omitted_limits_as_defaults(self):
        cases = [
            ([], "5 predictions (default) or 30 minutes (default)", 5, 1800),
            (["--timeout", "14400"], "5 predictions (default) or 4 hours", 5, 14400),
            (["--turns", "1"], "1 prediction or 30 minutes (default)", 1, 1800),
            (["--turns", "5", "--timeout", "1800"], "5 predictions or 30 minutes", 5, 1800),
        ]
        for flags, limits, turns, seconds in cases:
            with self.subTest(flags=flags), tempfile.TemporaryDirectory() as home, \
                    patch.dict(loop.os.environ, CODEX_HOME=home, CODEX_THREAD_ID=str(loop.uuid.uuid4())), \
                    patch.object(sys, "argv", ["loop.py", "start", *flags]), \
                    patch.object(auto, "Server"), patch.object(loop, "current", return_value={"id": "a"}), \
                    patch.object(loop.subprocess, "Popen") as launch, patch("builtins.print") as output:
                loop.main()
                self.assertEqual(launch.call_args.args[0][-4:], ["--turns", str(turns), "--timeout", str(seconds)])
                self.assertIn(limits + ", whichever comes first", output.call_args_list[0].args[0])

    def test_skill_waits_for_invocation(self):
        args = SimpleNamespace(token="active", resume="test", source="a", deadline=float("inf"))
        marker = Mock()
        marker.read_text.return_value = "active"
        turns = [dict(id="a", status=s) for s in ("interrupted", "completed")]
        with patch.object(auto, "Server"), patch.object(loop, "current", side_effect=turns), \
                patch.object(loop.time, "sleep") as sleep, patch.object(auto, "desktop") as desktop:
            loop.worker(args, marker)
        sleep.assert_called_once()
        desktop.assert_called_once()
        self.assertEqual(desktop.call_args.args[-1], "a")
        marker.unlink.assert_called_once()

    def test_skill_replaced_or_expired(self):
        args = SimpleNamespace(token="old", resume="test", source="a", deadline=0)
        marker = Mock()
        with patch.object(auto, "Server"), patch.object(auto, "desktop") as desktop:
            marker.read_text.return_value = "new"
            with self.assertRaisesRegex(RuntimeError, "Stopped"):
                loop.worker(args, marker)
            marker.unlink.assert_not_called()
            marker.read_text.return_value = "old"
            with self.assertRaisesRegex(RuntimeError, "Time limit"):
                loop.worker(args, marker)
            desktop.assert_not_called()

    def simulate(self, limit, text, source="1", resume=None, status="completed"):
        self.sent = []
        self.samples = []

        def call(method, **params):
            if method == "thread/turns/list":
                return dict(data=[dict(id="prior", status=status)])
            if method == ("thread/resume" if resume else "thread/start"):
                if resume:
                    self.assertEqual(params["threadId"], resume)
                    self.assertNotIn("cwd", params)
                return dict(thread=dict(id="test"), model="model", modelProvider="openai")
            if method == "turn/start":
                self.sent.append(params["input"][0]["text"])
                return dict(turn=dict(id=str(len(self.sent))))
            if method == "thread/sample":
                self.samples.append(params["expectedTurnId"])
                return dict(sourceTurnId=source, text=text)
            self.assertEqual(method, "initialize")

        server = Mock()
        server.call.side_effect = call
        server.wait.return_value = dict(params=dict(turn=dict(status="completed")))
        args = SimpleNamespace(prompt=None if resume else "start", resume=resume, desktop=False,
                               model=None, sandbox="read-only", max_turns=limit)
        with patch.object(auto, "composer_config", return_value=dict(prompt_with_schema="test")):
            auto.run(server, args)

    def test_limit(self):
        self.simulate(2, '{"suggestion":"next"}')
        self.assertEqual(self.sent, ["start", "next"])
        self.assertEqual(self.samples, ["1"])
        self.simulate(1, None)
        self.assertEqual(self.samples, [])

    def test_skip(self):
        self.simulate(5, '{"suggestion":null}')
        self.assertEqual(self.sent, ["start"])

    def test_resume(self):
        self.simulate(1, '{"suggestion":"continue"}', "prior", resume="test")
        self.assertEqual(self.samples, ["prior"])
        self.assertEqual(self.sent, ["continue"])

    def test_busy(self):
        with self.assertRaisesRegex(RuntimeError, "idle thread"):
            self.simulate(1, None, resume="test", status="inProgress")
        self.assertEqual(self.sent, [])

    def test_stale(self):
        with self.assertRaises(RuntimeError):
            self.simulate(5, '{"suggestion":"wrong"}', "old")
        self.assertEqual(self.sent, ["start"])

    def test_desktop_progression(self):
        server = Mock()
        server.call.return_value = {"data": []}
        args = SimpleNamespace(resume="test", max_turns=2, timeout=30)
        with patch.object(auto, "composer_config", return_value={}), \
                patch.object(auto, "latest", side_effect=["a", "a", "b"]), \
                patch.object(auto, "snapshot_prediction", side_effect=["first", "second"]) as sample, \
                patch.object(auto, "wait_for_reply", side_effect=["b", "c"]), \
                patch.object(auto.subprocess, "run") as send:
            auto.desktop(server, args)
        self.assertEqual([c.args[2] for c in sample.call_args_list], ["a", "b"])
        self.assertEqual([c.args[0][-1] for c in send.call_args_list], ["first", "second"])

    def test_desktop_queue_changed(self):
        server = Mock()
        server.call.side_effect = [{"data": []}, {"data": [{"id": "manual"}]}]
        args = SimpleNamespace(resume="test", max_turns=1)
        with patch.object(auto, "composer_config"), patch.object(auto, "latest", return_value="a"), \
                patch.object(auto, "snapshot_prediction", return_value="next"), \
                patch.object(auto.subprocess, "run") as send:
            with self.assertRaisesRegex(RuntimeError, "queue changed"):
                auto.desktop(server, args)
            send.assert_not_called()

    def test_desktop_manual_message(self):
        server = Mock()
        item = dict(type="userMessage", content=[dict(type="text", text="manual")])
        turn = dict(id="b", status="completed", items=[item])
        server.call.return_value = {"data": [turn, {"id": "a"}]}
        with self.assertRaisesRegex(RuntimeError, "Different message"):
            auto.wait_for_reply(server, "test", "a", "predicted", 1)


if __name__ == "__main__":
    unittest.main()
