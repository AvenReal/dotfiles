#!/usr/bin/env python3

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SOURCE_SCRIPT = Path(__file__).resolve().parent.parent / "link_config_files.py"


class TestLinkConfigFiles(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.dotfiles_dir = self.root / "dotfiles"
        self.home_dir = self.root / "home"
        self.dotfiles_dir.mkdir()
        self.home_dir.mkdir()

        self.script = self.dotfiles_dir / "link_config_files.py"
        shutil.copy2(SOURCE_SCRIPT, self.script)
        self.script.chmod(0o755)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def run_script(
        self,
        args: list[str],
        stdin_text: str | None = None,
        extra_env: dict[str, str] | None = None,
        cwd: Path | None = None,
    ) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        env["HOME"] = str(self.home_dir)
        env.pop("XDG_CONFIG_HOME", None)
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            [sys.executable, str(self.script), *args],
            input=stdin_text,
            text=True,
            capture_output=True,
            env=env,
            cwd=str(cwd or self.dotfiles_dir),
        )

    def make_repo_folder(
        self,
        name: str,
        dotfile_content: str | None = None,
        dotfile_name: str = ".dotfile",
        files: dict[str, str] | None = None,
    ) -> Path:
        folder = self.dotfiles_dir / name
        folder.mkdir(parents=True, exist_ok=True)
        if dotfile_content is not None:
            (folder / dotfile_name).write_text(dotfile_content, encoding="utf-8")
        for rel_path, content in (files or {"config.conf": "repo=true\n"}).items():
            target = folder / rel_path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        return folder

    # --- CLI options tests ---

    def test_help_options(self) -> None:
        for flag in ("-h", "--help"):
            with self.subTest(flag=flag):
                res = self.run_script([flag])
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assertIn("-y, --yes", res.stdout)
                self.assertIn("-h, --help", res.stdout)
                self.assertIn("<file-or-folder>", res.stdout)

    def test_missing_argument_exits_1(self) -> None:
        res = self.run_script([])
        self.assertEqual(res.returncode, 1)
        self.assertIn("Error:", res.stderr)

    def test_empty_argument_exits_1(self) -> None:
        res = self.run_script([""])
        self.assertEqual(res.returncode, 1)
        self.assertIn("Error:", res.stderr)

    def test_unknown_option_exits_1(self) -> None:
        for flag in ("-x", "--unknown"):
            with self.subTest(flag=flag):
                res = self.run_script([flag, "kitty"])
                self.assertEqual(res.returncode, 1)
                self.assertIn("Error:", res.stderr)

    def test_multiple_targets_exits_1(self) -> None:
        res = self.run_script(["kitty", "fish"])
        self.assertEqual(res.returncode, 1)
        self.assertIn("Error:", res.stderr)

    # --- Symlink creation & path resolution tests ---

    def test_creates_symlink_default_config_dir(self) -> None:
        repo_kitty = self.make_repo_folder(
            "kitty", "path: \ninstall: \ndesktop-environment: \n"
        )
        res = self.run_script(["kitty"])
        self.assertEqual(res.returncode, 0, res.stderr)

        target = self.home_dir / ".config" / "kitty"
        self.assertTrue(target.is_symlink())
        self.assertEqual(os.readlink(target), str(repo_kitty))
        self.assertTrue((repo_kitty / "config.conf").is_file())

    def test_creates_symlink_custom_dotfile_path_exact_folder(self) -> None:
        repo_cargo = self.make_repo_folder(
            ".cargo", "path: ~/.cargo\ninstall: none\ndesktop-environment: \n"
        )
        res = self.run_script([".cargo"])
        self.assertEqual(res.returncode, 0, res.stderr)

        target = self.home_dir / ".cargo"
        self.assertTrue(target.is_symlink())
        self.assertEqual(os.readlink(target), str(repo_cargo))

    def test_creates_symlink_trailing_slash_in_dotfile_path(self) -> None:
        repo_tool = self.make_repo_folder("mytool", "path: ~/custom_dir/\n")
        res = self.run_script(["mytool"])
        self.assertEqual(res.returncode, 0, res.stderr)

        target = self.home_dir / "custom_dir" / "mytool"
        self.assertTrue(target.is_symlink())
        self.assertEqual(os.readlink(target), str(repo_tool))

    def test_creates_symlink_bare_tilde_in_dotfile_path(self) -> None:
        repo_tool = self.make_repo_folder(".myrc_dir", "path: ~\n")
        res = self.run_script([".myrc_dir"])
        self.assertEqual(res.returncode, 0, res.stderr)

        target = self.home_dir / ".myrc_dir"
        self.assertTrue(target.is_symlink())
        self.assertEqual(os.readlink(target), str(repo_tool))

    def test_creates_symlink_quoted_path_with_spaces(self) -> None:
        repo_tool = self.make_repo_folder(
            "spaced", 'path: "~/my configs/spaced"\n'
        )
        res = self.run_script(["spaced"])
        self.assertEqual(res.returncode, 0, res.stderr)

        target = self.home_dir / "my configs" / "spaced"
        self.assertTrue(target.is_symlink())
        self.assertEqual(os.readlink(target), str(repo_tool))

    def test_creates_symlink_existing_parent_dir_in_dotfile_path(self) -> None:
        existing_parent = self.home_dir / "alt_configs"
        existing_parent.mkdir()
        repo_tool = self.make_repo_folder("helix", "path: ~/alt_configs\n")

        res = self.run_script(["helix"])
        self.assertEqual(res.returncode, 0, res.stderr)

        target = existing_parent / "helix"
        self.assertTrue(target.is_symlink())
        self.assertEqual(os.readlink(target), str(repo_tool))

    def test_xdg_config_home_respected(self) -> None:
        custom_xdg = self.root / "xdg_cfg"
        repo_kitty = self.make_repo_folder("kitty", "path: \n")
        res = self.run_script(
            ["kitty"], extra_env={"XDG_CONFIG_HOME": str(custom_xdg)}
        )
        self.assertEqual(res.returncode, 0, res.stderr)

        target = custom_xdg / "kitty"
        self.assertTrue(target.is_symlink())
        self.assertEqual(os.readlink(target), str(repo_kitty))

    def test_dotfiles_plural_metadata_file_supported(self) -> None:
        repo_zed = self.make_repo_folder(
            "zed", "path: ~/zed_target\n", dotfile_name=".dotfiles"
        )
        res = self.run_script(["zed"])
        self.assertEqual(res.returncode, 0, res.stderr)

        target = self.home_dir / "zed_target" / "zed"
        self.assertTrue(target.is_symlink())
        self.assertEqual(os.readlink(target), str(repo_zed))

    def test_single_files_and_dotfiles_map(self) -> None:
        bashrc = self.dotfiles_dir / ".bashrc"
        bashrc.write_text("# bashrc\n", encoding="utf-8")
        starship = self.dotfiles_dir / "starship.toml"
        starship.write_text("add_newline = false\n", encoding="utf-8")
        custom_file = self.dotfiles_dir / "custom.conf"
        custom_file.write_text("x=1\n", encoding="utf-8")
        (self.dotfiles_dir / ".dotfiles_map").write_text(
            "custom.conf: ~/mapped/custom.conf\n", encoding="utf-8"
        )

        self.assertEqual(self.run_script([".bashrc"]).returncode, 0)
        self.assertEqual(
            os.readlink(self.home_dir / ".bashrc"), str(bashrc)
        )

        self.assertEqual(self.run_script(["starship.toml"]).returncode, 0)
        self.assertEqual(
            os.readlink(self.home_dir / ".config" / "starship.toml"),
            str(starship),
        )

        self.assertEqual(self.run_script(["custom.conf"]).returncode, 0)
        self.assertEqual(
            os.readlink(self.home_dir / "mapped" / "custom.conf"),
            str(custom_file),
        )

    def test_input_variants_trailing_slash_dot_abs_and_dest_path(self) -> None:
        repo_kitty = self.make_repo_folder("kitty", "path: \n")
        target = self.home_dir / ".config" / "kitty"

        # 1. Trailing slash
        res = self.run_script(["kitty/"])
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(os.readlink(target), str(repo_kitty))
        target.unlink()

        # 2. ./kitty from dotfiles_dir
        res = self.run_script(["./kitty"])
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(os.readlink(target), str(repo_kitty))
        target.unlink()

        # 3. Absolute path in dotfiles repo from outside cwd
        res = self.run_script([str(repo_kitty)], cwd=self.home_dir)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(os.readlink(target), str(repo_kitty))
        target.unlink()

        # 4. Destination path (~/.config/kitty)
        res = self.run_script(["~/.config/kitty"], cwd=self.home_dir)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(os.readlink(target), str(repo_kitty))

    # --- Deletion & confirmation tests ---

    def test_existing_folder_aborts_on_no_or_empty_or_eof(self) -> None:
        self.make_repo_folder("kitty", "path: \n")
        target = self.home_dir / ".config" / "kitty"
        target.mkdir(parents=True)
        old_file = target / "old.conf"
        old_file.write_text("keep me\n", encoding="utf-8")

        for reply in ("n\n", "no\n", "\n", ""):
            with self.subTest(reply=repr(reply)):
                res = self.run_script(["kitty"], stdin_text=reply)
                self.assertEqual(res.returncode, 1)
                self.assertFalse(target.is_symlink())
                self.assertTrue(target.is_dir())
                self.assertEqual(old_file.read_text(encoding="utf-8"), "keep me\n")

    def test_existing_folder_deleted_and_symlinked_on_yes_prompt(self) -> None:
        repo_kitty = self.make_repo_folder("kitty", "path: \n")
        target = self.home_dir / ".config" / "kitty"
        nested = target / "subdir"
        nested.mkdir(parents=True)
        (nested / "old.conf").write_text("old\n", encoding="utf-8")

        res = self.run_script(["kitty"], stdin_text="y\n")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue(target.is_symlink())
        self.assertEqual(os.readlink(target), str(repo_kitty))
        self.assertTrue((target / "config.conf").is_file())
        self.assertFalse((target / "subdir").exists())

    def test_existing_folder_deleted_with_yes_flag_before_or_after(self) -> None:
        repo_kitty = self.make_repo_folder("kitty", "path: \n")
        target = self.home_dir / ".config" / "kitty"

        for args in (["-y", "kitty"], ["--yes", "kitty"], ["kitty", "-y"]):
            with self.subTest(args=args):
                if target.is_symlink():
                    target.unlink()
                target.mkdir(parents=True, exist_ok=True)
                (target / "stale.txt").write_text("stale\n", encoding="utf-8")

                # Empty stdin ensures no prompt was required
                res = self.run_script(args, stdin_text="")
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assertTrue(target.is_symlink())
                self.assertEqual(os.readlink(target), str(repo_kitty))

    def test_existing_file_deleted_with_confirmation(self) -> None:
        repo_kitty = self.make_repo_folder("kitty", "path: \n")
        target = self.home_dir / ".config" / "kitty"
        target.parent.mkdir(parents=True)
        target.write_text("old regular file\n", encoding="utf-8")

        res_no = self.run_script(["kitty"], stdin_text="n\n")
        self.assertEqual(res_no.returncode, 1)
        self.assertFalse(target.is_symlink())
        self.assertTrue(target.is_file())

        res_yes = self.run_script(["kitty"], stdin_text="yes\n")
        self.assertEqual(res_yes.returncode, 0, res_yes.stderr)
        self.assertTrue(target.is_symlink())
        self.assertEqual(os.readlink(target), str(repo_kitty))

    def test_idempotent_when_already_symlinked_to_repo(self) -> None:
        repo_kitty = self.make_repo_folder("kitty", "path: \n")
        target = self.home_dir / ".config" / "kitty"
        target.parent.mkdir(parents=True)
        os.symlink(str(repo_kitty), str(target))

        res = self.run_script(["kitty"], stdin_text="")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("already symlinked", res.stdout)
        self.assertTrue(target.is_symlink())
        self.assertEqual(os.readlink(target), str(repo_kitty))

    def test_existing_symlink_pointing_elsewhere_prompts_and_preserves_other_dir(self) -> None:
        repo_kitty = self.make_repo_folder("kitty", "path: \n")
        other_dir = self.root / "other_kitty"
        other_dir.mkdir()
        (other_dir / "precious.txt").write_text("keep\n", encoding="utf-8")

        target = self.home_dir / ".config" / "kitty"
        target.parent.mkdir(parents=True)
        os.symlink(str(other_dir), str(target))

        # Declining leaves existing symlink intact
        res_no = self.run_script(["kitty"], stdin_text="n\n")
        self.assertEqual(res_no.returncode, 1)
        self.assertEqual(os.readlink(target), str(other_dir))

        # Confirming replaces symlink without touching other_dir
        res_yes = self.run_script(["-y", "kitty"])
        self.assertEqual(res_yes.returncode, 0, res_yes.stderr)
        self.assertEqual(os.readlink(target), str(repo_kitty))
        self.assertEqual((other_dir / "precious.txt").read_text(encoding="utf-8"), "keep\n")

    def test_broken_symlink_pointing_elsewhere_replaced_with_confirmation(self) -> None:
        repo_kitty = self.make_repo_folder("kitty", "path: \n")
        target = self.home_dir / ".config" / "kitty"
        target.parent.mkdir(parents=True)
        os.symlink("/nonexistent/old/kitty", str(target))

        res_no = self.run_script(["kitty"], stdin_text="n\n")
        self.assertEqual(res_no.returncode, 1)
        self.assertEqual(os.readlink(target), "/nonexistent/old/kitty")

        res_yes = self.run_script(["-y", "kitty"])
        self.assertEqual(res_yes.returncode, 0, res_yes.stderr)
        self.assertEqual(os.readlink(target), str(repo_kitty))

    # --- Safety guards & error handling ---

    def test_nonexistent_target_fails(self) -> None:
        res = self.run_script(["does_not_exist"])
        self.assertEqual(res.returncode, 1)
        self.assertIn("not found", res.stderr)

    def test_ignored_and_invalid_targets_fail(self) -> None:
        (self.dotfiles_dir / ".git").mkdir()
        (self.dotfiles_dir / "tests").mkdir()
        for bad in (".", "..", "/", ".git", "tests"):
            with self.subTest(bad=bad):
                res = self.run_script(["-y", bad])
                self.assertEqual(res.returncode, 1)

    def test_self_conflict_guard_does_not_delete_repo_item(self) -> None:
        repo_self = self.make_repo_folder(
            "selfref", f"path: {self.dotfiles_dir / 'selfref'}\n"
        )
        res = self.run_script(["-y", "selfref"])
        self.assertEqual(res.returncode, 1)
        self.assertTrue((repo_self / "config.conf").is_file())

    def test_parent_conflict_guard_does_not_delete_repo(self) -> None:
        repo_item = self.make_repo_folder(
            "nested", f"path: {self.dotfiles_dir}\n"
        )
        # Note: get_target_destination(nested, dotfiles_dir) -> dotfiles_dir/nested
        # which equals repo_item itself
        res = self.run_script(["-y", "nested"])
        self.assertEqual(res.returncode, 1)
        self.assertTrue((repo_item / "config.conf").is_file())

    def test_child_inside_repo_conflict_guard(self) -> None:
        repo_item = self.make_repo_folder(
            "mytool", f"path: {self.dotfiles_dir / 'mytool' / 'nested' / 'mytool'}\n"
        )
        res = self.run_script(["-y", "mytool"])
        self.assertEqual(res.returncode, 1)
        self.assertIn("conflicts", res.stderr)
        self.assertFalse((repo_item / "nested").exists())

    def test_cli_strict_parity_rejects_abbreviations_clusters_and_bad_before_help(self) -> None:
        self.make_repo_folder("kitty", "path: \n")
        target = self.home_dir / ".config" / "kitty"
        target.mkdir(parents=True)

        for args in (
            ["--ye", "kitty"],
            ["--he"],
            ["-yh"],
            ["--bad", "-h"],
            ["--", "kitty"],
        ):
            with self.subTest(args=args):
                res = self.run_script(args)
                self.assertEqual(res.returncode, 1)
                self.assertIn("Error:", res.stderr)
                self.assertFalse(target.is_symlink())

        res_help_after = self.run_script(["kitty", "-h"])
        self.assertEqual(res_help_after.returncode, 0, res_help_after.stderr)
        self.assertIn("Usage:", res_help_after.stdout)

    def test_relative_destination_path_from_home_cwd(self) -> None:
        repo_kitty = self.make_repo_folder("kitty", "path: \n")
        target = self.home_dir / ".config" / "kitty"
        target.mkdir(parents=True)

        res = self.run_script(["-y", ".config/kitty"], cwd=self.home_dir)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue(target.is_symlink())
        self.assertEqual(os.readlink(target), str(repo_kitty))

    def test_nested_repo_key_with_empty_and_custom_dotfile_path(self) -> None:
        repo_sub1 = self.make_repo_folder("app/sub1", "path: \n")
        res1 = self.run_script(["app/sub1"])
        self.assertEqual(res1.returncode, 0, res1.stderr)
        target1 = self.home_dir / ".config" / "app" / "sub1"
        self.assertTrue(target1.is_symlink())
        self.assertEqual(os.readlink(target1), str(repo_sub1))

        repo_sub2 = self.make_repo_folder("app/sub2", "path: ~/custom/sub2\n")
        # Resolve by destination path as well
        res2 = self.run_script(["~/custom/sub2"])
        self.assertEqual(res2.returncode, 0, res2.stderr)
        target2 = self.home_dir / "custom" / "sub2"
        self.assertTrue(target2.is_symlink())
        self.assertEqual(os.readlink(target2), str(repo_sub2))

    def test_permission_error_reported_cleanly(self) -> None:
        if os.geteuid() == 0:
            self.skipTest("Root bypasses directory permissions")
        self.make_repo_folder("kitty", "path: \n")
        cfg_dir = self.home_dir / ".config"
        cfg_dir.mkdir(parents=True)
        target = cfg_dir / "kitty"
        target.mkdir()
        (target / "locked.txt").write_text("x\n", encoding="utf-8")
        target.chmod(0o555)
        try:
            res = self.run_script(["-y", "kitty"])
            self.assertEqual(res.returncode, 1)
            self.assertIn("Error:", res.stderr)
        finally:
            target.chmod(0o755)

    def test_keyboard_interrupt_in_confirm_deletion_aborts(self) -> None:
        import importlib.util
        from unittest.mock import patch

        spec = importlib.util.spec_from_file_location("link_config_files", self.script)
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        with patch("builtins.input", side_effect=KeyboardInterrupt):
            self.assertFalse(mod.confirm_deletion(self.home_dir / ".config" / "kitty"))


if __name__ == "__main__":
    unittest.main()
