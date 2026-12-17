"""只在临时目录验证首次配置，不依赖 Docker 或真实密钥。"""

import os
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from deploy import setup_local


class LocalSetupTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.env = self.root / ".env"
        template = Path(__file__).resolve().parents[1] / ".env.example"
        (self.root / ".env.example").write_bytes(template.read_bytes())
        self.output = self.enterContext(redirect_stdout(StringIO()))

    def test_skip_keeps_defaults_and_never_replaces_existing_file(self) -> None:
        with patch.object(setup_local, "getpass", return_value=""):
            setup_local.create_config(self.root)
        original = self.env.read_bytes()
        config = dict(
            line.split("=", 1)
            for line in original.decode().splitlines()
            if line and not line.startswith("#")
        )
        keys = ("POSTGRES_PASSWORD", "REDIS_PASSWORD", "QDRANT_API_KEY")
        self.assertEqual(len({config[key] for key in keys}), 3)
        self.assertTrue(all(len(config[key]) >= 32 for key in keys))
        self.assertEqual(config["COMPOSE_PROJECT_NAME"], "zhiju-" + config["ZHIJU_TAG"])
        self.assertEqual(config["DATA_ROOT"], "../.local/development")
        self.assertFalse(config["LLM_API_KEY"] or config["EMBEDDING_API_KEY"])
        if os.name == "posix":
            self.assertEqual(self.env.stat().st_mode & 0o077, 0)
        with self.assertRaises(FileExistsError):
            setup_local.create_config(self.root)
        self.assertEqual(self.env.read_bytes(), original)

    def test_model_input_validates_addresses_and_preserves_literal_secrets(
        self,
    ) -> None:
        values = [
            "",
            "",
            "http://invalid",
            "https://{id}.example.org",
            "https://example.org:invalid",
            "https://example.org/v1/embeddings",
            "",
            "4097",
            "",
        ]
        with (
            patch.object(
                setup_local,
                "getpass",
                side_effect=["bad key", "a'b", "test-$key#", "", "other-key"],
            ),
            patch("builtins.input", side_effect=values),
        ):
            setup_local.create_config(self.root)
        content = self.env.read_text(encoding="utf-8")
        self.assertIn("LLM_API_KEY='test-$key#'", content)
        self.assertIn("EMBEDDING_BASE_URL='https://example.org/v1'", content)
        self.assertIn("EMBEDDING_DIMENSIONS='1024'", content)
        self.assertNotIn("test-$key#", self.output.getvalue())
        self.assertNotIn("other-key", self.output.getvalue())

    def test_interrupted_write_leaves_no_partial_config(self) -> None:
        with (
            patch.object(setup_local, "getpass", return_value=""),
            patch.object(Path, "hardlink_to", side_effect=KeyboardInterrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            setup_local.create_config(self.root)
        self.assertEqual(list(self.root.glob(".env*")), [self.root / ".env.example"])
