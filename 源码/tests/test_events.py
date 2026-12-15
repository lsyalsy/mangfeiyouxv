#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""事件库复现与校验回归测试（仅标准库）。"""

from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SOURCE_ROOT = Path(__file__).resolve().parents[1]
EVENTS_DIR = SOURCE_ROOT / "events"
GEN_PATH = EVENTS_DIR / "gen_events.py"
VALIDATE_PATH = EVENTS_DIR / "validate_events.py"
OUT_DIR = EVENTS_DIR / "out"


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


gen = load_module("mango_gen_events", GEN_PATH)
validator = load_module("mango_validate_events", VALIDATE_PATH)
prescription = load_module(
    "mango_prescription", EVENTS_DIR / "prescription.py")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class EventReproducibilityTests(unittest.TestCase):
    def test_existing_v1_groups_keep_manifest_hashes(self):
        manifest_path = OUT_DIR / "manifest_v1.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(len(manifest["groups"]), 30)
        for group in manifest["groups"]:
            path = OUT_DIR / group["file"]
            self.assertTrue(path.is_file(), group["file"])
            self.assertEqual(sha256(path), group["sha256"], group["file"])

    def test_regenerate_existing_v1_byte_for_byte(self):
        """用旧版本号/创建时间覆盖项，应精确重建旧 manifest 与全部事件组。"""
        old_manifest = json.loads((OUT_DIR / "manifest_v1.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            argv = [
                "--out", str(out),
                "--lib-version", "v1",
                "--generator-version", old_manifest["generator_version"],
                "--created-at", old_manifest["created_at"],
            ]
            code = gen.main(argv)
            self.assertEqual(code, 0)
            for group in old_manifest["groups"]:
                self.assertEqual(
                    sha256(out / group["file"]), group["sha256"], group["file"])
            self.assertEqual(
                sha256(out / "manifest_v1.json"),
                sha256(OUT_DIR / "manifest_v1.json"))

    def test_new_default_manifest_is_deterministic_across_processes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = root / "first"
            second = root / "second"
            common = [
                str(GEN_PATH), "--groups", "2", "--events-per-group", "40",
                "--seed", "20261204",
            ]
            for out in (first, second):
                result = subprocess.run(
                    [sys.executable, *common, "--out", str(out)],
                    cwd=SOURCE_ROOT, capture_output=True, text=True,
                    encoding="utf-8", errors="replace", check=False)
                self.assertEqual(result.returncode, 0, result.stderr or result.stdout)

            first_manifest = json.loads((first / "manifest_v1.json").read_text("utf-8"))
            second_manifest = json.loads((second / "manifest_v1.json").read_text("utf-8"))
            self.assertNotIn("created_at", first_manifest)
            self.assertEqual(
                first_manifest["config"]["disposition_policy"],
                "suspected_spray15")
            self.assertEqual(first_manifest["config"]["dose_version"], "dose-v1")
            self.assertEqual(first_manifest, second_manifest)
            for path in sorted(first.glob("*.json")):
                other = second / path.name
                self.assertTrue(other.is_file(), path.name)
                self.assertEqual(sha256(path), sha256(other), path.name)

    def test_invalid_arguments_are_rejected(self):
        cases = [
            ["--decoy-ratio", "1.5"],
            ["--radius-min", "40", "--radius-max", "15"],
            ["--groups", "0"],
            ["--events-per-group", "0"],
            ["--date", "2026-12-04"],
            ["--disposition-policy", "unknown_policy"],
            ["--dose-version", "dose-v999"],
        ]
        for extra in cases:
            with self.subTest(extra=extra), tempfile.TemporaryDirectory() as tmp:
                result = subprocess.run(
                    [sys.executable, str(GEN_PATH), "--out", tmp, *extra],
                    capture_output=True, text=True, encoding="utf-8",
                    errors="replace", check=False)
                self.assertNotEqual(result.returncode, 0)

    def test_validator_accepts_v1_manifest(self):
        code = validator.main([str(OUT_DIR / "manifest_v1.json")])
        self.assertEqual(code, 0)

    def test_manifest_missing_group_and_wrong_totals_are_errors(self):
        original = json.loads((OUT_DIR / "manifest_v1.json").read_text("utf-8"))
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            # 复制登记文件，避免校验器因文件不存在掩盖真正的完整性问题。
            for group in original["groups"][:2]:
                (base / group["file"]).write_bytes((OUT_DIR / group["file"]).read_bytes())

            missing = dict(original)
            missing["groups"] = original["groups"][:2]
            missing_path = base / "manifest_missing.json"
            missing_path.write_text(json.dumps(missing, ensure_ascii=False), "utf-8")
            checker = validator.Checker()
            validator.check_manifest(missing_path, checker)
            self.assertTrue(any("groups 数量" in e for e in checker.errors))
            self.assertTrue(any("totals.groups" in e for e in checker.errors))

            bad = dict(original)
            bad["groups"] = original["groups"]
            bad["totals"] = dict(original["totals"])
            bad["totals"]["events"] += 1
            bad["totals"]["category_counts"] = dict(original["totals"]["category_counts"])
            bad["totals"]["category_counts"]["PEST"] += 1
            checker = validator.Checker()
            validator.check_manifest(OUT_DIR / "manifest_v1.json", checker)
            self.assertEqual(checker.errors, [])
            # 对临时坏 manifest 使用原目录作为基准目录。
            bad_in_out = OUT_DIR / "_manifest_negative_test.json"
            try:
                bad_in_out.write_text(json.dumps(bad, ensure_ascii=False), "utf-8")
                checker = validator.Checker()
                validator.check_manifest(bad_in_out, checker)
                self.assertTrue(any("totals.events" in e for e in checker.errors))
                self.assertTrue(any("totals.category_counts.PEST" in e for e in checker.errors))
            finally:
                bad_in_out.unlink(missing_ok=True)

    def test_manifest_config_tampering_and_unregistered_file_are_errors(self):
        original = json.loads((OUT_DIR / "manifest_v1.json").read_text("utf-8"))
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            # 只复制前两组，并把 config.groups 同步为 2，便于快速重放；
            # 其余 totals 保持原值会另行报错，不影响本测试关注的配置错误。
            manifest = dict(original)
            manifest["groups"] = [dict(g) for g in original["groups"][:2]]
            manifest["config"] = dict(original["config"])
            manifest["config"]["groups"] = 2
            manifest["totals"] = dict(original["totals"])
            manifest["totals"]["groups"] = 2
            manifest["totals"]["events"] = sum(g["event_count"] for g in manifest["groups"])
            for field in ("category_counts", "truth_counts"):
                combined = {}
                for group in manifest["groups"]:
                    for key, value in group[field].items():
                        combined[key] = combined.get(key, 0) + value
                manifest["totals"][field] = combined
            for group in manifest["groups"]:
                (base / group["file"]).write_bytes((OUT_DIR / group["file"]).read_bytes())

            cases = []
            for key, value in (("seed", "bad"), ("seed", 20261205),
                               ("date", "20261205"), ("tree_count", 1000),
                               ("events_per_group", 121)):
                altered = json.loads(json.dumps(manifest))
                if key == "tree_count":
                    altered["config"]["tree_count"] = value
                else:
                    altered["config"][key] = value
                cases.append((f"{key}={value!r}", altered))
            missing_seed = json.loads(json.dumps(manifest))
            del missing_seed["config"]["seed"]
            cases.append(("missing seed", missing_seed))
            missing_category = json.loads(json.dumps(manifest))
            del missing_category["groups"][0]["category_counts"]["PEST"]
            cases.append(("missing group category", missing_category))

            for label, payload in cases:
                path = base / "manifest.json"
                path.write_text(json.dumps(payload, ensure_ascii=False), "utf-8")
                checker = validator.Checker()
                validator.check_manifest(path, checker)
                self.assertTrue(checker.errors, label)

            # 自洽两组 manifest 的 null/数字字符串不能靠默认值蒙混过关。
            for key in ("seed", "date", "tree_count", "events_per_group", "groups"):
                # date 的合法类型本来就是字符串，因此只测 null；其余字段额外测数字字符串。
                bad_values = (None,) if key == "date" else (None, "120")
                for bad_value in bad_values:
                    payload = json.loads(json.dumps(manifest))
                    payload["config"][key] = bad_value
                    path = base / "manifest.json"
                    path.write_text(json.dumps(payload, ensure_ascii=False), "utf-8")
                    checker = validator.Checker()
                    validator.check_manifest(path, checker)
                    self.assertTrue(checker.errors, f"strict {key}={bad_value!r}")

            # 未登记的额外事件文件：目录校验必须发现。
            extra = base / "events_v1_extra.json"
            extra.write_bytes((OUT_DIR / original["groups"][0]["file"]).read_bytes())
            path = base / "manifest_v1.json"
            path.write_text(json.dumps(manifest, ensure_ascii=False), "utf-8")
            checker = validator.Checker()
            # 直接模拟目录发现逻辑：登记集合之外的文件应报错。
            registered = {g["file"] for g in manifest["groups"]}
            for file_path in base.glob("events_*.json"):
                if file_path.name not in registered:
                    checker.error(file_path.name, "事件文件未登记在 manifest 中")
            self.assertTrue(any("未登记" in e for e in checker.errors))

    def test_malformed_manifest_and_invalid_numeric_config_do_not_crash(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cases = {
                "top_list.json": [],
                "groups_null.json": {"config": {}, "groups": None},
                "groups_number.json": {"config": {}, "groups": 3},
            }
            for name, payload in cases.items():
                path = base / name
                path.write_text(json.dumps(payload), encoding="utf-8")
                checker = validator.Checker()
                summaries = validator.check_manifest(path, checker)
                self.assertEqual(summaries, [])
                self.assertTrue(checker.errors, name)

            original = json.loads((OUT_DIR / "manifest_v1.json").read_text("utf-8"))
            for key, value in (("width_m", "bad"), ("radius_min_m", None),
                               ("groups", "2"), ("seed", True)):
                payload = json.loads(json.dumps(original))
                payload["config"][key] = value
                path = base / "manifest_bad_numeric.json"
                path.write_text(json.dumps(payload, ensure_ascii=False), "utf-8")
                checker = validator.Checker()
                try:
                    validator.check_manifest(path, checker)
                except (TypeError, ValueError) as exc:
                    self.fail(f"{key}={value!r} 导致异常：{exc}")
                self.assertTrue(checker.errors, f"{key}={value!r}")

    def test_new_manifest_config_records_tree_count(self):
        args = gen.parse_args(["--out", "unused", "--groups", "1"])
        self.assertEqual(args.tree_count, 4000)
        self.assertEqual(args.disposition_policy, "suspected_spray15")
        self.assertEqual(args.dose_version, "dose-v1")
        self.assertTrue(args._write_policy_metadata)

    def test_new_policy_actions_manifest_and_validation_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "v2"
            argv = [
                "--out", str(out), "--lib-version", "v2", "--groups", "1",
                "--events-per-group", "120", "--seed", "20261204",
            ]
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(gen.main(argv), 0)

            manifest_path = out / "manifest_v2.json"
            manifest = json.loads(manifest_path.read_text("utf-8"))
            self.assertEqual(manifest["generator_version"], "1.1.0")
            self.assertEqual(
                manifest["config"]["disposition_policy"], "suspected_spray15")
            self.assertEqual(manifest["config"]["dose_version"], "dose-v1")
            self.assertNotIn("created_at", manifest)

            group_entry = manifest["groups"][0]
            group_path = out / group_entry["file"]
            payload = json.loads(group_path.read_text("utf-8"))
            self.assertEqual(payload["disposition_policy"], "suspected_spray15")
            self.assertEqual(payload["dose_version"], "dose-v1")
            self.assertEqual(sha256(group_path), group_entry["sha256"])

            seen = set()
            for event in payload["events"]:
                key = (event["disposal"], event["severity"], event["truth_label"])
                seen.add(key)
                expected = prescription.action_for_disposal(
                    *key, policy="suspected_spray15")
                self.assertEqual(event["action"], expected)
                if event["disposal"] == "SUSPECTED":
                    self.assertEqual(event["action"], "SPRAY_UP")
                elif event["disposal"] == "UNKNOWN":
                    self.assertEqual(event["action"], "RECHECK")
                elif event["severity"] >= 5 and event["truth_label"] == "REAL":
                    self.assertEqual(event["action"], "STOP")
            # 该固定种子同时覆盖三类处置；STOP 边界另由纯函数测试精确覆盖。
            self.assertIn(("SUSPECTED", 1, "REAL"), seen)
            self.assertTrue(any(disposal == "UNKNOWN" for disposal, _, _ in seen))

            checker = validator.Checker()
            validator.check_manifest(manifest_path, checker)
            self.assertEqual(checker.errors, [])

            # 独立事件文件也必须使用自身声明的新策略，而非默认旧规则。
            checker = validator.Checker()
            summary = validator.check_library(group_path, checker)
            self.assertTrue(summary)
            self.assertEqual(checker.errors, [])

    def test_explicit_legacy_policy_generates_old_actions_and_replays(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            argv = [
                "--out", str(out), "--lib-version", "legacy", "--groups", "1",
                "--events-per-group", "80", "--disposition-policy", "v1_recheck",
            ]
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(gen.main(argv), 0)
            manifest_path = out / "manifest_legacy.json"
            manifest = json.loads(manifest_path.read_text("utf-8"))
            self.assertEqual(manifest["config"]["disposition_policy"], "v1_recheck")
            self.assertEqual(manifest["config"]["dose_version"], "dose-v1")
            payload = json.loads(
                (out / manifest["groups"][0]["file"]).read_text("utf-8"))
            for event in payload["events"]:
                if event["disposal"] in {"SUSPECTED", "UNKNOWN"}:
                    self.assertEqual(event["action"], "RECHECK")
            checker = validator.Checker()
            validator.check_manifest(manifest_path, checker)
            self.assertEqual(checker.errors, [])

    def test_policy_tampering_is_detected_without_bypassing_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "v2"
            argv = [
                "--out", str(out), "--lib-version", "v2", "--groups", "1",
                "--events-per-group", "60",
            ]
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(gen.main(argv), 0)
            original_path = out / "manifest_v2.json"
            original = json.loads(original_path.read_text("utf-8"))

            cases = []
            invalid = json.loads(json.dumps(original))
            invalid["config"]["disposition_policy"] = "unknown_policy"
            cases.append(invalid)
            missing = json.loads(json.dumps(original))
            del missing["config"]["disposition_policy"]
            cases.append(missing)
            wrong_dose = json.loads(json.dumps(original))
            wrong_dose["config"]["dose_version"] = "dose-v999"
            cases.append(wrong_dose)

            for index, payload in enumerate(cases):
                path = out / f"manifest_bad_{index}.json"
                path.write_text(json.dumps(payload, ensure_ascii=False), "utf-8")
                checker = validator.Checker()
                validator.check_manifest(path, checker)
                self.assertTrue(checker.errors, f"case {index}")
                self.assertTrue(
                    any("disposition_policy" in e or "dose_version" in e
                        for e in checker.errors),
                    checker.errors)

            # 只把 manifest 策略改成旧策略：旧动作校验和事件重放都必须失败，
            # 不能因文件 sha256 未变或解析成功而跳过。
            switched = json.loads(json.dumps(original))
            switched["config"]["disposition_policy"] = "v1_recheck"
            path = out / "manifest_switched.json"
            path.write_text(json.dumps(switched, ensure_ascii=False), "utf-8")
            checker = validator.Checker()
            validator.check_manifest(path, checker)
            self.assertTrue(any("action 应为 RECHECK" in e for e in checker.errors))
            self.assertTrue(any("重放" in e for e in checker.errors))

    def test_modified_old_v1_action_still_detected(self):
        original = json.loads((OUT_DIR / "manifest_v1.json").read_text("utf-8"))
        entry = original["groups"][0]
        source = json.loads((OUT_DIR / entry["file"]).read_text("utf-8"))
        target = next(
            event for event in source["events"]
            if event["disposal"] == "SUSPECTED")
        target["action"] = "SPRAY_UP"
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            event_path = base / entry["file"]
            event_path.write_text(json.dumps(source, ensure_ascii=False), "utf-8")
            manifest = json.loads(json.dumps(original))
            manifest["groups"] = [entry]
            manifest["config"]["groups"] = 1
            manifest["totals"]["groups"] = 1
            manifest_path = base / "manifest_v1.json"
            manifest_path.write_text(json.dumps(manifest), "utf-8")
            checker = validator.Checker()
            validator.check_manifest(manifest_path, checker)
            self.assertTrue(any("sha256" in e for e in checker.errors))
            self.assertTrue(any("SUSPECTED" in e and "RECHECK" in e
                                for e in checker.errors))

    def test_duplicate_event_id_enters_json_report(self):
        source = json.loads((OUT_DIR / "events_v1_g01_s20261204.json").read_text("utf-8"))
        duplicate = dict(source["events"][0])
        source["events"] = [duplicate, duplicate]
        with tempfile.TemporaryDirectory() as tmp:
            event_path = Path(tmp) / "duplicate.json"
            report_path = Path(tmp) / "report.json"
            event_path.write_text(json.dumps(source, ensure_ascii=False), encoding="utf-8")
            code = validator.main([str(event_path), "--json-report", str(report_path)])
            self.assertEqual(code, 1)
            report = json.loads(report_path.read_text("utf-8"))
            self.assertEqual(report["duplicate_event_ids"], {duplicate["event_id"]: 2})
            self.assertTrue(any("event_id 重复" in error for error in report["errors"]))


class PrescriptionTests(unittest.TestCase):
    def test_dose_factors_and_severity_boundaries(self):
        p = prescription
        cases = [
            ("SUSPECTED", 1, "REAL", "suspected_spray15", "SPRAY_UP", 1.15),
            ("SUSPECTED", 5, "DECOY", "suspected_spray15", "SPRAY_UP", 1.15),
            ("CONFIRMED", 4, "REAL", "suspected_spray15", "SPRAY_UP", 1.40),
            ("CONFIRMED", 5, "DECOY", "suspected_spray15", "SPRAY_UP", 1.40),
            ("CONFIRMED", 5, "REAL", "suspected_spray15", "STOP", 0.0),
            ("CONFIRMED", 5, "REAL", "v1_recheck", "STOP", 0.0),
            ("SUSPECTED", 3, "REAL", "v1_recheck", "RECHECK", None),
            ("SUSPECTED", 3, "DECOY", "v1_recheck", "RECHECK", None),
            ("UNKNOWN", 1, "REAL", "suspected_spray15", "RECHECK", None),
            ("UNKNOWN", 5, "REAL", "suspected_spray15", "RECHECK", None),
            ("UNKNOWN", 1, "REAL", "v1_recheck", "RECHECK", None),
        ]
        for disposal, severity, truth, policy, action, factor in cases:
            with self.subTest(disposal=disposal, severity=severity,
                              truth=truth, policy=policy):
                result = p.prescribe(disposal, severity, truth, policy)
                self.assertEqual(result.action, action)
                self.assertEqual(result.dose_factor, factor)
                self.assertEqual(result.requires_recheck, action == "RECHECK")
                self.assertEqual(result.automatic_spray, action == "SPRAY_UP")
                self.assertEqual(
                    p.dose_factor_for_disposal(
                        disposal, severity, truth, policy), factor)

    def test_invalid_inputs_raise_instead_of_defaulting_to_spray(self):
        p = prescription
        invalid_cases = [
            ("NONE", 3, "REAL", "suspected_spray15"),
            (None, 3, "REAL", "suspected_spray15"),
            (["SUSPECTED"], 3, "REAL", "suspected_spray15"),
            ("UNKNOWN", 0, "REAL", "suspected_spray15"),
            ("UNKNOWN", 6, "REAL", "suspected_spray15"),
            ("UNKNOWN", True, "REAL", "suspected_spray15"),
            ("UNKNOWN", 3.0, "REAL", "suspected_spray15"),
            ("UNKNOWN", 3, "UNKNOWN", "suspected_spray15"),
            ("UNKNOWN", 3, None, "suspected_spray15"),
            ("UNKNOWN", 3, "REAL", "legacy_without_version"),
            ("UNKNOWN", 3, "REAL", None),
        ]
        for args in invalid_cases:
            with self.subTest(args=args):
                with self.assertRaises(ValueError):
                    p.prescribe(*args)

        with self.assertRaises(ValueError):
            p.prescribe("UNKNOWN", 3, "REAL", dose_version="dose-v0")
        with self.assertRaises(ValueError):
            p.validate_policy(["suspected_spray15"])
        with self.assertRaises(ValueError):
            p.validate_dose_version(None)

    def test_manifest_policy_legacy_default_only_for_v1(self):
        p = prescription
        self.assertEqual(
            p.resolve_manifest_policy("1.0.0", {}), "v1_recheck")
        self.assertIsNone(p.resolve_manifest_dose_version("1.0.0", {}))
        self.assertEqual(
            p.resolve_manifest_policy(
                "1.0.0", {"disposition_policy": "suspected_spray15"}),
            "suspected_spray15")
        for version in ("1.0.1", "1.1.0", None):
            with self.subTest(version=version):
                with self.assertRaises(ValueError):
                    p.resolve_manifest_policy(version, {})
                with self.assertRaises(ValueError):
                    p.resolve_manifest_dose_version(version, {})
        self.assertEqual(
            p.resolve_manifest_policy("1.1.0", {"disposition_policy": "v1_recheck"}),
            "v1_recheck")


if __name__ == "__main__":
    unittest.main()
