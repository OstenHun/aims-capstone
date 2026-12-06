"""Masking of credential values. Every value here is synthetic, assembled at run time from repeated
characters, so no file holds anything shaped like a real key."""

import unittest
from unittest.mock import patch
from uuid import UUID

from aims_ingestion.notion import Notion
from aims_ingestion.redact import MARK, mask, mask_block

MIXED40 = "Ab3" * 13 + "x"
B64 = "QUJD" * 12


class MaskTests(unittest.TestCase):
    def assertMasked(self, text, expected):
        self.assertEqual(mask(text), expected)
        self.assertEqual(mask(expected), expected)  # masking twice changes nothing

    def test_service_formats_go_whole(self):
        for value in ("AKIA" + "Q" * 16, "ghp_" + "a1" * 18, "github_pat_" + "b2" * 25, "ntn_" + "c3" * 22,
                      "secret_" + "d4" * 21, "AIza" + "e5" * 17 + "f", "sk-proj-" + "g6" * 12, "xoxb-" + "1" * 12,
                      "hvs." + "h7" * 13, "s." + "Ab1" * 8, "gAAAAA" + "k8" * 45,
                      "eyJ" + "a" * 12 + ".eyJ" + "b" * 12 + "." + "c" * 12):
            with self.subTest(value=value[:8]):
                self.assertMasked(f"값: {value} 끝", f"값: {MARK} 끝")

    def test_labels_and_addresses_stay(self):
        cases = {
            f"https://discord.com/api/webhooks/{'1' * 18}/{'Zz-9' * 10}":
                f"https://discord.com/api/webhooks/{MARK}",
            f"https://hooks.slack.com/services/{'T0/B1/' * 5}": f"https://hooks.slack.com/services/{MARK}",
            f"Unseal Key 3: {B64}": f"Unseal Key 3: {MARK}",
            f"Initial Root Token: hvs.{'Q1' * 12}": f"Initial Root Token: {MARK}",
            f"client-key-data: {B64}": f"client-key-data: {MARK}",
            f"Authorization: Bearer {'Tk9.' * 8}": f"Authorization: Bearer {MARK}",
            f"x-subject-token: {'f0' * 20}": f"x-subject-token: {MARK}",
            "connection = mysql+pymysql://nova:Pw9zz@10.0.0.1/nova": f"connection = mysql+pymysql://nova:{MARK}@10.0.0.1/nova",
        }
        for text, expected in cases.items():
            with self.subTest(text=text[:20]):
                self.assertMasked(text, expected)

    def test_private_key_block_with_or_without_its_end(self):
        block = "-----BEGIN PRIVATE KEY-----\\n" + B64 + "\\n-----END PRIVATE KEY-----\\n"
        self.assertMasked('{"private_key": "' + block + '", "x": 1}', '{"private_key": "' + MARK + '\\n", "x": 1}')
        self.assertMasked("-----BEGIN RSA PRIVATE KEY-----\n" + B64 + "\n" + B64, MARK)

    def test_setting_names_that_end_in_a_credential_word(self):
        for name in ("POSTGRES_PASSWORD", "ansible_become_password", "ansible_ssh_pass", "metadata_proxy_shared_secret",
                     "memcache_secret_key", "S3_SECRET_ACCESS_KEY", "S3_ACCESS_KEY_ID", "KEYCLOAK_CLIENT_SECRET",
                     "CF_DNS_API_TOKEN", "NOTION_TOKEN", "private_key_id", "MASTER_PASSWORD", "OS_PASSWORD"):
            for written, expected in ((f"{name}={MIXED40}", f"{name}={MARK}"), (f"{name}: shortpw", f"{name}: {MARK}"),
                                      (f'"{name}": "{MIXED40}"', f'"{name}": "{MARK}"')):
                with self.subTest(written=written[:30]):
                    self.assertMasked(written, expected)

    def test_bare_labels_need_a_value_that_sets_one(self):
        self.assertMasked(f"password = {MIXED40}", f"password = {MARK}")
        self.assertMasked("Password: zz12345678", f"Password: {MARK}")
        self.assertMasked("비밀번호: 1234", f"비밀번호: {MARK}")
        self.assertMasked("access_key=AB12CD34EF56GH78IJ90", f"access_key={MARK}")
        self.assertMasked(f"토큰: {MIXED40}", f"토큰: {MARK}")
        self.assertMasked("password: Abcdefghi 사용자", f"password: {MARK} 사용자")
        self.assertMasked("관리자 계정의 비밀번호는 Zz1234!x 입니다.", f"관리자 계정의 비밀번호는 {MARK} 입니다.")
        self.assertMasked("모든 비밀번호는 9999로 같다", f"모든 비밀번호는 {MARK}로 같다")
        # A JSON field name, a word, a short Korean label value: no digit, so not a password line.
        for text in ('"password": "string"', "password: required", "비밀번호: Vault에서", "토큰: abcdefgh",
                     "비밀번호=AbcdefAbcd", "토큰: Ab12", "비밀번호는 8자 이상", "password: keycloak",
                     "토큰은 Ab12345678901234"):
            with self.subTest(text=text):
                self.assertEqual(mask(text), text)

    def test_false_matches_from_the_audit_stay(self):
        # Code variables, setting names, file modes, references and paths the audit had to set aside.
        for text in ("String token = request.getHeader(AUTH);", "token = jwt.encode(payload, key)",
                     "accessToken: res.data.accessToken", "fernet_token_expiry: 86400", "ceph_private_key_mode: 0600",
                     "horizon_security_password_validator: '^.{8,}$'", "osprofiler_secret: /etc/kolla/osprofiler",
                     "OIDCTokenBindingPolicy: disabled", "refresh_token: tokenvalue", "maxTokens: 4096",
                     "DB_PASSWORD=${DB_PASSWORD}", "password: <your-password>", "secret: settings.db_secret",
                     "rbd_secret_uuid: 1b2c3d4e-0000-4000-8000-000000000000", "시크릿은 Vault로 통일한다",
                     "토큰은 만료된다", "MOLECULE_TARGET_PRIVATE_KEY_FILE=keys/id_rsa", "s." + "Ab1" * 9 + "x"):
            with self.subTest(text=text[:30]):
                self.assertEqual(mask(text), text)

    def test_a_skipped_line_does_not_hide_a_setting_inside_it(self):
        self.assertMasked(f"env: DB_PASSWORD={MIXED40}", f"env: DB_PASSWORD={MARK}")

    def test_edges_found_in_review(self):
        cases = {
            'DB_PASSWORD="Alpha 42 Bravo" next': f'DB_PASSWORD="{MARK}" next',  # quoted, with spaces
            "DB_PASSWORD='xy'": f"DB_PASSWORD='{MARK}'",
            "DB_PASSWORD='조각42'": f"DB_PASSWORD='{MARK}'",
            "DB_PASSWORD='my-Blue42!'": f"DB_PASSWORD='{MARK}'",
            "API_KEY=sk-" + "a" * 22 + "!Z9 끝": f"API_KEY={MARK} 끝",  # the format's mark takes the rest
            "AKIA" + "Q" * 16 + "를 교체": f"{MARK}를 교체",  # a Korean particle right after the key
            "postgresql://u:Ab4cd@[::1]/db": f"postgresql://u:{MARK}@[::1]/db",
            "주소postgres://u:Ab4cd@db/x": f"주소postgres://u:{MARK}@db/x",
        }
        for text, expected in cases.items():
            with self.subTest(text=text[:20]):
                self.assertMasked(text, expected)
        for text in ("DB_PASSWORD=getpass()", "if DB_PASSWORD==expected_value:", '"password": "Required field"'):
            with self.subTest(text=text):
                self.assertEqual(mask(text), text)

    def test_edges_found_in_the_second_review(self):
        cases = {
            'DB_PASSWORD="' + "Q" * 501 + '"': f'DB_PASSWORD="{MARK}"',  # long quoted value
            'DB_PASSWORD="Alpha42': f'DB_PASSWORD="{MARK}',  # no closing quote
            'DB_PASSWORD="Blue42(start"': f'DB_PASSWORD="{MARK}"',
            'DB_PASSWORD="Blue42;secretKeyRef"': f'DB_PASSWORD="{MARK}"',
            'password="Blue42한글"': f'password="{MARK}"',
            "AIza" + "x" * 34 + "-를 교체": f"{MARK}를 교체",
            "+postgresql://u:Blue42@local/db": f"+postgresql://u:{MARK}@local/db",
        }
        for text, expected in cases.items():
            with self.subTest(text=text[:24]):
                self.assertMasked(text, expected)
        for text in ("https://docs.invalid:8443?q=@", f"{MARK}(https://docs.invalid/a)",
                     '"password": "must be at least 8 characters"'):
            with self.subTest(text=text):
                self.assertEqual(mask(text), text)
        # A header quoted in a sentence does not open a key over the following blocks.
        _, open_key = mask_block("The expected header is `-----BEGIN PRIVATE KEY-----`.")
        self.assertFalse(open_key)
        self.assertEqual(mask_block("Meeting notes", open_key), ("Meeting notes", False))

    def test_edges_found_in_the_third_review(self):
        cases = {
            'password="Blue 42"': f'password="{MARK}"',
            'DB_PASSWORD="Abcd 1234"': f'DB_PASSWORD="{MARK}"',
            'DB_PASSWORD="abc;1234"': f'DB_PASSWORD="{MARK}"',
            'DB_PASSWORD="ab\\"cd12" x': f'DB_PASSWORD="{MARK}" x',  # an escaped quote inside
            'API_KEY="sk-' + "a" * 22 + '(Z9"': f'API_KEY="{MARK}"',
            "AKIA" + "Q" * 16 + "-교체": f"{MARK}교체",  # the hyphen goes with the mark
            'DB_PASSWORD="Blue42 Alpha99\n다음 줄': f'DB_PASSWORD="{MARK}\n다음 줄',
        }
        for text, expected in cases.items():
            with self.subTest(text=text[:24]):
                self.assertMasked(text, expected)
        for text in ("DB_PASSWORD=valueFrom.secretKeyRef.name", '"password": "최소8자"'):
            with self.subTest(text=text):
                self.assertEqual(mask(text), text)
        masked, open_key = mask_block('private_key: "-----BEGIN PRIVATE KEY-----')
        self.assertTrue(open_key)
        self.assertEqual(mask_block("QUJDRA==", open_key), (MARK, True))
        import time
        started = time.perf_counter()
        mask("a+" * 20000)
        self.assertLess(time.perf_counter() - started, 1.0)

    def test_project_names_are_masked_where_stored_not_where_selected(self):
        from aims_ingestion.sync import Page
        page = Page("p", "t", "DB_PASSWORD=Blue42", "Done", False, "s")
        source = type("Source", (), {"source_id": "s", "project": "DB_PASSWORD=Blue42"})()
        self.assertTrue(page.selected(source))
        self.assertEqual(page.details()["project"], f"DB_PASSWORD={MARK}")

    def test_dotted_names_are_searched_in_linear_time(self):
        import time
        started = time.perf_counter()
        mask("node." * 20000)
        self.assertLess(time.perf_counter() - started, 1.0)

    def test_a_key_split_over_paragraphs(self):
        blocks = ["앞 문단", "-----BEGIN PRIVATE KEY-----", B64, B64, "-----END PRIVATE KEY----- 뒤", "다음 문단"]
        masked, open_key = [], False
        for text in blocks:
            text, open_key = mask_block(text, open_key)
            masked.append(text)
        self.assertEqual(masked, ["앞 문단", MARK, MARK, MARK, f"{MARK} 뒤", "다음 문단"])
        self.assertFalse(open_key)


class NotionMaskingTests(unittest.TestCase):
    def test_excerpts_headings_and_title_are_masked_before_splitting(self):
        page, block, heading = (str(UUID(int=i)) for i in (1, 2, 3))
        value = "Q9" * 600  # a long value across the 1000-character excerpt edge
        blocks = [
            {"id": heading, "type": "heading_2", "has_children": False,
             "heading_2": {"rich_text": [{"plain_text": f"API_KEY={MIXED40}"}]}},
            {"id": block, "type": "code", "has_children": False,
             "code": {"rich_text": [{"plain_text": "x" * 990 + f" ROOT_PASSWORD={value} 끝"}]}},
        ]
        notion = Notion("token", str(UUID(int=9)), None, dict)
        with patch.object(notion, "_list", return_value=iter(blocks)):
            chunks = notion.chunks(page)
        self.assertEqual([chunk["text"] for chunk in chunks],
                         [f"API_KEY={MARK}", "x" * 990 + " ROOT_PASS", f"WORD={MARK} 끝"])
        self.assertEqual(chunks[1]["heading"], f"API_KEY={MARK}")
        self.assertFalse(any(value[:20] in chunk["text"] for chunk in chunks))

        raw = {"id": page, "last_edited_time": "2026-11-25T00:00:00.000Z", "parent": {}, "properties": {
            "이름": {"type": "title", "title": [{"plain_text": f"NOTION_TOKEN={MIXED40} 연결"}]}}}
        self.assertEqual(Notion._page(raw).title, f"NOTION_TOKEN={MARK} 연결")


if __name__ == "__main__":
    unittest.main()
