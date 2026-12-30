"""CalculiX is found in the main folder when the code runs from a linked Git worktree."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from modules.m8_cae_prep import ccx_runner


class TestSolverLookup(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.main = Path(temp.name) / "main"
        self.tree = self.main / ".worktrees" / "one"
        self.tree.mkdir(parents=True)
        (self.tree / ".git").write_text(f"gitdir: {(self.main / '.git/worktrees/one').as_posix()}\n", encoding="utf-8")

    def find(self, root):
        with patch.object(ccx_runner, "ROOT", root), patch.dict("os.environ", {"CCX_BIN": ""}), \
             patch("modules.m8_cae_prep.ccx_runner.shutil.which", return_value=None):
            return ccx_runner.find_ccx_binary()

    def install(self, root):
        path = root / ".tools" / "calculix-2.24" / "ccx_i4.exe"
        path.parent.mkdir(parents=True)
        path.touch()
        return str(path)

    def test_the_main_folder_serves_its_worktree_and_an_own_copy_comes_first(self):
        self.assertIsNone(self.find(self.tree))
        main = self.install(self.main)
        self.assertEqual(Path(self.find(self.tree)), Path(main))
        own = self.install(self.tree)
        self.assertEqual(self.find(self.tree), own)

    def test_another_kind_of_git_file_is_ignored(self):
        self.install(self.main)
        (self.tree / ".git").write_text("gitdir: ../../.git/modules/one\n", encoding="utf-8")
        self.assertIsNone(self.find(self.tree))


if __name__ == "__main__":
    unittest.main()
