"""The installer's question about the local embedding model, and an install that runs without one."""
import sys
import unittest
from pathlib import Path
from unittest import mock

INSTALLER = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(INSTALLER))

import cli  # noqa: E402
import config  # noqa: E402


class EmbeddingChoiceTests(unittest.TestCase):
    def ask(self, answer, choices=None, env=None):
        choices = {**config.defaults(), **(choices or {})}
        with mock.patch("builtins.input", return_value=answer) as question, mock.patch("builtins.print"), \
                mock.patch.object(config, "env_read", return_value=env or {}):
            config.choose_embedding_model(choices)
        self.prompt = question.call_args.args[0]
        return config.validate(choices)

    def test_enter_keeps_what_the_install_has(self):
        self.assertEqual(self.ask("")["models"], ["bge-m3"])
        self.assertNotIn("use_model", self.ask("", env={"OLLAMA_EMBED_MODEL": "nomic-embed-text"}))
        self.assertIn("[nomic-embed-text]", self.prompt)
        self.assertEqual(self.ask("", choices={"models": []})["models"], [])
        self.assertEqual(self.ask("", env={"EMBEDDING_PROVIDER": "none"})["models"], [])

    def test_none_leaves_the_model_out(self):
        self.assertEqual(self.ask("None")["models"], [])

    def test_the_built_in_model_needs_no_download(self):
        choices = self.ask("Built-in")
        self.assertEqual((choices["models"], choices["embedding_provider"]), ([], "builtIn"))
        self.ask("", choices={"models": [], "embedding_provider": "builtIn"})
        self.assertIn("[built-in]", self.prompt)
        self.ask("", env={"EMBEDDING_PROVIDER": "builtIn"})
        self.assertIn("[built-in]", self.prompt)
        self.assertEqual(self.ask("none", env={"EMBEDDING_PROVIDER": "builtIn"})["embedding_provider"], "none")

    def test_a_model_takes_back_an_earlier_none(self):
        choices = self.ask("bge-m3", choices={"models": []}, env={"EMBEDDING_PROVIDER": "none"})
        self.assertEqual((choices["models"], choices["use_model"]), (["bge-m3"], True))
        choices = self.ask("bge-m3", env={"EMBEDDING_PROVIDER": "none"})
        self.assertTrue(choices["use_model"])

    def test_nothing_is_downloaded_without_a_model(self):
        for models, env in (([], {"OLLAMA_EMBED_MODEL": "bge-m3"}), (["bge-m3"], {"EMBEDDING_PROVIDER": "none"}),
                            (["bge-m3"], {"EMBEDDING_PROVIDER": "builtIn"})):
            with mock.patch("state.env_read", return_value=env):
                self.assertEqual(cli.embedding_models({"models": models}), [])


if __name__ == "__main__":
    unittest.main()
