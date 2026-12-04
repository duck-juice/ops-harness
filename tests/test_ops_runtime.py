#!/usr/bin/env python3
"""Ops Runtime v2 core contract tests; fixtures never touch the live harness."""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "lib"))

import layout_fixture as lf  # noqa: E402
from ops_runtime_core import (  # noqa: E402 - expected to fail before implementation
    BoundsExceeded,
    LoadedRegistry,
    PolicyBlocked,
    UnitNotFound,
    PolicyGuard,
    RegistryInvalid,
    StrictRegistryLoader,
    Unit,
)


def unit(name="alpha", primary_path="units/alpha", **overrides):
    value = {
        "name": name,
        "primary_path": primary_path,
        "purpose": "fixture unit",
        "kind": "project",
        "lifecycle": "active",
        "sensitivity": "low",
        "handoff_docs": ["CONTEXT.md"],
        "do_not_read": [],
    }
    value.update(overrides)
    return value


def write_registry(path, units):
    value = {"meta": {"version": 1, "default_deny": [], "kinds": ["project"],
                      "lifecycles": ["active"], "sensitivity_levels": ["low", "high"]}, "units": units}
    raw = yaml.safe_dump(value, allow_unicode=True, sort_keys=False).encode("utf-8")
    path.write_bytes(raw)
    return raw


class RuntimeFixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.ops_root = Path(self.temp.name) / "ops"
        # Synthetic hub in the selected test layout; the registry path comes from the layout.
        self.layout = lf.prepare_hub(self.ops_root)
        self.registry = self.layout.path("registry")

    def tearDown(self):
        self.temp.cleanup()

    def write_registry(self, units):
        return write_registry(self.registry, units)

    def loader(self):
        return StrictRegistryLoader(self.registry, reserved=self.layout.reserved_paths())

    def make_unit_file(self, relative_path="units/alpha/CONTEXT.md", body="fixture"):
        path = self.ops_root / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
        return path

    def run_ops(self, *args):
        env = os.environ.copy()
        env.update({"OPS_HUB_ROOT": str(self.ops_root), "PYTHONDONTWRITEBYTECODE": "1",
                    "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"})
        # CLI 모듈을 직접 호출한다. bin/ops 디스패처 자체(배치 판독·실행기 선택)는
        # test_layout 의 디스패처 패리티 시험과 test_v2_core 가 덮는다.
        return subprocess.run(
            [sys.executable, "-B", str(ROOT / "lib" / "ops_runtime_cli.py"), *args],
            text=True,
            capture_output=True,
            env=env,
            check=False,
        )

    def json_result(self, completed):
        self.assertEqual(completed.stderr, "")
        self.assertEqual(completed.stdout.count("\n"), 1, completed.stdout)
        return json.loads(completed.stdout)


class RegistryTests(RuntimeFixture):
    def test_normal_registry_has_raw_byte_revision(self):
        raw = self.write_registry([unit()])
        loaded = self.loader().load()
        self.assertEqual(loaded.revision, "sha256:" + hashlib.sha256(raw).hexdigest())
        self.assertEqual(loaded.units[0].name, "alpha")

    def test_parse_failure_is_registry_invalid_without_partial_result(self):
        self.registry.write_text("units: [", encoding="utf-8")
        with self.assertRaises(RegistryInvalid):
            self.loader().load()

    def test_required_field_missing_is_rejected(self):
        bad = unit()
        del bad["purpose"]
        self.write_registry([bad])
        with self.assertRaises(RegistryInvalid):
            self.loader().load()

    def test_duplicate_unit_name_is_rejected(self):
        self.write_registry([unit(), unit(primary_path="units/beta")])
        with self.assertRaises(RegistryInvalid):
            self.loader().load()

    def test_duplicate_primary_path_is_rejected(self):
        self.write_registry([unit(), unit(name="beta")])
        with self.assertRaises(RegistryInvalid):
            self.loader().load()

    def test_absolute_path_is_rejected(self):
        self.write_registry([unit(primary_path="/private/escape")])
        with self.assertRaises(RegistryInvalid):
            self.loader().load()

    def test_parent_path_is_rejected(self):
        self.write_registry([unit(primary_path="units/../escape")])
        with self.assertRaises(RegistryInvalid):
            self.loader().load()

    def test_unit_limit_accepts_256_and_rejects_257(self):
        units = [unit("unit%03d" % i, "units/u%03d" % i, handoff_docs=[]) for i in range(256)]
        self.write_registry(units)
        self.assertEqual(len(self.loader().load().units), 256)
        self.write_registry(units + [unit("unit257", "units/u257", handoff_docs=[])])
        with self.assertRaises(BoundsExceeded):
            self.loader().load()

    def test_registry_byte_limit_rejects_over_one_mib(self):
        self.registry.write_bytes(b"#" * (1024 * 1024 + 1))
        with self.assertRaises(BoundsExceeded):
            self.loader().load()


class PolicyTests(RuntimeFixture):
    def loaded_guard(self, units):
        self.write_registry(units)
        return PolicyGuard(self.ops_root, self.loader().load())

    def test_exact_unit_returns_safe_manifest(self):
        self.make_unit_file()
        result = self.loaded_guard([unit()]).context("alpha")
        self.assertEqual(result.context_status, "available")
        self.assertEqual(result.manifest[0]["relative_path"], "CONTEXT.md")

    def test_substring_unit_is_rejected(self):
        guard = self.loaded_guard([unit()])
        with self.assertRaises(UnitNotFound):
            guard.context("alp")

    def test_unknown_unit_is_rejected(self):
        guard = self.loaded_guard([unit()])
        with self.assertRaises(UnitNotFound):
            guard.context("missing")

    def test_ops_root_escape_through_unit_symlink_is_blocked(self):
        outside = Path(self.temp.name) / "outside"
        outside.mkdir()
        (self.ops_root / "units").mkdir()
        (self.ops_root / "units" / "alpha").symlink_to(outside, target_is_directory=True)
        guard = self.loaded_guard([unit()])
        with self.assertRaises(PolicyBlocked):
            guard.context("alpha")

    def test_unit_root_escape_in_handoff_path_is_blocked(self):
        self.make_unit_file()
        malformed = Unit(
            name="alpha", primary_path="units/alpha", purpose="fixture unit", kind="project",
            lifecycle="active", sensitivity="low", handoff_docs=("../outside.md",), do_not_read=(),
        )
        guard = PolicyGuard(self.ops_root, LoadedRegistry("sha256:test", (malformed,)))
        with self.assertRaises(PolicyBlocked):
            guard.context("alpha")

    def test_symlink_that_stays_inside_unit_is_allowed(self):
        self.make_unit_file("units/alpha/actual.md")
        link = self.ops_root / "units/alpha/CONTEXT.md"
        link.symlink_to("actual.md")
        result = self.loaded_guard([unit()]).context("alpha")
        self.assertEqual(result.context_status, "available")

    def test_symlink_that_escapes_unit_is_blocked(self):
        outside = Path(self.temp.name) / "outside.md"
        outside.write_text("outside", encoding="utf-8")
        path = self.ops_root / "units/alpha"
        path.mkdir(parents=True)
        (path / "CONTEXT.md").symlink_to(outside)
        guard = self.loaded_guard([unit()])
        with self.assertRaises(PolicyBlocked):
            guard.context("alpha")

    def test_lexical_do_not_read_is_blocked(self):
        self.make_unit_file("units/alpha/private/secret.md")
        guard = self.loaded_guard([unit(handoff_docs=["private/secret.md"], do_not_read=["units/alpha/private/**"])])
        with self.assertRaises(PolicyBlocked):
            guard.context("alpha")

    def test_realpath_do_not_read_is_blocked(self):
        self.make_unit_file("units/alpha/private/secret.md")
        public = self.ops_root / "units/alpha/public.md"
        public.symlink_to("private/secret.md")
        guard = self.loaded_guard([unit(handoff_docs=["public.md"], do_not_read=["units/alpha/private/**"])])
        with self.assertRaises(PolicyBlocked):
            guard.context("alpha")

    def test_high_unit_is_metadata_only_with_empty_manifest(self):
        self.make_unit_file()
        result = self.loaded_guard([unit(sensitivity="high")]).context("alpha")
        self.assertEqual(result.context_status, "blocked")
        self.assertEqual(result.block_reason, "confirmation_required")
        self.assertEqual(result.manifest, [])

    def test_guard_has_no_do_not_read_bypass_argument(self):
        self.assertNotIn("bypass", PolicyGuard.context.__code__.co_varnames)


class ContractTests(RuntimeFixture):
    def test_bootstrap_stdout_is_one_versioned_json_object(self):
        raw = self.write_registry([unit(keywords=["fixture"])])
        completed = self.run_ops("bootstrap", "--json")
        self.assertEqual(completed.returncode, 0)
        result = self.json_result(completed)
        self.assertEqual(result["schema_version"], "2.0")
        self.assertEqual(result["command"], "bootstrap")
        self.assertEqual(result["registry_revision"], "sha256:" + hashlib.sha256(raw).hexdigest())
        self.assertEqual(result["data"]["units"][0]["keywords"], ["fixture"])

    def test_context_reports_available_and_none(self):
        self.make_unit_file()
        self.write_registry([unit(), unit("none", "units/none", handoff_docs=[])])
        available = self.run_ops("context", "alpha", "--json")
        (self.ops_root / "units/none").mkdir(parents=True)
        none = self.run_ops("context", "none", "--json")
        self.assertEqual((available.returncode, none.returncode), (0, 0))
        self.assertEqual(self.json_result(available)["data"]["context_status"], "available")
        self.assertEqual(self.json_result(none)["data"]["context_status"], "none")

    def test_context_reports_blocked_for_high_without_bypass_option(self):
        self.make_unit_file()
        self.write_registry([unit(sensitivity="high")])
        blocked = self.run_ops("context", "alpha", "--json")
        bypass = self.run_ops("context", "alpha", "--json", "--force-show-high")
        self.assertEqual(blocked.returncode, 3)
        self.assertEqual(self.json_result(blocked)["data"]["context_status"], "blocked")
        self.assertEqual(self.json_result(blocked)["data"]["block_reason"], "confirmation_required")
        self.assertEqual(bypass.returncode, 2)
        self.assertEqual(self.json_result(bypass)["error"]["code"], "E_USAGE")

    def test_error_codes_and_exit_codes_are_stable(self):
        self.write_registry([unit()])
        missing = self.run_ops("context", "missing", "--json")
        self.assertEqual(missing.returncode, 2)
        self.assertEqual(self.json_result(missing)["error"]["code"], "E_UNIT_NOT_FOUND")
        self.registry.write_text("units: [", encoding="utf-8")
        invalid = self.run_ops("bootstrap", "--json")
        self.assertEqual(invalid.returncode, 4)
        self.assertEqual(self.json_result(invalid)["error"]["code"], "E_REGISTRY_INVALID")

    def test_manifest_limit_and_bootstrap_json_limit_fail_whole_call(self):
        docs32 = ["doc%02d.md" % index for index in range(32)]
        self.write_registry([unit(handoff_docs=docs32)])
        self.make_unit_file()
        success = self.run_ops("context", "alpha", "--json")
        self.assertEqual(success.returncode, 0)
        self.assertEqual(len(self.json_result(success)["data"]["handoff_manifest"]), 32)
        self.write_registry([unit(handoff_docs=docs32 + ["doc33.md"])])
        too_many = self.run_ops("context", "alpha", "--json")
        self.assertEqual(too_many.returncode, 5)
        self.assertEqual(self.json_result(too_many)["error"]["code"], "E_BOUNDS_EXCEEDED")
        huge_name = "a" * (530 * 1024)
        self.write_registry([unit(name=huge_name, handoff_docs=[])])
        huge = self.run_ops("bootstrap", "--json")
        self.assertEqual(huge.returncode, 5)
        self.assertEqual(self.json_result(huge)["error"]["code"], "E_BOUNDS_EXCEEDED")


if __name__ == "__main__":
    unittest.main(verbosity=2)
