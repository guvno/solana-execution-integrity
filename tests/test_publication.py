"""Check publication heuristics with generated, disposable examples."""

import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from scripts.check_publication import MAX_FILE_BYTES, scan, scan_blob, scan_text


def rules_for(text: str) -> set[str]:
    return {finding.rule for finding in scan_text("example.txt", text)}


def url_for(authority: str, suffix: str = "", scheme: str = "https") -> str:
    return scheme + ":" + "//" + authority + suffix


class TextPublicationTests(unittest.TestCase):
    def test_public_documents_and_digest_strings_pass(self):
        text = "\n".join([
            "Synthetic reference model.",
            url_for("solana.com", "/docs/rpc/http/sendtransaction"),
            "digest=" + "a" * 64,
            "commit=" + "b" * 40,
        ])
        self.assertEqual(rules_for(text), set())

    def test_generated_access_token_shapes_are_reported(self):
        cases = [
            ("gh" + "p_" + "R" * 28, "github-token"),
            ("github" + "_pat_" + "S" * 40, "github-token"),
            ("sk" + "-" + "T" * 32, "api-token"),
            ("sk" + "-proj-" + "U" * 32, "api-token"),
            ("AK" + "IA" + "V" * 16, "cloud-access-key"),
        ]
        for text, expected in cases:
            with self.subTest(rule=expected):
                self.assertIn(expected, rules_for(text))

    def test_generated_private_key_header_is_reported(self):
        for kind in ("", "RSA ", "EC "):
            header = "-----" + "BEGIN " + kind + "PRIVATE" + " KEY-----"
            self.assertIn("private-key-block", rules_for(header))

    def test_assigned_secret_shape_is_reported(self):
        text = "api" + "_key" + ' = "' + "opaque-value" + '"'
        self.assertIn("assigned-secret", rules_for(text))

    def test_generated_byte_arrays_are_reported(self):
        for count in (32, 64):
            text = "[" + ", ".join(str(value) for value in range(count)) + "]"
            with self.subTest(count=count):
                self.assertIn("possible-keypair-array", rules_for(text))

    def test_non_keypair_arrays_are_not_misclassified(self):
        for values in ([0] * 33, [0] * 31 + [256]):
            text = "[" + ", ".join(map(str, values)) + "]"
            self.assertNotIn("possible-keypair-array", rules_for(text))

    def test_generated_base58_shapes_are_reported(self):
        for length in (32, 44, 88):
            with self.subTest(length=length):
                self.assertIn("possible-wallet-or-key", rules_for("H" * length))

    def test_private_email_is_reported_but_github_noreply_is_allowed(self):
        private = "fixture-author" + "@" + "mail.invalid"
        public = "12345+fixture-author" + "@" + "users.noreply.github.com"
        impostor = public + ".invalid"
        self.assertIn("personal-email", rules_for(private))
        self.assertNotIn("personal-email", rules_for(public))
        self.assertIn("personal-email", rules_for(impostor))

    def test_ip_and_user_paths_are_reported(self):
        address = ".".join(["192", "0", "2", "9"])
        unix_path = "/" + "home" + "/" + "fixture" + "/data"
        windows_path = "C:" + "\\" + "Users" + "\\" + "fixture" + "\\data"
        self.assertIn("ip-address", rules_for(address))
        self.assertIn("absolute-user-path", rules_for(unix_path))
        self.assertIn("absolute-user-path", rules_for(windows_path))

    def test_unreviewed_urls_are_reported(self):
        cases = [
            url_for("unknown.invalid"),
            url_for("github.com.invalid"),
            url_for("github.com", scheme="http"),
            url_for("reviewer:opaque" + "@" + "github.com"),
            url_for("github.com", "/example?value=opaque"),
            url_for("github.com", "/example#value=opaque"),
            url_for("github.com:444"),
            url_for("github.com:notaport"),
        ]
        for text in cases:
            with self.subTest(url=text):
                self.assertIn("unreviewed-url", rules_for(text))

    def test_allowed_https_url_with_explicit_default_port_passes(self):
        self.assertNotIn("unreviewed-url", rules_for(url_for("github.com:443", "/guvno")))

    def test_findings_reveal_location_and_rule_without_secret_text(self):
        secret = "gh" + "p_" + "R" * 28
        findings = scan_text("example.txt", "public line\n" + secret)
        tokens = [finding for finding in findings if finding.rule == "github-token"]
        self.assertEqual(len(tokens), 1)
        self.assertEqual(tokens[0].line, 2)
        self.assertNotIn(secret, repr(tokens[0]))


class BlobPublicationTests(unittest.TestCase):
    def test_sensitive_file_extensions_are_reported(self):
        names = [".env", ".env.example", "key.pem", "secret.key", "data.db", "data.sqlite3-wal", "debug.log"]
        for name in names:
            with self.subTest(name=name):
                self.assertIn("sensitive-file-type", {item.rule for item in scan_blob(name, b"sample")})

    def test_invalid_utf8_is_reported(self):
        findings = scan_blob("sample.bin", bytes([255, 254]))
        self.assertIn("binary-file-needs-review", {item.rule for item in findings})

    def test_nul_binary_is_reported_even_when_utf8_decodes(self):
        findings = scan_blob("sample.bin", bytes([0, 1]))
        self.assertIn("binary-file-needs-review", {item.rule for item in findings})

    def test_oversized_file_is_reported(self):
        findings = scan_blob("large.txt", b"." * (MAX_FILE_BYTES + 1))
        self.assertEqual([item.rule for item in findings], ["oversized-file"])

    def test_source_text_and_standard_whitespace_pass(self):
        self.assertEqual(scan_blob("sample.py", b"print('synthetic')\n\t\r\n"), [])


class RepositoryPublicationTests(unittest.TestCase):
    @unittest.skipUnless(hasattr(os, "symlink"), "symlinks are unavailable")
    def test_symbolic_links_are_flagged_without_reading_target(self):
        with TemporaryDirectory() as directory:
            parent = Path(directory)
            root = parent / "repo"
            root.mkdir()
            outside = parent / "outside.txt"
            outside.write_text("gh" + "p_" + "R" * 28, encoding="utf-8")
            try:
                (root / "linked.txt").symlink_to(outside)
            except (NotImplementedError, OSError) as error:
                self.skipTest(str(error))
            findings, files, revisions = scan(root)
            self.assertEqual([item.rule for item in findings], ["symbolic-link-needs-review"])
            self.assertEqual((files, revisions), (0, 0))

    def test_file_count_and_no_history_default(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "README.md").write_text("Synthetic model.\n", encoding="utf-8")
            findings, files, revisions = scan(root)
            self.assertEqual((findings, files, revisions), ([], 1, 0))

    @unittest.skipUnless(shutil.which("git"), "git is required for a history fixture")
    def test_history_detects_private_author_email(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            subprocess.run(["git", "init", "-q", str(root)], check=True, capture_output=True)
            (root / "README.md").write_text("Synthetic history fixture.\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(root), "add", "README.md"], check=True, capture_output=True)
            private_email = "fixture-author" + "@" + "mail.invalid"
            identity = {
                **os.environ,
                "GIT_AUTHOR_NAME": "Fixture Author",
                "GIT_AUTHOR_EMAIL": private_email,
                "GIT_COMMITTER_NAME": "Fixture Author",
                "GIT_COMMITTER_EMAIL": private_email,
            }
            subprocess.run([
                "git", "-C", str(root), "-c", "user.name=Fixture Author",
                "-c", "user.email=" + private_email, "-c", "commit.gpgsign=false",
                "commit", "-q", "-m", "Synthetic fixture",
            ], check=True, capture_output=True, env=identity)
            self.assertEqual(scan(root)[0], [])
            findings, files, revisions = scan(root, history=True)
            author_findings = [item for item in findings if item.rule == "personal-email"]
            self.assertEqual((files, revisions), (1, 1))
            self.assertEqual(len(author_findings), 2)
            self.assertTrue(all(item.path.endswith("/commit") for item in author_findings))


if __name__ == "__main__":
    unittest.main()
