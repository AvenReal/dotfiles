#!/usr/bin/env python3

import os
import shutil
import sys
from pathlib import Path
from typing import Iterator, Optional, TextIO, Tuple

IGNORED_DIRS = {".git", "__packages__", "tests"}


class CLIError(Exception):
    pass


def get_dotfiles_dir() -> Path:
    return Path(os.path.abspath(__file__)).parent


def get_home_dir() -> Path:
    home_env = os.environ.get("HOME")
    if home_env:
        return Path(home_env)
    return Path.home()


def get_config_dir(home_dir: Path) -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg:
        return Path(xdg)
    return home_dir / ".config"


def expand_tilde(raw: str, home_dir: Path) -> str:
    home_str = str(home_dir).rstrip("/")
    if raw == "~":
        return str(home_dir)
    if raw.startswith("~/"):
        return f"{home_str}/{raw[2:]}"
    if raw.startswith("~"):
        return f"{home_str}{raw[1:]}" if home_str else f"/{raw[1:]}"
    return raw


def strip_surrounding_quotes(val: str) -> str:
    if len(val) >= 2 and (
        (val.startswith('"') and val.endswith('"'))
        or (val.startswith("'") and val.endswith("'"))
    ):
        return val[1:-1]
    return val


def get_dotfile_property(dotfile: Path, prop_name: str) -> str:
    if not dotfile.is_file():
        return ""
    target_prop = prop_name.lower()
    with dotfile.open("r", encoding="utf-8", errors="replace") as f:
        for line in f:
            if ":" not in line:
                continue
            key, val = line.split(":", 1)
            if key.strip().lower() == target_prop:
                return val.strip()
    return ""


def find_dotfile(repo_item: Path) -> Optional[Path]:
    if not repo_item.is_dir():
        return None
    for name in (".dotfile", ".dotfiles"):
        candidate = repo_item / name
        if candidate.is_file():
            return candidate
    return None


def get_target_destination(
    folder_name: str, raw_path: str, config_dir: Path, home_dir: Path
) -> Path:
    cleaned = strip_surrounding_quotes(raw_path.strip())
    if not cleaned:
        return Path(os.path.normpath(config_dir / folder_name))

    expanded = expand_tilde(cleaned, home_dir)

    if expanded == str(home_dir):
        return Path(os.path.normpath(home_dir / folder_name))

    if expanded.endswith("/"):
        base = expanded.rstrip("/") or "/"
        return Path(os.path.normpath(os.path.join(base, folder_name)))

    expanded_path = Path(expanded)
    leaf_name = Path(folder_name).name
    if expanded_path.is_dir() and expanded_path.name != leaf_name:
        return Path(os.path.normpath(expanded_path / folder_name))
    if expanded_path.name == leaf_name:
        return Path(os.path.normpath(expanded_path))
    return Path(os.path.normpath(expanded_path / folder_name))


def lookup_map_by_key(map_file: Path, key: str) -> str:
    if not map_file.is_file():
        return ""
    prefix = f"{key}: "
    with map_file.open("r", encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.rstrip("\r\n")
            if line.startswith(prefix):
                return line[len(prefix) :]
    return ""


def lookup_map_by_value(map_file: Path, val: str) -> str:
    if not map_file.is_file():
        return ""
    suffix = f": {val}"
    with map_file.open("r", encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.rstrip("\r\n")
            if line.endswith(suffix):
                return line[: -len(suffix)]
    return ""


def is_ignored_dir_name(name: str) -> bool:
    return name in IGNORED_DIRS or name.startswith("test_")


def iter_dotfile_dirs(dotfiles_dir: Path) -> Iterator[Path]:
    for root, dirs, files in os.walk(dotfiles_dir):
        root_path = Path(root)
        if root_path == dotfiles_dir:
            dirs[:] = sorted(d for d in dirs if not is_ignored_dir_name(d))
            continue
        if ".dotfile" in files or ".dotfiles" in files:
            dirs[:] = []
            yield root_path
        else:
            dirs[:] = sorted(d for d in dirs if d != ".git")


def normalize_input(target_arg: str, home_dir: Path) -> str:
    value = target_arg
    while len(value) > 1 and value.endswith("/"):
        value = value[:-1]
    return expand_tilde(value, home_dir)


def resolve_key_and_target(
    normalized_input: str,
    dotfiles_dir: Path,
    config_dir: Path,
    home_dir: Path,
    map_file: Path,
) -> Tuple[str, Optional[Path]]:
    key = ""
    target_path: Optional[Path] = None

    rel_candidate = os.path.normpath(normalized_input)
    if (
        not os.path.isabs(normalized_input)
        and rel_candidate not in (".", "..")
        and not rel_candidate.startswith("..")
    ):
        candidate_in_repo = dotfiles_dir / rel_candidate
        if os.path.lexists(candidate_in_repo):
            key = rel_candidate

    if not key and (
        os.path.isabs(normalized_input) or normalized_input.startswith(("./", "../"))
    ):
        dotfiles_prefix = str(dotfiles_dir) + os.sep
        abs_input = os.path.abspath(normalized_input)
        if abs_input.startswith(dotfiles_prefix):
            rel = abs_input[len(dotfiles_prefix) :]
            if rel and rel not in (".", ".."):
                key = rel
        elif not os.path.islink(normalized_input):
            real_dotfiles = os.path.realpath(dotfiles_dir)
            real_prefix = real_dotfiles + os.sep
            real_input = os.path.realpath(normalized_input)
            if real_input.startswith(real_prefix):
                rel = real_input[len(real_prefix) :]
                if rel and rel not in (".", ".."):
                    key = rel

    if not key and os.path.islink(normalized_input):
        resolved_link = Path(os.path.realpath(normalized_input))
        resolved_dotfiles = Path(os.path.realpath(dotfiles_dir))
        try:
            rel_path = resolved_link.relative_to(resolved_dotfiles)
            if str(rel_path) != ".":
                key = str(rel_path)
                target_path = Path(os.path.abspath(normalized_input))
        except ValueError:
            pass

    abs_normalized = os.path.abspath(normalized_input)

    if not key:
        for entry in iter_dotfile_dirs(dotfiles_dir):
            rel_name = str(entry.relative_to(dotfiles_dir))
            dotfile = find_dotfile(entry)
            if dotfile is not None:
                raw_path = get_dotfile_property(dotfile, "path")
                dest = get_target_destination(rel_name, raw_path, config_dir, home_dir)
                if str(dest) == abs_normalized:
                    key = rel_name
                    target_path = dest
                    break

    if not key:
        map_val = lookup_map_by_key(map_file, normalized_input)
        if map_val:
            key = normalized_input
            target_path = Path(os.path.normpath(expand_tilde(map_val, home_dir)))

    if not key:
        portable_input = abs_normalized
        home_str = str(home_dir).rstrip("/")
        home_prefix = home_str + "/"
        if abs_normalized.startswith(home_prefix):
            portable_input = "~/" + abs_normalized[len(home_prefix) :]
        map_key = lookup_map_by_value(map_file, portable_input)
        if map_key:
            key = map_key
            target_path = Path(
                os.path.normpath(expand_tilde(portable_input, home_dir))
            )

    return key, target_path


def resolve_target_path(
    key: str,
    repo_item: Path,
    initial_target: Optional[Path],
    config_dir: Path,
    home_dir: Path,
    map_file: Path,
) -> Path:
    if initial_target is not None:
        return initial_target

    dotfile = find_dotfile(repo_item)
    if dotfile is not None:
        raw_path = get_dotfile_property(dotfile, "path")
        return get_target_destination(key, raw_path, config_dir, home_dir)

    map_val = lookup_map_by_key(map_file, key)
    if map_val:
        return Path(os.path.normpath(expand_tilde(map_val, home_dir)))

    cfg_candidate = config_dir / key
    if cfg_candidate.is_symlink() and Path(os.path.realpath(cfg_candidate)) == Path(
        os.path.realpath(repo_item)
    ):
        return cfg_candidate

    home_candidate = home_dir / key
    if home_candidate.is_symlink() and Path(os.path.realpath(home_candidate)) == Path(
        os.path.realpath(repo_item)
    ):
        return home_candidate

    if key.startswith("."):
        return home_candidate

    return cfg_candidate


def points_to_same_target(symlink_path: Path, repo_item: Path) -> bool:
    try:
        link_dest = os.readlink(symlink_path)
    except OSError:
        return False

    if link_dest == str(repo_item):
        return True

    abs_link_dest = os.path.normpath(
        os.path.join(str(symlink_path.parent), link_dest)
        if not os.path.isabs(link_dest)
        else link_dest
    )
    if abs_link_dest == os.path.normpath(str(repo_item)):
        return True

    if os.path.exists(symlink_path) and os.path.exists(repo_item):
        return os.path.realpath(symlink_path) == os.path.realpath(repo_item)

    return False


def confirm_deletion(target_path: Path) -> bool:
    try:
        answer = input(f"Do you want to delete '{target_path}'? [y/N]: ")
    except (EOFError, KeyboardInterrupt):
        print("", file=sys.stderr)
        return False
    return answer.strip().lower() in {"y", "yes"}


def delete_existing_target(target_path: Path) -> None:
    if target_path.is_symlink():
        target_path.unlink()
    elif target_path.is_dir():
        shutil.rmtree(target_path)
    else:
        target_path.unlink()


def print_help(prog: str) -> None:
    print(f"Usage: {prog} [-y] <file-or-folder>")
    print("")
    print(
        "Creates a symbolic link for a configuration file or folder from the dotfiles"
    )
    print(
        "repository at its target location (specified by .dotfile or ~/.config/), deleting"
    )
    print("any existing file or folder there after confirmation.")
    print("")
    print("Options:")
    print(
        "  -y, --yes    Delete existing target file/folder without confirmation prompt."
    )
    print("  -h, --help   Show this help message.")
    print("")
    print("Examples:")
    print(f"  {prog} kitty                   # Symlinks kitty to ~/.config/kitty")
    print(f"  {prog} .cargo                  # Symlinks .cargo to ~/.cargo")
    print(
        f"  {prog} -y starship.toml        # Deletes existing target without prompt"
    )


def parse_cli_args(
    argv: list[str], prog: str
) -> Optional[Tuple[bool, str]]:
    assume_yes = False
    target_arg: Optional[str] = None

    for arg in argv:
        if arg in ("-h", "--help"):
            print_help(prog)
            return None
        if arg in ("-y", "--yes"):
            assume_yes = True
            continue
        if arg.startswith("-"):
            print(f"Error: Unknown option '{arg}'.", file=sys.stderr)
            print(
                f"Run '{prog} --help' for details and examples.",
                file=sys.stderr,
            )
            raise CLIError()
        if target_arg is None:
            target_arg = arg
        else:
            print(
                f"Error: Unexpected multiple targets provided ('{target_arg}' and '{arg}').",
                file=sys.stderr,
            )
            raise CLIError()

    if target_arg is None or not target_arg.strip():
        print(f"Usage: {prog} [-y] <file-or-folder>", file=sys.stderr)
        if target_arg is None:
            print(
                "Error: Missing required <file-or-folder> argument.",
                file=sys.stderr,
            )
        else:
            print(
                "Error: Target '<file-or-folder>' must not be empty.",
                file=sys.stderr,
            )
        print(
            f"Run '{prog} --help' for details and examples.",
            file=sys.stderr,
        )
        raise CLIError()

    return assume_yes, target_arg


def main(argv: Optional[list[str]] = None) -> int:
    prog = os.path.basename(sys.argv[0]) or "link_config_files.sh"
    raw_argv = sys.argv[1:] if argv is None else argv
    try:
        parsed = parse_cli_args(raw_argv, prog)
    except CLIError:
        return 1
    if parsed is None:
        return 0
    assume_yes, target_arg = parsed

    dotfiles_dir = get_dotfiles_dir()
    home_dir = get_home_dir()
    config_dir = get_config_dir(home_dir)
    map_file = dotfiles_dir / ".dotfiles_map"

    normalized_input = normalize_input(target_arg, home_dir)
    if normalized_input in {".", "..", "/"}:
        print(f"Error: Invalid target '{target_arg}'.", file=sys.stderr)
        return 1

    key, initial_target = resolve_key_and_target(
        normalized_input, dotfiles_dir, config_dir, home_dir, map_file
    )

    if not key or is_ignored_dir_name(Path(key).parts[0]):
        print(
            f"Error: Target '{target_arg}' not found in dotfiles repository or mapping.",
            file=sys.stderr,
        )
        return 1

    repo_item = dotfiles_dir / key
    if not os.path.lexists(repo_item):
        print(
            f"Error: Item '{repo_item}' does not exist in the dotfiles repository.",
            file=sys.stderr,
        )
        return 1

    target_path = resolve_target_path(
        key, repo_item, initial_target, config_dir, home_dir, map_file
    )

    # Guard: already symlinked to the right target
    if target_path.is_symlink() and points_to_same_target(target_path, repo_item):
        print(f"'{target_path}' is already symlinked to '{repo_item}'.")
        return 0

    # Guard: prevent deleting repo_item itself, a parent containing repo_item, or a child inside repo_item
    if not target_path.is_symlink():
        resolved_repo = Path(os.path.realpath(repo_item))
        resolved_target = Path(os.path.realpath(target_path))
        if (
            resolved_repo == resolved_target
            or resolved_repo.is_relative_to(resolved_target)
            or resolved_target.is_relative_to(resolved_repo)
        ):
            print(
                f"Error: Target '{target_path}' conflicts with repository item '{repo_item}'.",
                file=sys.stderr,
            )
            return 1

    print(f"Source (in dotfiles): {repo_item}")
    print(f"Symlink destination:  {target_path}")

    try:
        if os.path.lexists(target_path):
            kind = (
                "symlink"
                if target_path.is_symlink()
                else ("folder" if target_path.is_dir() else "file")
            )
            print(f"Warning: Existing {kind} '{target_path}' already exists.")
            if assume_yes:
                print(f"Deleting existing {kind} (-y specified)...")
            else:
                if not confirm_deletion(target_path):
                    print("Aborted by user. No files were modified.", file=sys.stderr)
                    return 1
                print(f"Deleting '{target_path}'...")
            delete_existing_target(target_path)

        target_path.parent.mkdir(parents=True, exist_ok=True)
        print(f"Creating symlink: {target_path} -> {repo_item}")
        os.symlink(str(repo_item), str(target_path))
    except OSError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(f"Done! Successfully symlinked {target_path} -> {repo_item}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
