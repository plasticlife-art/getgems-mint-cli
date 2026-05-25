from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from getgems_mint import cli
from getgems_mint.client import ApiResponseError, GetgemsClient, RetryableRequestError


class FakeTransport:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def request_json(self, method, url, *, headers, body=None, timeout=30.0):
        self.calls.append(
            {
                "method": method,
                "url": url,
                "headers": headers,
                "body": body,
                "timeout": timeout,
            }
        )
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


class CliTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.state_file = str(Path(self.temp_dir.name) / "state.json")
        self.attributes_file = Path(self.temp_dir.name) / "attributes.json"
        self.attributes_file.write_text('[{"trait_type":"Type","value":"Same NFT"}]', encoding="utf-8")
        self.env = {
            "GETGEMS_HOST": "https://api.getgems.io",
            "GETGEMS_COLLECTION_ADDRESS": "EQBy_ClJqhP62RiAkef-dZP15yxXnWVykHzvXuhAkry18nml",
            "GETGEMS_AUTHORIZATION": "secret",
            "NFT_OWNER_ADDRESS": "UQCGWEza4W_AK2IMxqh0Q2Zg3P9mMul5IktskRjGsRcPPqqx",
        }

    def run_main(self, argv, *, transport=None, env_override=None):
        stdout = io.StringIO()
        stderr = io.StringIO()
        merged_env = os.environ.copy()
        merged_env.update(self.env)
        if env_override is not None:
            for key, value in env_override.items():
                if value is None:
                    merged_env.pop(key, None)
                else:
                    merged_env[key] = value
        with (
            patch.dict(os.environ, merged_env, clear=True),
            patch("getgems_mint.cli.GetgemsClient", side_effect=self._build_client_factory(transport)),
            patch("getgems_mint.cli.load_dotenv", return_value=None),
            patch("time.sleep", return_value=None),
            redirect_stdout(stdout),
            redirect_stderr(stderr),
        ):
            code = cli.main(argv)
        return code, stdout.getvalue(), stderr.getvalue()

    def _build_client_factory(self, transport):
        def factory(*args, **kwargs):
            kwargs["transport"] = transport or FakeTransport([])
            return GetgemsClient(*args, **kwargs)

        return factory

    def test_missing_required_env_returns_error(self):
        code, _stdout, stderr = self.run_main(["balance"], env_override={"GETGEMS_AUTHORIZATION": None})
        self.assertEqual(code, 1)
        self.assertIn("Missing required environment variable", stderr)

    def test_count_zero_is_rejected_by_parser(self):
        with self.assertRaises(SystemExit) as exc:
            cli.parse_args(["mint", "--count", "0", "--name", "A", "--description", "B", "--image", "C"])
        self.assertEqual(exc.exception.code, 2)

    def test_start_index_zero_is_rejected_by_parser(self):
        with self.assertRaises(SystemExit) as exc:
            cli.parse_args(["mint", "--count", "1", "--name", "A", "--description", "B", "--image", "C", "--start-index", "0"])
        self.assertEqual(exc.exception.code, 2)

    def test_format_name_adds_numbering_by_default(self):
        self.assertEqual(cli.format_name("My NFT", 1, numbering=True), "My NFT #1")
        self.assertEqual(cli.format_name("My NFT", 2, numbering=False), "My NFT")

    def test_balance_success(self):
        transport = FakeTransport([(200, {"success": True, "response": {"balance": "2.5"}})])
        code, stdout, stderr = self.run_main(["balance"], transport=transport)
        self.assertEqual(code, 0)
        self.assertEqual("", stderr)
        self.assertIn('"balance": "2.5"', stdout)

    def test_mint_generates_request_ids_and_persists_state(self):
        transport = FakeTransport(
            [
                (200, {"success": True, "response": {"status": "in_queue", "address": "addr1", "url": "url1"}}),
                (200, {"success": True, "response": {"status": "in_queue", "address": "addr2", "url": "url2"}}),
                (200, {"success": True, "response": {"status": "ready", "address": "addr1", "url": "url1"}}),
                (200, {"success": True, "response": {"status": "ready", "address": "addr2", "url": "url2"}}),
            ]
        )
        code, stdout, _stderr = self.run_main(
            [
                "mint",
                "--count",
                "2",
                "--name",
                "My NFT",
                "--description",
                "Desc",
                "--image",
                "https://example.com/nft.png",
                "--request-prefix",
                "drop",
                "--attributes-file",
                str(self.attributes_file),
                "--state-file",
                self.state_file,
                "--status-delay-s",
                "0",
            ],
            transport=transport,
        )
        self.assertEqual(code, 0)
        self.assertIn("drop-1", stdout)
        self.assertIn("drop-2", stdout)
        state = json.loads(Path(self.state_file).read_text(encoding="utf-8"))
        self.assertEqual(len(state["items"]), 2)
        self.assertEqual(state["items"][0]["requestId"], "drop-1")
        self.assertEqual(transport.calls[0]["body"]["name"], "My NFT #1")

    def test_mint_start_index_uses_human_numbering(self):
        transport = FakeTransport(
            [
                (200, {"success": True, "response": {"status": "in_queue", "address": "addr2", "url": "url2"}}),
                (200, {"success": True, "response": {"status": "ready", "address": "addr2", "url": "url2"}}),
            ]
        )
        code, stdout, _stderr = self.run_main(
            [
                "mint",
                "--count",
                "1",
                "--name",
                "My NFT",
                "--description",
                "Desc",
                "--image",
                "https://example.com/nft.png",
                "--request-prefix",
                "drop",
                "--start-index",
                "2",
                "--state-file",
                self.state_file,
                "--status-delay-s",
                "0",
            ],
            transport=transport,
        )
        self.assertEqual(code, 0)
        self.assertIn("creating NFT: drop-2", stdout)
        self.assertEqual(transport.calls[0]["body"]["name"], "My NFT #2")

    def test_resume_skips_existing_items(self):
        Path(self.state_file).write_text(
            json.dumps(
                {
                    "collectionAddress": self.env["GETGEMS_COLLECTION_ADDRESS"],
                    "requestPrefix": "drop",
                    "items": [{"requestId": "drop-1", "status": "ready"}],
                }
            ),
            encoding="utf-8",
        )
        transport = FakeTransport(
            [
                (200, {"success": True, "response": {"status": "in_queue", "address": "addr2", "url": "url2"}}),
                (200, {"success": True, "response": {"status": "ready", "address": "addr1", "url": "url1"}}),
                (200, {"success": True, "response": {"status": "ready", "address": "addr2", "url": "url2"}}),
            ]
        )
        code, stdout, _stderr = self.run_main(
            [
                "mint",
                "--count",
                "2",
                "--name",
                "My NFT",
                "--description",
                "Desc",
                "--image",
                "https://example.com/nft.png",
                "--request-prefix",
                "drop",
                "--state-file",
                self.state_file,
                "--status-delay-s",
                "0",
            ],
            transport=transport,
        )
        self.assertEqual(code, 0)
        self.assertIn("already requested: drop-1", stdout)
        self.assertEqual(len(transport.calls), 3)

    def test_separate_runs_can_continue_numbering_with_start_index(self):
        transport_first = FakeTransport(
            [
                (200, {"success": True, "response": {"status": "in_queue", "address": "addr1", "url": "url1"}}),
                (200, {"success": True, "response": {"status": "ready", "address": "addr1", "url": "url1"}}),
            ]
        )
        code, _stdout, _stderr = self.run_main(
            [
                "mint",
                "--count",
                "1",
                "--name",
                "My NFT",
                "--description",
                "Desc",
                "--image",
                "https://example.com/nft.png",
                "--request-prefix",
                "drop",
                "--state-file",
                self.state_file,
                "--status-delay-s",
                "0",
            ],
            transport=transport_first,
        )
        self.assertEqual(code, 0)
        self.assertEqual(transport_first.calls[0]["body"]["name"], "My NFT #1")

        transport_second = FakeTransport(
            [
                (200, {"success": True, "response": {"status": "in_queue", "address": "addr2", "url": "url2"}}),
                (200, {"success": True, "response": {"status": "ready", "address": "addr1", "url": "url1"}}),
                (200, {"success": True, "response": {"status": "ready", "address": "addr2", "url": "url2"}}),
            ]
        )
        code, stdout, _stderr = self.run_main(
            [
                "mint",
                "--count",
                "1",
                "--name",
                "My NFT",
                "--description",
                "Desc",
                "--image",
                "https://example.com/nft.png",
                "--request-prefix",
                "drop",
                "--start-index",
                "2",
                "--state-file",
                self.state_file,
                "--status-delay-s",
                "0",
            ],
            transport=transport_second,
        )
        self.assertEqual(code, 0)
        self.assertIn("creating NFT: drop-2", stdout)
        self.assertEqual(transport_second.calls[0]["body"]["name"], "My NFT #2")

    def test_status_command_refreshes_from_state(self):
        Path(self.state_file).write_text(
            json.dumps(
                {
                    "items": [
                        {"requestId": "drop-1", "status": "in_queue"},
                        {"requestId": "other-1", "status": "in_queue"},
                    ]
                }
            ),
            encoding="utf-8",
        )
        transport = FakeTransport([(200, {"success": True, "response": {"status": "ready", "address": "addr0"}})])
        code, stdout, _stderr = self.run_main(
            ["status", "--request-prefix", "drop", "--state-file", self.state_file, "--status-delay-s", "0"],
            transport=transport,
        )
        self.assertEqual(code, 0)
        self.assertIn("drop-1: ready", stdout)
        self.assertEqual(len(transport.calls), 1)

    def test_non_json_error_bubbles_as_retry_safe_message(self):
        transport = FakeTransport([RetryableRequestError("HTTP 500 from Getgems: upstream error")])
        code, _stdout, stderr = self.run_main(
            [
                "mint",
                "--count",
                "1",
                "--name",
                "My NFT",
                "--description",
                "Desc",
                "--image",
                "https://example.com/nft.png",
                "--state-file",
                self.state_file,
            ],
            transport=transport,
        )
        self.assertEqual(code, 1)
        self.assertIn("Retry-safe failure", stderr)

    def test_status_marks_failed_on_401(self):
        Path(self.state_file).write_text(
            json.dumps({"items": [{"requestId": "drop-1", "status": "in_queue"}]}),
            encoding="utf-8",
        )
        transport = FakeTransport([ApiResponseError('HTTP 401: {"message":"unauthorized"}')])
        code, _stdout, stderr = self.run_main(
            ["status", "--state-file", self.state_file, "--status-delay-s", "0"],
            transport=transport,
        )
        self.assertEqual(code, 0)
        self.assertIn("Status failed for drop-1", stderr)
        state = json.loads(Path(self.state_file).read_text(encoding="utf-8"))
        self.assertEqual(state["items"][0]["status"], "failed")

    def test_status_handles_429_and_continues(self):
        Path(self.state_file).write_text(
            json.dumps({"items": [{"requestId": "drop-1", "status": "in_queue"}]}),
            encoding="utf-8",
        )
        transport = FakeTransport([ApiResponseError('HTTP 429: {"message":"rate limited"}')])
        code, _stdout, stderr = self.run_main(
            ["status", "--state-file", self.state_file, "--status-delay-s", "0"],
            transport=transport,
        )
        self.assertEqual(code, 0)
        self.assertIn("HTTP 429", stderr)


if __name__ == "__main__":
    unittest.main()
