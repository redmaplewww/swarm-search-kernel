import contextlib
import importlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from search_domain import HostSearchMailbox


class HostSearchRunnerTests(unittest.TestCase):
    def test_real_entrypoints_wait_for_host_without_any_http_fallback(self):
        for name in ("run_md_fracture_review", "run_md_fracture_high_budget", "run_three_generic_searches"):
            with self.subTest(runner=name), tempfile.TemporaryDirectory() as temp:
                module = importlib.import_module(name)
                root = Path(temp) / "run"
                with patch.object(module, "ROOT", root), patch("sys.argv", [name]), \
                        patch("search_domain.web_provider.urlopen") as network, \
                        contextlib.redirect_stdout(io.StringIO()):
                    module.main()
                network.assert_not_called()
                checkpoints = [root] if name != "run_three_generic_searches" else list(root.iterdir())
                checkpoints = [path for path in checkpoints if path.is_dir()]
                self.assertTrue(checkpoints)
                for checkpoint in checkpoints:
                    report = json.loads((checkpoint / "report.json").read_text(encoding="utf-8"))
                    coordinator = json.loads((checkpoint / "coordinator.json").read_text(encoding="utf-8"))
                    self.assertEqual(report["stop_reason"], "host_search_pending")
                    self.assertEqual(coordinator["budget"]["requests_used"], 0)
                    self.assertEqual(coordinator["pending_host_search"]["provider_id"], "host-search")
                    HostSearchMailbox(checkpoint / "provider_host_search" / "mailbox").submit(
                        coordinator["pending_host_search"]["request_id"], {"results": []},
                    )
                with patch.object(module, "ROOT", root), patch("sys.argv", [name, "--resume", str(root)]), \
                        patch("search_domain.web_provider.urlopen") as network, \
                        contextlib.redirect_stdout(io.StringIO()):
                    module.main()
                network.assert_not_called()
                for checkpoint in checkpoints:
                    coordinator = json.loads((checkpoint / "coordinator.json").read_text(encoding="utf-8"))
                    self.assertEqual(coordinator["budget"]["requests_used"], 1)
                    self.assertEqual(coordinator["provider_stats"]["root::host-search"]["errors"], 0)


if __name__ == "__main__":
    unittest.main()
