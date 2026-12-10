from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import unittest
from unittest.mock import patch

try:
    import typer
    from typer.testing import CliRunner
    from tools import plot
except ModuleNotFoundError as exc:  # pragma: no cover - env-dependent
    typer = None  # type: ignore[assignment]
    CliRunner = None  # type: ignore[assignment]
    plot = None  # type: ignore[assignment]
    _IMPORT_ERROR = exc
else:
    _IMPORT_ERROR = None


_ANSI_ESCAPE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")


@unittest.skipIf(plot is None, f"Missing dependency: {_IMPORT_ERROR}")
class PlotToolTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp_dir = tempfile.TemporaryDirectory()
        self._original_config_path = plot._DEFAULT_PLOT_CONFIG_PATH
        plot._DEFAULT_PLOT_CONFIG_PATH = os.path.join(self._temp_dir.name, "plot.defaults.json")
        self.addCleanup(self._temp_dir.cleanup)

    def tearDown(self) -> None:
        plot._DEFAULT_PLOT_CONFIG_PATH = self._original_config_path

    def _write_temp_json(self, payload: object) -> str:
        handle = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
        try:
            json.dump(payload, handle)
            handle.flush()
            return handle.name
        finally:
            handle.close()

    def test_parse_xlim_accepts_float_and_open_bounds(self) -> None:
        self.assertEqual(plot._parse_xlim("1.5,2.5"), (1.5, 2.5))
        self.assertEqual(plot._parse_xlim(",2"), (None, 2.0))
        self.assertEqual(plot._parse_xlim("2,"), (2.0, None))
        self.assertEqual(plot._parse_xlim("3:4"), (3.0, 4.0))

    def test_parse_xlim_rejects_reversed_bounds(self) -> None:
        with self.assertRaises(typer.BadParameter):
            plot._parse_xlim("5,1")

    def test_format_delta_value_for_signed_and_non_finite_values(self) -> None:
        self.assertEqual(plot._format_delta_value(1.25), "+1.25")
        self.assertEqual(plot._format_delta_value(-0.5, "s"), "-0.5s")
        self.assertEqual(plot._format_delta_value(float("nan")), "nan")

    def test_filter_scaled_xlim_clamps_to_data_bounds(self) -> None:
        xs = [0.0, 1.0, 2.0, 3.0]
        ycols = [(1, "signal", [10.0, 11.0, 12.0, 13.0])]

        filtered_xs, filtered_ycols, applied_xlim, data_xlim = plot._filter_scaled_xlim(xs, ycols, (-10.0, 10.0))

        self.assertEqual(filtered_xs, [0.0, 1.0, 2.0, 3.0])
        self.assertEqual(filtered_ycols[0][2], [10.0, 11.0, 12.0, 13.0])
        self.assertEqual(applied_xlim, (0.0, 3.0))
        self.assertEqual(data_xlim, (0.0, 3.0))

    def test_filter_scaled_xlim_clamps_out_of_range_to_endpoint(self) -> None:
        xs = [0.0, 2.0, 4.0]
        ycols = [(1, "signal", [10.0, 20.0, 30.0])]

        filtered_xs, filtered_ycols, applied_xlim, data_xlim = plot._filter_scaled_xlim(xs, ycols, (100.0, 200.0))

        self.assertEqual(filtered_xs, [4.0])
        self.assertEqual(filtered_ycols[0][2], [30.0])
        self.assertEqual(applied_xlim, (4.0, 4.0))
        self.assertEqual(data_xlim, (0.0, 4.0))

    def test_filter_scaled_xlim_uses_scaled_x_values(self) -> None:
        raw_xs = [1000.0, 1100.0, 1200.0]
        scaled_xs = [x * 0.02 for x in raw_xs]
        ycols = [(1, "signal", [1.0, 2.0, 3.0])]

        filtered_xs, filtered_ycols, applied_xlim, _ = plot._filter_scaled_xlim(scaled_xs, ycols, (21.0, 23.0))

        self.assertEqual(filtered_xs, [22.0])
        self.assertEqual(filtered_ycols[0][2], [2.0])
        self.assertEqual(applied_xlim, (21.0, 23.0))

    def test_parse_ycol_entries_accepts_ranges_names_and_spacing(self) -> None:
        self.assertEqual(
            plot._parse_ycol_entries("2,3,5-10, 11,  20-21"),
            [
                ("2", None),
                ("3", None),
                ("5-10", (5, 10)),
                ("11", None),
                ("20-21", (20, 21)),
            ],
        )
        self.assertEqual(plot._parse_ycol_entries("10 - 8"), [("10 - 8", (10, 8))])
        self.assertEqual(
            plot._parse_ycol_entries("acc_x, acc-y"),
            [("acc_x", None), ("acc-y", None)],
        )
        self.assertEqual(plot._parse_ycol_entries("5-5"), [("5-5", (5, 5))])

    def test_indices_in_ycol_range_keeps_direction_and_clips(self) -> None:
        self.assertEqual(plot._indices_in_ycol_range(5, 10, 22), ([5, 6, 7, 8, 9, 10], False))
        self.assertEqual(plot._indices_in_ycol_range(10, 8, 22), ([10, 9, 8], False))
        self.assertEqual(plot._indices_in_ycol_range(20, 25, 22), ([20, 21], True))
        self.assertEqual(plot._indices_in_ycol_range(30, 25, 22), ([], True))
        self.assertEqual(plot._indices_in_ycol_range(3, 3, 4), ([3], False))

    def test_ycols_range_selects_those_channels(self) -> None:
        csv_path = self._write_wide_csv(22)
        output = self._plot_until_gui(csv_path, ["-y", "2,3,5-10, 11,  20-21"])
        self.assertIn(
            "Selected channels (11): "
            "c2[2], c3[3], c5[5], c6[6], c7[7], c8[8], c9[9], c10[10], c11[11], c20[20], c21[21]",
            output,
        )

    def test_ycols_range_skips_xcol_and_out_of_range(self) -> None:
        csv_path = self._write_wide_csv(22)
        output = self._plot_until_gui(csv_path, ["-x", "6", "-y", "5-7,20-25,c2"])
        self.assertIn("Selected channels (5): c5[5], c7[7], c20[20], c21[21], c2[2]", output)
        self.assertIn("y column range '5-7' includes xcol index 6; skipping", output)
        self.assertIn("y column range '20-25' extends outside columns 0..21; skipping those", output)

    def test_config_ycols_range_selects_channels(self) -> None:
        with open(plot._DEFAULT_PLOT_CONFIG_PATH, "w", encoding="utf-8") as handle:
            json.dump({"default": {"ycols": ["2", "5-7", 9, "acc-x"]}}, handle)

        csv_path = self._write_wide_csv(12, extra_headers={"10": "acc-x"})
        output = self._plot_until_gui(csv_path, ["--config"])
        self.assertIn("Selected channels (6): c2[2], c5[5], c6[6], c7[7], c9[9], acc-x[10]", output)

    def _write_wide_csv(self, ncols: int, extra_headers: dict[str, str] | None = None) -> str:
        headers = [f"c{index}" for index in range(ncols)]
        for index_text, name in (extra_headers or {}).items():
            headers[int(index_text)] = name
        row = ",".join(str(index) for index in range(ncols))
        csv_path = os.path.join(self._temp_dir.name, "wide.csv")
        with open(csv_path, "w", encoding="utf-8") as handle:
            handle.write(",".join(headers) + "\n")
            handle.write(row + "\n")
            handle.write(row + "\n")
        return csv_path

    def _plot_until_gui(self, csv_path: str, args: list[str]) -> str:
        runner = CliRunner()
        with patch.dict(sys.modules, {"PyQt6": None}):
            result = runner.invoke(plot.app, [csv_path, *args])
        output = " ".join(_ANSI_ESCAPE.sub("", result.output).split())
        self.assertIn("Loaded", output)
        self.assertIn("PyQt6/pyqtgraph not available", output)
        return output

    def test_load_plot_config_accepts_ycol_ranges(self) -> None:
        string_path = self._write_temp_json({"default": {"ycols": "2,3,5-10, 11,  20-21"}})
        try:
            loaded = plot._load_plot_config(string_path)
        finally:
            os.unlink(string_path)
        self.assertEqual(loaded["ycols"], "2,3,5-10, 11,  20-21")

        list_path = self._write_temp_json({"default": {"ycols": ["2", "5-10", 11, "20-21"]}})
        try:
            loaded = plot._load_plot_config(list_path)
        finally:
            os.unlink(list_path)
        self.assertEqual(loaded["ycols"], "2,5-10,11,20-21")

    def test_load_plot_config_accepts_valid_json(self) -> None:
        path = self._write_temp_json(
            {"default": {"scale": 0.02, "xcol": 6, "ycols": [20, 21, "22"], "xlim": "10,20"}}
        )
        try:
            loaded = plot._load_plot_config(path)
        finally:
            os.unlink(path)

        self.assertEqual(loaded["scale"], 0.02)
        self.assertEqual(loaded["xcol"], "6")
        self.assertEqual(loaded["ycols"], "20,21,22")
        self.assertEqual(loaded["xlim"], "10,20")

    def test_load_plot_config_accepts_named_profile(self) -> None:
        path = self._write_temp_json(
            {
                "default": {"scale": 1.0},
                "imu": {"scale": 0.02, "xcol": "frame_id", "ycols": ["acc_x", "acc_y", "acc_z"]},
            }
        )
        try:
            loaded = plot._load_plot_config_profile(path, "imu")
        finally:
            os.unlink(path)

        self.assertEqual(loaded["scale"], 0.02)
        self.assertEqual(loaded["xcol"], "frame_id")
        self.assertEqual(loaded["ycols"], "acc_x,acc_y,acc_z")

    def test_load_plot_config_accepts_null_xcol_and_ycols(self) -> None:
        path = self._write_temp_json({"default": {"xcol": None, "ycols": None, "scale": 1.0}})
        try:
            loaded = plot._load_plot_config(path)
        finally:
            os.unlink(path)

        self.assertIsNone(loaded["xcol"])
        self.assertIsNone(loaded["ycols"])

    def test_load_plot_config_rejects_invalid_xcol_and_ycols_types(self) -> None:
        xcol_path = self._write_temp_json({"default": {"xcol": {"bad": "type"}}})
        try:
            with self.assertRaises(typer.BadParameter):
                plot._load_plot_config(xcol_path)
        finally:
            os.unlink(xcol_path)

        ycols_path = self._write_temp_json({"default": {"ycols": 123.45}})
        try:
            with self.assertRaises(typer.BadParameter):
                plot._load_plot_config(ycols_path)
        finally:
            os.unlink(ycols_path)

    def test_load_plot_config_rejects_missing_file(self) -> None:
        with self.assertRaises(typer.BadParameter):
            plot._load_plot_config("/tmp/this_file_should_not_exist_plot.json")

    def test_load_plot_config_rejects_invalid_json(self) -> None:
        handle = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
        try:
            handle.write("{invalid-json")
            handle.flush()
            bad_path = handle.name
        finally:
            handle.close()
        try:
            with self.assertRaises(typer.BadParameter):
                plot._load_plot_config(bad_path)
        finally:
            os.unlink(bad_path)

    def test_load_plot_config_rejects_missing_profile(self) -> None:
        path = self._write_temp_json({"default": {"scale": 1.0}})
        try:
            with self.assertRaises(typer.BadParameter):
                plot._load_plot_config_profile(path, "imu")
        finally:
            os.unlink(path)

    def test_load_plot_config_rejects_invalid_profile_type(self) -> None:
        path = self._write_temp_json({"default": {"scale": 1.0}, "imu": ["bad"]})
        try:
            with self.assertRaises(typer.BadParameter):
                plot._load_plot_config_profile(path, "imu")
        finally:
            os.unlink(path)

    def test_load_plot_config_rejects_unknown_keys(self) -> None:
        path = self._write_temp_json({"default": {"scale": 1.0, "unexpected_key": 1}})
        try:
            with self.assertRaises(typer.BadParameter):
                plot._load_plot_config(path)
        finally:
            os.unlink(path)

    def test_load_plot_config_rejects_wrong_types(self) -> None:
        path = self._write_temp_json({"default": {"scale": "fast"}})
        try:
            with self.assertRaises(typer.BadParameter):
                plot._load_plot_config(path)
        finally:
            os.unlink(path)

    def test_merge_plot_options_cli_overrides_config(self) -> None:
        cli_values = {
            "delimiter": None,
            "title": None,
            "scale": 1.0,
            "export": False,
            "out_path": None,
            "xcol": None,
            "ycols": None,
            "xlim": None,
            "weight": 1.0,
            "points_only": False,
        }
        config_values = {"scale": 0.02, "xcol": "6", "ycols": "20,21,22"}
        merged = plot._merge_plot_options(cli_values, config_values, {"scale"})

        self.assertEqual(merged["scale"], 1.0)
        self.assertEqual(merged["xcol"], "6")
        self.assertEqual(merged["ycols"], "20,21,22")

    def test_ensure_plot_config_file_creates_default_payload(self) -> None:
        created = plot._ensure_plot_config_file(plot._DEFAULT_PLOT_CONFIG_PATH)
        self.assertTrue(created)

        with open(plot._DEFAULT_PLOT_CONFIG_PATH, "r", encoding="utf-8") as handle:
            loaded = json.load(handle)
        self.assertIn("default", loaded)
        self.assertEqual(loaded["default"]["scale"], 1.0)
        self.assertIsNone(loaded["default"]["ycols"])

    def test_default_generated_config_is_loadable(self) -> None:
        created = plot._ensure_plot_config_file(plot._DEFAULT_PLOT_CONFIG_PATH)
        self.assertTrue(created)

        loaded = plot._load_plot_config(plot._DEFAULT_PLOT_CONFIG_PATH)
        self.assertIsNone(loaded["xcol"])
        self.assertIsNone(loaded["ycols"])
        self.assertEqual(loaded["scale"], 1.0)

    def test_migrate_legacy_plot_config_wraps_default_profile_and_creates_backup(self) -> None:
        with open(plot._DEFAULT_PLOT_CONFIG_PATH, "w", encoding="utf-8") as handle:
            json.dump({"scale": 0.02, "xcol": 6}, handle)

        migrated = plot._migrate_legacy_plot_config_if_needed(plot._DEFAULT_PLOT_CONFIG_PATH)

        self.assertTrue(migrated)
        with open(plot._DEFAULT_PLOT_CONFIG_PATH, "r", encoding="utf-8") as handle:
            loaded = json.load(handle)
        self.assertEqual(loaded, {"default": {"scale": 0.02, "xcol": 6}})
        backups = [
            name
            for name in os.listdir(self._temp_dir.name)
            if name.startswith("plot.defaults.json.bak-")
        ]
        self.assertEqual(len(backups), 1)

    def test_migrate_profiled_plot_config_does_not_rewrite(self) -> None:
        payload = {"default": {"scale": 0.02}, "imu": {"xcol": "frame_id"}}
        with open(plot._DEFAULT_PLOT_CONFIG_PATH, "w", encoding="utf-8") as handle:
            json.dump(payload, handle)

        migrated = plot._migrate_legacy_plot_config_if_needed(plot._DEFAULT_PLOT_CONFIG_PATH)

        self.assertFalse(migrated)
        with open(plot._DEFAULT_PLOT_CONFIG_PATH, "r", encoding="utf-8") as handle:
            loaded = json.load(handle)
        self.assertEqual(loaded, payload)
        backups = [
            name
            for name in os.listdir(self._temp_dir.name)
            if name.startswith("plot.defaults.json.bak-")
        ]
        self.assertEqual(backups, [])

    def test_ensure_plot_config_file_does_not_overwrite_existing_file(self) -> None:
        with open(plot._DEFAULT_PLOT_CONFIG_PATH, "w", encoding="utf-8") as handle:
            json.dump({"scale": 0.02}, handle)
        created = plot._ensure_plot_config_file(plot._DEFAULT_PLOT_CONFIG_PATH)
        self.assertFalse(created)

        with open(plot._DEFAULT_PLOT_CONFIG_PATH, "r", encoding="utf-8") as handle:
            loaded = json.load(handle)
        self.assertEqual(loaded, {"scale": 0.02})

    def test_config_show_creates_opens_and_exits_without_csv(self) -> None:
        runner = CliRunner()
        opened_paths: list[str] = []

        with patch("tools.plot._open_path_for_edit", side_effect=lambda p: opened_paths.append(p)):
            result = runner.invoke(plot.app, ["--config-show"])

        self.assertEqual(result.exit_code, 0)
        self.assertTrue(os.path.isfile(plot._DEFAULT_PLOT_CONFIG_PATH))
        self.assertEqual(opened_paths, [plot._DEFAULT_PLOT_CONFIG_PATH])

    def test_config_without_csv_opens_and_exits(self) -> None:
        runner = CliRunner()
        opened_paths: list[str] = []

        with patch("tools.plot._open_path_for_edit", side_effect=lambda p: opened_paths.append(p)):
            result = runner.invoke(plot.app, ["--config"])

        self.assertEqual(result.exit_code, 0)
        self.assertTrue(os.path.isfile(plot._DEFAULT_PLOT_CONFIG_PATH))
        self.assertEqual(opened_paths, [plot._DEFAULT_PLOT_CONFIG_PATH])

    def test_explicit_scale_overrides_config_profile(self) -> None:
        # The callback prints the applied scale, then imports PyQt6. Blocking
        # that import exits before a window opens and leaves the scale line
        # in the captured output, so a saved 0.02 cannot hide behind the GUI.
        config_path = plot._DEFAULT_PLOT_CONFIG_PATH
        os.makedirs(os.path.dirname(config_path), exist_ok=True)
        with open(config_path, "w", encoding="utf-8") as handle:
            json.dump({"default": {"scale": 0.02}}, handle)

        csv_path = os.path.join(self._temp_dir.name, "series.csv")
        with open(csv_path, "w", encoding="utf-8") as handle:
            handle.write("t,v\n1,2\n2,3\n3,4\n")

        runner = CliRunner()
        with patch.dict(sys.modules, {"PyQt6": None}):
            result = runner.invoke(
                plot.app,
                [csv_path, "--config", "default", "--scale", "1"],
            )

        output = _ANSI_ESCAPE.sub("", result.output)
        self.assertIn("Loaded", output)
        self.assertIn("PyQt6/pyqtgraph not available", output)
        self.assertNotIn("x_raw * 0.02", output)

    def test_plot_without_csv_and_without_config_fails(self) -> None:
        runner = CliRunner()
        result = runner.invoke(plot.app, [])
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn(
            "FILE is required unless --config or --config-show is used.",
            _ANSI_ESCAPE.sub("", result.output),
        )


if __name__ == "__main__":
    unittest.main()
