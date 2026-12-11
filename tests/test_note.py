from __future__ import annotations

import json
import os
import re
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from typing import Optional
from unittest.mock import patch

try:
    import typer
    from typer.testing import CliRunner
    from tools import note
except ModuleNotFoundError as exc:  # pragma: no cover - env-dependent
    typer = None  # type: ignore[assignment]
    CliRunner = None  # type: ignore[assignment]
    note = None  # type: ignore[assignment]
    _IMPORT_ERROR = exc
else:
    _IMPORT_ERROR = None


# Rich help styles each piece of a flag (`--open`) in its own span on CI.
_ANSI_ESCAPE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")


@unittest.skipIf(note is None, f"Missing dependency: {_IMPORT_ERROR}")
class NoteToolTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp_dir = tempfile.TemporaryDirectory()
        self.temp_path = Path(self._temp_dir.name)
        self.notes_root = self.temp_path / "Documents" / "note"
        self.config_path = self.temp_path / "note.defaults.json"
        self._original_config_path = note._DEFAULT_NOTE_CONFIG_PATH
        note._DEFAULT_NOTE_CONFIG_PATH = str(self.config_path)
        self.addCleanup(self._temp_dir.cleanup)

    def tearDown(self) -> None:
        note._DEFAULT_NOTE_CONFIG_PATH = self._original_config_path

    def _write_config(self, **overrides: object) -> None:
        payload = note._default_note_config_payload()
        payload["notes_dir"] = str(self.notes_root)
        payload.update(overrides)
        self.config_path.write_text(json.dumps(payload), encoding="utf-8")

    def test_ensure_config_creates_loadable_defaults_without_overwriting(self) -> None:
        self.assertTrue(note._ensure_note_config_file(str(self.config_path)))
        self.assertFalse(note._ensure_note_config_file(str(self.config_path)))

        loaded = note._load_note_config(str(self.config_path))
        self.assertEqual(loaded["notes_dir"], "~/Documents/notes")
        self.assertIsNone(loaded["editor"])
        self.assertIsNone(loaded["browser"])
        self.assertTrue(loaded["add_title_heading"])

    def test_load_config_merges_partial_values_and_rejects_unknown_keys(self) -> None:
        self.config_path.write_text(
            json.dumps(
                {
                    "editor": "code --wait",
                    "browser": 'open -a "Google Chrome" %s',
                }
            ),
            encoding="utf-8",
        )
        loaded = note._load_note_config(str(self.config_path))
        self.assertEqual(loaded["editor"], "code --wait")
        self.assertEqual(loaded["browser"], 'open -a "Google Chrome" %s')
        self.assertEqual(loaded["notes_dir"], "~/Documents/notes")

        self.config_path.write_text(json.dumps({"unknown": True}), encoding="utf-8")
        with self.assertRaises(typer.BadParameter):
            note._load_note_config(str(self.config_path))

    def test_normalize_title_is_cross_platform_safe(self) -> None:
        self.assertEqual(note._normalize_title("  API / Design: Review?  "), "api-design-review")
        self.assertEqual(note._normalize_title("會議 記錄"), "會議-記錄")
        with self.assertRaises(typer.BadParameter):
            note._normalize_title("***")

    def test_create_note_adds_heading_and_avoids_overwrite(self) -> None:
        self.notes_root.mkdir(parents=True)
        now = datetime(2026, 7, 25, 16, 0, 0)

        first = note._create_note(self.notes_root, "Project Ideas", True, now)
        second = note._create_note(self.notes_root, "Project Ideas", True, now)

        self.assertEqual(first.name, "20260725-160000_project-ideas.md")
        self.assertEqual(second.name, "20260725-160000_project-ideas-2.md")
        self.assertEqual(first.read_text(encoding="utf-8"), "# Project Ideas\n\n")

    def test_cli_creates_note_in_nested_subfolder_and_opens_it(self) -> None:
        self._write_config(editor="test-editor")
        opened: list[Path] = []

        with patch("tools.note._open_in_editor", side_effect=lambda path, _editor: opened.append(path)):
            result = CliRunner().invoke(
                note.app,
                ["--new", "API decision", "-f", "work/backend"],
            )

        self.assertEqual(result.exit_code, 0, result.output)
        created = list((self.notes_root / "work" / "backend").glob("*.md"))
        self.assertEqual(len(created), 1)
        self.assertRegex(created[0].name, r"^\d{8}-\d{6}_api-decision\.md$")
        self.assertEqual(created[0].read_text(encoding="utf-8"), "# API decision\n\n")
        self.assertEqual(opened, created)

    def test_cli_respects_disabled_title_heading(self) -> None:
        self._write_config(add_title_heading=False)

        with patch("tools.note._open_in_editor"):
            result = CliRunner().invoke(note.app, ["--new", "Empty body"])

        self.assertEqual(result.exit_code, 0, result.output)
        created = next(self.notes_root.glob("*.md"))
        self.assertEqual(created.read_text(encoding="utf-8"), "")

    def test_note_label_drops_timestamp_and_keeps_disambiguator(self) -> None:
        self.assertEqual(note._note_label(Path("20260725-160000_project-ideas.md")), "project-ideas")
        self.assertEqual(
            note._note_label(Path("20260725-160000_project-ideas-2.md")),
            "project-ideas-2",
        )
        self.assertEqual(note._note_label(Path("readme.md")), "readme.md")

    def test_display_folder_shortens_home_and_keeps_outside_paths(self) -> None:
        inside_home = Path.home() / "lf-note-display-test"
        outside = Path("/tmp/lf-notes-outside")

        self.assertEqual(note._display_folder(inside_home), "~/lf-note-display-test/")
        self.assertEqual(
            note._display_folder(outside),
            f"{outside.resolve(strict=False).as_posix()}/",
        )

    def test_recursive_list_is_a_sorted_tree_of_short_names(self) -> None:
        self._write_config()
        (self.notes_root / "work").mkdir(parents=True)
        (self.notes_root / "personal").mkdir()
        (self.notes_root / "work" / "20260723-080000_older.md").write_text("", encoding="utf-8")
        (self.notes_root / "work" / "20260725-160000_api-review.md").write_text("", encoding="utf-8")
        (self.notes_root / "personal" / "20260724-090000_shopping.md").write_text("", encoding="utf-8")
        expected = [
            note._display_folder(self.notes_root),
            "├── personal/",
            "│   └── shopping",
            "└── work/",
            "    ├── api-review",
            "    └── older",
        ]

        listed = CliRunner().invoke(note.app, ["--list"])
        with patch("tools.note._browse_directory") as browse:
            bare = CliRunner().invoke(note.app, [])

        self.assertEqual(listed.exit_code, 0, listed.output)
        self.assertEqual(listed.output.strip().splitlines(), expected)
        self.assertEqual(bare.exit_code, 0, bare.output)
        self.assertEqual(
            bare.output.strip().splitlines(),
            [
                note._display_folder(self.notes_root),
                "├── personal/",
                "└── work/",
            ],
        )
        self.assertNotIn("shopping", bare.output)
        self.assertNotIn("api-review", bare.output)
        browse.assert_not_called()

    def test_tree_shows_date_only_when_short_names_collide(self) -> None:
        self._write_config()
        work = self.notes_root / "work"
        work.mkdir(parents=True)
        for name in (
            "20260726-100000_api-review.md",
            "20260726-090000_api-review.md",
            "20260725-160000_api-review.md",
            "20260723-080000_older.md",
        ):
            (work / name).write_text("", encoding="utf-8")

        result = CliRunner().invoke(note.app, ["-f", "work"])

        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(
            result.output.strip().splitlines(),
            [
                note._display_folder(work),
                "├── api-review  2026-07-26 10:00:00",
                "├── api-review  2026-07-26 09:00:00",
                "├── api-review  2026-07-25",
                "└── older",
            ],
        )

    def test_tree_keeps_filename_without_timestamp_prefix(self) -> None:
        self._write_config()
        folder = self.notes_root / "scratch"
        folder.mkdir(parents=True)
        (folder / "readme.md").write_text("", encoding="utf-8")

        result = CliRunner().invoke(note.app, ["-f", "scratch"])

        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(
            result.output.strip().splitlines(),
            [note._display_folder(folder), "└── readme.md"],
        )

    def test_colliding_names_without_timestamp_show_filename(self) -> None:
        self.notes_root.mkdir(parents=True)
        first = self.notes_root / "20260725-160000_api-review.md"
        second = self.notes_root / "20260726-160000_api-review.md"
        first.write_text("", encoding="utf-8")
        second.write_text("", encoding="utf-8")

        with patch("tools.note._note_timestamp", return_value=None):
            display = note._direct_note_display_names([first, second])

        self.assertEqual(display[first], ("api-review", first.name))
        self.assertEqual(display[second], ("api-review", second.name))

    def test_listing_row_styles(self) -> None:
        from rich.style import Style

        root = note._root_label(Path.home() / "lf-note-display-test")
        folder = note._folder_label("work")
        title = note._note_row("api-review", None)
        dated = note._note_row("api-review", "2026-07-25")

        def as_style(style: object) -> Style:
            return style if isinstance(style, Style) else Style.parse(str(style))

        self.assertEqual(root.plain, "~/lf-note-display-test/")
        self.assertEqual(as_style(root.style), Style(bold=True))
        self.assertEqual(folder.plain, "work/")
        self.assertEqual(as_style(folder.style), Style.parse("bold cyan"))
        self.assertEqual(title.plain, "api-review")
        self.assertEqual(as_style(title.style), Style.parse("green"))
        self.assertEqual(dated.plain, "api-review  2026-07-25")
        title_span, date_span = dated.spans
        self.assertEqual(title_span.start, 0)
        self.assertEqual(title_span.end, len("api-review"))
        self.assertEqual(as_style(title_span.style), Style.parse("green"))
        self.assertEqual(date_span.start, len("api-review"))
        self.assertEqual(date_span.end, len(dated.plain))
        self.assertEqual(as_style(date_span.style), Style.parse("dim"))

    def test_bare_list_shows_empty_folders_and_hides_other_files(self) -> None:
        self._write_config()
        (self.notes_root / "archive").mkdir(parents=True)
        (self.notes_root / "work").mkdir()
        (self.notes_root / "ignore.txt").write_text("x", encoding="utf-8")
        (self.notes_root / "work" / "20260725-160000_api-review.md").write_text("", encoding="utf-8")

        bare = CliRunner().invoke(note.app, [])
        listed = CliRunner().invoke(note.app, ["--list"])

        self.assertEqual(bare.exit_code, 0, bare.output)
        self.assertEqual(
            bare.output.strip().splitlines(),
            [
                note._display_folder(self.notes_root),
                "├── archive/",
                "└── work/",
            ],
        )
        self.assertNotIn("ignore.txt", bare.output)
        self.assertEqual(listed.exit_code, 0, listed.output)
        self.assertEqual(
            listed.output.strip().splitlines(),
            [
                note._display_folder(self.notes_root),
                "├── archive/",
                "└── work/",
                "    └── api-review",
            ],
        )

    def test_directory_symlink_is_listed_and_not_walked(self) -> None:
        self._write_config()
        work = self.notes_root / "work"
        work.mkdir(parents=True)
        (work / "20260725-160000_api-review.md").write_text("", encoding="utf-8")
        alias = self.notes_root / "alias"
        alias.symlink_to(work, target_is_directory=True)

        result = CliRunner().invoke(note.app, ["--list"])

        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(
            result.output.strip().splitlines(),
            [
                note._display_folder(self.notes_root),
                "├── alias/",
                "└── work/",
                "    └── api-review",
            ],
        )

    def test_list_on_missing_main_folder_is_empty(self) -> None:
        self._write_config()
        result = CliRunner().invoke(note.app, ["--list"])
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(result.output.strip(), "No notes found.")
        self.assertFalse(self.notes_root.exists())

    def test_positional_text_opens_unique_recursive_partial_match(self) -> None:
        self._write_config()
        target = self.notes_root / "work" / "20260725-160000_api-decision.md"
        target.parent.mkdir(parents=True)
        target.write_text("", encoding="utf-8")
        opened: list[Path] = []

        with patch("tools.note._open_in_editor", side_effect=lambda path, _editor: opened.append(path)):
            result = CliRunner().invoke(note.app, ["api", "decision"])

        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(opened, [target])

    def test_positional_text_reports_ambiguous_matches(self) -> None:
        self._write_config()
        for folder, filename in (
            ("work", "20260725-160000_review.md"),
            ("personal", "20260724-160000_review.md"),
        ):
            target = self.notes_root / folder / filename
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("", encoding="utf-8")

        result = CliRunner().invoke(note.app, ["review"])

        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("Multiple notes match 'review'", result.output)
        self.assertIn("work/20260725-160000_review.md", result.output)
        self.assertIn("personal/20260724-160000_review.md", result.output)

    def test_subfolder_scope_disambiguates_open(self) -> None:
        self._write_config()
        expected = self.notes_root / "work" / "20260725-160000_review.md"
        other = self.notes_root / "personal" / "20260724-160000_review.md"
        expected.parent.mkdir(parents=True)
        other.parent.mkdir(parents=True)
        expected.write_text("", encoding="utf-8")
        other.write_text("", encoding="utf-8")

        with patch("tools.note._open_in_editor") as open_editor:
            result = CliRunner().invoke(note.app, ["review", "-f", "work"])

        self.assertEqual(result.exit_code, 0, result.output)
        open_editor.assert_called_once_with(expected, None)

    def test_subfolder_rejects_absolute_and_parent_traversal(self) -> None:
        self._write_config()
        absolute = CliRunner().invoke(
            note.app,
            ["--new", "Title", "-f", str(self.temp_path)],
        )
        traversal = CliRunner().invoke(
            note.app,
            ["--new", "Title", "-f", "../outside"],
        )

        self.assertNotEqual(absolute.exit_code, 0)
        self.assertIn("must be relative", absolute.output)
        self.assertNotEqual(traversal.exit_code, 0)
        self.assertIn("must not contain", traversal.output)

    def test_empty_invocation_lists_without_creating_or_opening(self) -> None:
        self._write_config()

        with patch("tools.note._browse_directory") as browse:
            result = CliRunner().invoke(note.app, [])

        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(result.output.strip(), "No notes found.")
        self.assertFalse(self.notes_root.exists())
        browse.assert_not_called()

    def test_listing_missing_subfolder_does_not_create_it(self) -> None:
        self._write_config()

        result = CliRunner().invoke(note.app, ["-f", "work/projects"])

        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("not found", result.output)
        self.assertFalse((self.notes_root / "work").exists())

    def test_list_existing_empty_folder_shows_the_path(self) -> None:
        self._write_config()
        folder = self.notes_root / "work"
        folder.mkdir(parents=True)

        result = CliRunner().invoke(note.app, ["-f", "work"])

        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(
            result.output.strip().splitlines(),
            [note._display_folder(folder), "No notes found."],
        )

    def test_open_creates_and_browses_selected_folder(self) -> None:
        self._write_config()
        browsed: list[Path] = []

        with patch("tools.note._browse_directory", side_effect=lambda path: browsed.append(path)):
            result = CliRunner().invoke(note.app, ["--open", "-f", "work/projects"])

        expected = self.notes_root / "work" / "projects"
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(result.output, "")
        self.assertTrue(expected.is_dir())
        self.assertEqual(browsed, [expected])

    def test_list_and_open_run_together(self) -> None:
        self._write_config()
        target = self.notes_root / "work" / "20260725-160000_api-review.md"
        target.parent.mkdir(parents=True)
        target.write_text("", encoding="utf-8")
        browsed: list[Path] = []

        with patch("tools.note._browse_directory", side_effect=lambda path: browsed.append(path)):
            result = CliRunner().invoke(note.app, ["-l", "-o", "-f", "work"])

        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("api-review", result.output)
        self.assertNotIn("20260725-160000", result.output)
        self.assertEqual(browsed, [target.parent])

    def test_list_and_open_creates_missing_folder_then_lists_it(self) -> None:
        self._write_config()
        folder = self.notes_root / "work"

        with patch("tools.note._browse_directory"):
            result = CliRunner().invoke(note.app, ["-l", "--open", "-f", "work"])

        self.assertEqual(result.exit_code, 0, result.output)
        self.assertTrue(folder.is_dir())
        self.assertEqual(
            result.output.strip().splitlines(),
            [note._display_folder(folder), "No notes found."],
        )

    def test_web_browse_opens_and_creates_selected_folder(self) -> None:
        browser = 'open -a "Google Chrome" %s'
        self._write_config(browser=browser)
        browsed: list[tuple[Path, Optional[str]]] = []

        with patch(
            "tools.note._browse_directory_in_web_browser",
            side_effect=lambda path, configured: browsed.append((path, configured)),
        ):
            result = CliRunner().invoke(note.app, ["--browse", "-f", "work/projects"])

        expected = self.notes_root / "work" / "projects"
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertTrue(expected.is_dir())
        self.assertEqual(browsed, [(expected, browser)])

    def test_list_and_web_browse_run_together(self) -> None:
        self._write_config()
        target = self.notes_root / "work" / "20260725-160000_api-review.md"
        target.parent.mkdir(parents=True)
        target.write_text("", encoding="utf-8")
        browsed: list[Path] = []

        with patch(
            "tools.note._browse_directory_in_web_browser",
            side_effect=lambda path, _browser: browsed.append(path),
        ):
            result = CliRunner().invoke(note.app, ["--list", "--browse"])

        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("api-review", result.output)
        self.assertNotIn("20260725-160000", result.output)
        self.assertEqual(browsed, [self.notes_root])

    def test_web_browse_uses_folder_file_url(self) -> None:
        self.notes_root.mkdir(parents=True)

        with patch("tools.note.webbrowser.open", return_value=True) as open_browser:
            note._browse_directory_in_web_browser(self.notes_root, None)

        open_browser.assert_called_once_with(self.notes_root.resolve().as_uri())

    def test_web_browse_uses_configured_browser_command(self) -> None:
        self.notes_root.mkdir(parents=True)

        with patch("tools.note.subprocess.Popen") as popen:
            note._browse_directory_in_web_browser(
                self.notes_root,
                'open -a "Google Chrome" %s',
            )

        popen.assert_called_once_with(
            [
                "open",
                "-a",
                "Google Chrome",
                self.notes_root.resolve().as_uri(),
            ]
        )

    def test_config_action_creates_and_opens_config(self) -> None:
        opened: list[Path] = []
        with patch("tools.note._open_in_editor", side_effect=lambda path, _editor: opened.append(path)):
            result = CliRunner().invoke(note.app, ["--config"])

        self.assertEqual(result.exit_code, 0, result.output)
        self.assertTrue(self.config_path.is_file())
        self.assertEqual(opened, [self.config_path])

    def test_help_shows_cross_platform_browser_config_examples(self) -> None:
        result = CliRunner().invoke(note.app, ["--help"], color=False)
        text = _ANSI_ESCAPE.sub("", result.output or "")
        self.assertEqual(result.exit_code, 0, text)
        for expected in ("macOS", "Windows", "Linux", "%s", "system default", "--open", "Finder"):
            self.assertIn(expected, text)

    def test_modes_are_validated_before_side_effects(self) -> None:
        self._write_config()
        combined = CliRunner().invoke(note.app, ["Title", "--list"])
        search_and_create = CliRunner().invoke(note.app, ["Title", "--new", "Other"])
        search_and_browse = CliRunner().invoke(note.app, ["Title", "--browse"])
        open_and_search = CliRunner().invoke(note.app, ["--open", "x"])
        open_and_browse = CliRunner().invoke(note.app, ["--open", "--browse"])
        open_and_new = CliRunner().invoke(note.app, ["--new", "Title", "--open"])
        removed_match = CliRunner().invoke(note.app, ["--match", "x"])

        for rejected in (
            combined,
            search_and_create,
            search_and_browse,
            open_and_search,
            open_and_browse,
            open_and_new,
        ):
            self.assertNotEqual(rejected.exit_code, 0)
            self.assertIn("Choose only one action", rejected.output)
        self.assertNotEqual(removed_match.exit_code, 0)
        self.assertIn("No such option", removed_match.output)
        self.assertFalse(self.notes_root.exists())

    def test_editor_resolution_prefers_config_then_environment(self) -> None:
        with patch.dict(os.environ, {"VISUAL": "code --wait", "EDITOR": "vim"}, clear=False):
            self.assertEqual(note._resolve_editor("nano -w"), ["nano", "-w"])
            self.assertEqual(note._resolve_editor(None), ["code", "--wait"])


if __name__ == "__main__":
    unittest.main()
