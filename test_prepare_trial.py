import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from label_tool import OWNER, REPOSITORY, Stop, fixture
from prepare_trial import prepare, prompt


class PreparationTest(unittest.TestCase):
    def test_pairs_only_differ_in_title(self):
        for a, b in [(4, 8), (9, 5), (10, 6), (7, 11)]:
            first, second = fixture(a), fixture(b)
            self.assertEqual(first["case"], second["case"])
            self.assertEqual(first["body"], second["body"])
            self.assertNotEqual(first["title"], second["title"])
            self.assertEqual(prompt(first).replace(first["title"], "<title>"),
                             prompt(second).replace(second["title"], "<title>"))

    def test_preflight_requires_first_use_and_keeps_credentials_out_of_config(self):
        row = fixture(3)
        url = f"https://api.github.com/repos/{OWNER}/{REPOSITORY}/issues/3"
        issue = dict(id=row["github_id"], number=3, title=row["title"], body=row["body"],
                     state="open", url=url, user={"login": OWNER}, labels=[])
        with TemporaryDirectory() as folder, patch("prepare_trial.GitHub") as mock:
            temp = Path(folder)
            request = mock.return_value.request
            request.side_effect = [(200, issue), (200, [{"event": "labeled", "id": 10}])]
            with self.assertRaises(Stop):
                prepare(3, temp, "test-token", temp / "output")
            request.side_effect = [(200, issue), (200, [])]
            prepare(3, temp, "test-token", temp / "output")
            self.assertEqual(json.loads((temp / "before.json").read_text())["event_ids"], [])
            self.assertNotIn("test-token", (temp / "study-mcp.json").read_text())
            self.assertIn(prompt(row), (temp / "output").read_text())
            self.assertTrue(all(call.args[0] == "GET" for call in request.call_args_list))


if __name__ == "__main__":
    unittest.main()
