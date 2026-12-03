import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from notification_settings import RulesValidationError, load_rules, parse_rules, resolve_settings


ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "rules.json"
DEFAULTS = {"email": True, "push": True, "digest": "weekly"}


class ResolveSettingsTests(unittest.TestCase):
    def setUp(self):
        self.rules = load_rules(EXAMPLE)

    def test_precedence_is_resolved_for_each_field(self):
        self.assertEqual(
            resolve_settings(self.rules, team="support", user="marina"),
            {
                "digest": {"value": "weekly", "source": "global"},
                "email": {"value": True, "source": "user"},
                "push": {"value": False, "source": "team"},
            },
        )

    def test_user_off_replaces_team_digest(self):
        result = resolve_settings(self.rules, team="operations", user="sergei")
        self.assertEqual(result["digest"], {"value": "off", "source": "user"})

    def test_omitted_and_unknown_identifiers_use_available_layers(self):
        expected = {
            "digest": {"value": "weekly", "source": "global"},
            "email": {"value": True, "source": "global"},
            "push": {"value": True, "source": "global"},
        }
        self.assertEqual(resolve_settings(self.rules), expected)
        self.assertEqual(
            resolve_settings(self.rules, team="unknown", user="unknown"), expected
        )
        self.assertEqual(
            resolve_settings(self.rules, team="operations", user="unknown")["digest"],
            {"value": "daily", "source": "team"},
        )
        self.assertEqual(
            resolve_settings(self.rules, team="unknown", user="marina")["email"],
            {"value": True, "source": "user"},
        )

    def test_user_false_replaces_team_true(self):
        rules = parse_rules(
            {
                "global": DEFAULTS,
                "teams": {"support": {"push": True}},
                "users": {"marina": {"push": False}},
            }
        )
        self.assertEqual(
            resolve_settings(rules, team="support", user="marina")["push"],
            {"value": False, "source": "user"},
        )

    def test_parsing_and_resolution_do_not_share_mutable_settings(self):
        document = {"global": DEFAULTS.copy(), "users": {"marina": {"email": False}}}
        rules = parse_rules(document)
        document["users"]["marina"]["email"] = True
        result = resolve_settings(rules, user="marina")
        result["email"]["value"] = True
        self.assertEqual(
            resolve_settings(rules, user="marina")["email"],
            {"value": False, "source": "user"},
        )


class RulesValidationTests(unittest.TestCase):
    def test_implicit_and_explicit_version_one_are_equivalent(self):
        implicit = parse_rules({"global": DEFAULTS})
        explicit = parse_rules(
            {"schema_version": 1, "global": DEFAULTS, "teams": {}, "users": {}}
        )
        self.assertEqual(implicit, explicit)

    def test_invalid_version_is_rejected(self):
        for version in (2, 1.0, True, None, "1"):
            with self.subTest(version=version):
                with self.assertRaisesRegex(RulesValidationError, r"schema_version"):
                    parse_rules({"schema_version": version, "global": DEFAULTS})

    def test_global_layer_requires_all_fields(self):
        with self.assertRaisesRegex(RulesValidationError, r"global is required"):
            parse_rules({})
        with self.assertRaisesRegex(RulesValidationError, r"global\.digest is required"):
            parse_rules({"global": {"email": True, "push": True}})

    def test_incorrect_container_and_empty_identifiers_are_rejected(self):
        for document in (
            [],
            {"global": []},
            {"global": DEFAULTS, "teams": []},
            {"global": DEFAULTS, "users": {"marina": None}},
            {"global": DEFAULTS, "users": {"": {}}},
        ):
            with self.subTest(document=document):
                with self.assertRaises(RulesValidationError):
                    parse_rules(document)

    def test_unknown_fields_are_rejected(self):
        with self.assertRaisesRegex(RulesValidationError, r"unknown document field"):
            parse_rules({"global": DEFAULTS, "elsewhere": {}})
        with self.assertRaisesRegex(RulesValidationError, r"unknown setting"):
            parse_rules({"global": DEFAULTS, "users": {"marina": {"other": True}}})

    def test_unsupported_values_are_rejected(self):
        for setting in ({"email": 1}, {"push": None}, {"digest": "hourly"}):
            with self.subTest(setting=setting):
                with self.assertRaises(RulesValidationError):
                    parse_rules({"global": DEFAULTS, "users": {"marina": setting}})

    def test_load_reports_invalid_encodings_syntax_and_duplicate_keys(self):
        for contents, error_text in (
            (b"\xff", "invalid UTF-8 JSON"),
            (b'{"global":', "invalid UTF-8 JSON"),
            (b'{"global": {"email": false, "email": true}}', "duplicate JSON key"),
        ):
            with self.subTest(contents=contents), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "rules.json"
                path.write_bytes(contents)
                with self.assertRaisesRegex(RulesValidationError, error_text):
                    load_rules(path)

    def test_load_preserves_file_not_found_error(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(FileNotFoundError):
                load_rules(Path(directory) / "absent.json")


class CommandLineTests(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, "-B", "-m", "notification_settings", *args],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )

    def test_successful_command_prints_alphabetical_json_to_stdout(self):
        result = self.run_cli("examples/rules.json", "--team", "support", "--user", "marina")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stderr, "")
        self.assertEqual(
            result.stdout,
            json.dumps(
                {
                    "digest": {"value": "weekly", "source": "global"},
                    "email": {"value": True, "source": "user"},
                    "push": {"value": False, "source": "team"},
                },
                indent=2,
            )
            + "\n",
        )

    def test_invalid_rules_return_error_without_partial_output(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rules.json"
            path.write_text('{"schema_version": 2}', encoding="utf-8")
            result = self.run_cli(str(path))
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr, "error: schema_version must be the integer 1\n")

    def test_missing_file_returns_error_without_partial_output(self):
        with tempfile.TemporaryDirectory() as directory:
            result = self.run_cli(str(Path(directory) / "absent.json"))
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertTrue(result.stderr.startswith("error: "))

    def test_invalid_arguments_use_cli_failure_code(self):
        result = self.run_cli()
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn("usage: python3 -m notification_settings", result.stderr)


if __name__ == "__main__":
    unittest.main()
