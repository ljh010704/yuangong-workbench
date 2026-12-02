#!/usr/bin/env python3
"""Security, XSS, SSRF, auth-bypass, account-reject, and N+1 performance regression tests."""
import http.client
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))

import enrich
import gateway
from operations import Operations


class FakeError(Exception):
    def __init__(self, message, status=400):
        self.message, self.status = message, status


class FakePolicy:
    def __init__(self, db_path):
        self.config = {
            'workflow_db': str(db_path),
            'operations_db': str(db_path),
            'supervisor_ids': [1],
            'employees': [{'id': 2, 'username': 'emp1', 'name': '员工1'}],
            'shops': [{'id': 's1', 'alias': 'A', 'name': 'A店'}],
            'business_enabled': True,
            'engine_project_id': 1,
        }

    def actor(self, headers):
        auth = headers.get('Authorization', '')
        if auth == 'Bearer boss-token':
            return {'id': 1, 'username': 'boss'}, True
        if auth == 'Bearer emp-token':
            return {'id': 2, 'username': 'emp1'}, False
        raise gateway.Denied('未登录', 401)

    def upstream(self, method, path, headers=None, body=None):
        return 200, [('Content-Type', 'application/json')], b'{"ok":true}'


class SecurityAndPerfTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name)
        self.orig_store_db = gateway.STORE_QUEUE_DB
        self.orig_app_dist = gateway.app_dist
        self.orig_here = gateway.HERE

        # Prepare isolated runtime/collector-token & dist-v2
        (self.tmp_path / 'runtime').mkdir()
        (self.tmp_path / 'runtime' / 'collector-token').write_text('secret-collector-token-xyz', encoding='utf-8')
        (self.tmp_path / 'app' / 'dist-v2' / 'assets').mkdir(parents=True)
        (self.tmp_path / 'app' / 'dist-v2' / 'index.html').write_text('<!doctype html><html><body>OK</body></html>', encoding='utf-8')
        (self.tmp_path / 'app' / 'dist-v2' / 'assets' / 'logo.svg').write_text('<svg></svg>', encoding='utf-8')
        (self.tmp_path / 'app' / 'workbench-icon-192.png').write_bytes(b'\x89PNG\r\n\x1a\n')

        gateway.STORE_QUEUE_DB = self.tmp_path / 'runtime' / 'store-queue.db'
        gateway.HERE = self.tmp_path / 'app'
        gateway.app_dist = self.tmp_path / 'app' / 'dist-v2'

        self.policy = FakePolicy(self.tmp_path / 'runtime' / 'ops.db')
        self.ops = Operations(self.policy, gateway.Denied, threading.RLock(), lambda: 1730000000.0)
        self.server = gateway.ThreadingHTTPServer(('127.0.0.1', 0), gateway.Handler)
        self.server.policy = self.policy
        self.server.operations = self.ops
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        gateway.STORE_QUEUE_DB = self.orig_store_db
        gateway.app_dist = self.orig_app_dist
        gateway.HERE = self.orig_here
        self.tmp.cleanup()

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=10)
        try:
            hdrs = dict(headers or {})
            data = None
            if body is not None:
                data = json.dumps(body).encode()
                hdrs.setdefault('Content-Type', 'application/json')
            conn.request(method, path, body=data, headers=hdrs)
            resp = conn.getresponse()
            return resp.status, dict(resp.getheaders()), resp.read()
        finally:
            conn.close()

    def test_store_queue_and_a11y_require_auth(self):
        # Unauthenticated requests must be rejected with 403
        for method, path, body in [
            ('GET', '/store-queue', None),
            ('POST', '/api/a11y/store-add', {'names': 'test'}),
            ('GET', '/api/a11y/store-task', None),
            ('POST', '/api/a11y/store-result', {'id': 1, 'status': 'done'}),
            ('GET', '/api/a11y/selectors', None),
            ('GET', '/api/a11y/version', None),
            ('GET', '/api/a11y/apk', None),
            ('POST', '/api/a11y/failure', {'msg': 'x'}),
        ]:
            st, _, _ = self.request(method, path, body)
            self.assertEqual(st, 403, f'{method} {path} should return 403 without auth')

        # Employee token also denied for boss/collector-only store-queue
        st, _, _ = self.request('GET', '/store-queue', headers={'Authorization': 'Bearer emp-token', 'Idempotency-Key': 'sel-test-' + str(time.time_ns())})
        self.assertEqual(st, 403)

        # Valid collector token or boss token succeeds
        st, _, _ = self.request('POST', '/api/a11y/store-add', {'names': '<script>alert(1)</script>'},
                                headers={'X-Collector-Token': 'secret-collector-token-xyz'})
        self.assertEqual(st, 200)

        # Stored XSS payload must be HTML-escaped in /store-queue
        st, hdrs, raw = self.request('GET', '/store-queue', headers={'Authorization': 'Bearer boss-token'})
        self.assertEqual(st, 200)
        html_text = raw.decode('utf-8')
        self.assertNotIn('<script>alert(1)</script>', html_text)
        self.assertIn('&lt;script&gt;alert(1)&lt;/script&gt;', html_text)
        self.assertIn('Content-Security-Policy', hdrs)

    def test_intake_a11y_auth_bypass_fixed(self):
        # Even from 127.0.0.1 with arbitrary fake Authorization header, must be rejected!
        st, _, _ = self.request('POST', '/api/intake-a11y', {'records': []},
                                headers={'Authorization': 'Bearer totally-fake'})
        self.assertEqual(st, 403)
        st, _, _ = self.request('POST', '/api/intake-a11y', {'records': []})
        self.assertEqual(st, 403)
        # With valid collector token, succeeds
        st, _, _ = self.request('POST', '/api/intake-a11y', {'records': []},
                                headers={'X-Collector-Token': 'secret-collector-token-xyz'})
        self.assertEqual(st, 200)

    def test_security_headers_docs_block_favicon_and_mime(self):
        # /workbench has CSP, X-Frame-Options, Referrer-Policy
        st, hdrs, _ = self.request('GET', '/workbench')
        self.assertEqual(st, 200)
        self.assertIn('Content-Security-Policy', hdrs)
        self.assertEqual(hdrs.get('X-Frame-Options'), 'DENY')
        self.assertEqual(hdrs.get('Referrer-Policy'), 'strict-origin-when-cross-origin')

        # /api/v1/docs.json must not be publicly accessible
        st, _, _ = self.request('GET', '/api/v1/docs.json')
        self.assertIn(st, (401, 403))

        # /favicon.ico returns 200 PNG
        st, hdrs, _ = self.request('GET', '/favicon.ico')
        self.assertEqual(st, 200)
        self.assertEqual(hdrs.get('Content-Type'), 'image/png')

        # /v2/assets/*.svg returns image/svg+xml (not text/css)
        st, hdrs, _ = self.request('GET', '/v2/assets/logo.svg')
        self.assertEqual(st, 200)
        self.assertIn('image/svg+xml', hdrs.get('Content-Type', ''))

    def test_enrich_ssrf_and_flag_injection_blocked(self):
        for bad_url in [
            'http://127.0.0.1:3460/api/v1/info',
            'http://192.168.1.1/admin',
            'file:///etc/passwd',
            '-o /tmp/pwned https://v.douyin.com/abc',
            'https://evil.example.com/v.douyin.com',
        ]:
            self.assertEqual(enrich.parse(bad_url), {}, f'Should reject {bad_url}')
        self.assertTrue(enrich._is_allowed_url('https://v.douyin.com/i12345/'))
        self.assertFalse(enrich._is_global_ip('127.0.0.1'))
        self.assertFalse(enrich._is_global_ip('192.168.1.10'))
        self.assertFalse(enrich._is_global_ip('10.0.0.1'))

    def test_bootstrap_n_plus_one_eliminated(self):
        # Seed 200 tasks + 200 notifications and count actual SQL statements executed by bootstrap()
        now = 1730000000.0
        with self.ops.db() as db:
            for i in range(200):
                tid = f'task-{i}'
                db.execute(
                    "INSERT INTO tasks(id,title,instructions,employee_id,shop_ids,urgent,status,created,eligible_at,source) "
                    "VALUES(?,?,?,?,?,'0','queued',?,?,'manual')",
                    (tid, f'测试任务 {i}', '说明', 2, '["s1"]', now - i * 60, now - i * 60)
                )
                db.execute(
                    "INSERT INTO notifications(id,user_id,task_id,kind,title,body,created,due_at,available_at,dedupe) "
                    "VALUES(?,?,?,'dispatch','新任务','内容',?,?,?,?)",
                    (f'noti-{i}', 1, tid, now - i * 60, now - i * 60, now - i * 60, f'dedupe-{i}')
                )
        query_count = 0
        def trace_cb(_sql):
            nonlocal query_count
            query_count += 1

        with self.ops.db() as db:
            db.set_trace_callback(trace_cb)
            res = self.ops.bootstrap(db, {'id': 1, 'username': 'boss'}, True)
            db.set_trace_callback(None)

        self.assertGreaterEqual(len(res['tasks']), 200)
        # Before optimization: 200 tasks * ~9 + 200 notifs * 2 = ~2,200+ SQL queries.
        # After batch prefetch: constant ~45-80 queries regardless of task/notification count!
        print(f'\n[PERF] bootstrap() with 200 tasks + 200 notifications executed only {query_count} SQL queries.')
        self.assertLess(query_count, 120, f'Expected <120 SQL queries, got {query_count}')

    def test_accounts_reject_pending_registration(self):
        from accounts import Accounts
        acc = Accounts(self.ops)
        with self.ops.db() as db:
            db.execute("INSERT INTO managed_accounts VALUES(99,'spam_user','测试注册','pending',0,1730000000.0)")
        res = acc.route({'id': 1, 'username': 'boss'}, True, 'POST', '/accounts/reject', {'user_id': 99}, {})
        self.assertIn('已拒绝', res['message'])
        with self.ops.db() as db:
            status = db.execute("SELECT status FROM managed_accounts WHERE id=99").fetchone()[0]
        self.assertEqual(status, 'rejected')



    def test_bootstrap_sub_95ms_cache_gzip_etag_and_404_html(self):
        # Seed 200 tasks + 200 notifications
        now = 1730000000.0
        with self.ops.db() as db:
            for i in range(200):
                tid = f'perf-t-{i}'
                db.execute(
                    "INSERT INTO tasks(id,title,instructions,employee_id,shop_ids,urgent,status,created,eligible_at,source) "
                    "VALUES(?,?,?,?,?,'0','queued',?,?,'manual')",
                    (tid, f'性能测试任务 {i}', '说明', 2, '["s1"]', now - i * 60, now - i * 60)
                )
        # 1. Cold HTTP bootstrap with gzip
        t0 = time.perf_counter()
        st, hdrs, raw = self.request('GET', '/api/v1/ops/bootstrap',
                                     headers={'Authorization': 'Bearer boss-token', 'Accept-Encoding': 'gzip'})
        cold_ms = (time.perf_counter() - t0) * 1000.0
        self.assertEqual(st, 200)
        self.assertEqual(hdrs.get('Content-Encoding'), 'gzip')
        self.assertIn('Server-Timing', hdrs)
        etag = hdrs.get('ETag')
        self.assertTrue(etag)

        # 2. Warm cached gzip bootstrap (< 95ms, typically < 5ms)
        t1 = time.perf_counter()
        st2, hdrs2, raw2 = self.request('GET', '/api/v1/ops/bootstrap',
                                        headers={'Authorization': 'Bearer boss-token', 'Accept-Encoding': 'gzip'})
        warm_ms = (time.perf_counter() - t1) * 1000.0
        self.assertEqual(st2, 200)
        self.assertEqual(raw, raw2)
        self.assertLess(warm_ms, 95.0, f'Warm cached bootstrap took {warm_ms:.1f}ms')

        # 3. ETag 304 Not Modified (< 95ms, 0 bytes)
        t2 = time.perf_counter()
        st3, hdrs3, raw3 = self.request('GET', '/api/v1/ops/bootstrap',
                                        headers={'Authorization': 'Bearer boss-token', 'If-None-Match': etag})
        etag_ms = (time.perf_counter() - t2) * 1000.0
        self.assertEqual(st3, 304)
        self.assertEqual(len(raw3), 0)
        self.assertLess(etag_ms, 95.0, f'304 ETag bootstrap took {etag_ms:.1f}ms')

        # 4. Branded HTML 404 for browser vs JSON 404 for API
        st4, hdrs4, raw4 = self.request('GET', '/non-existent-page', headers={'Accept': 'text/html'})
        self.assertEqual(st4, 404)
        self.assertIn('text/html', hdrs4.get('Content-Type', ''))
        self.assertIn('展秋运营', raw4.decode('utf-8'))

        print(f'\n[LATENCY] 200-task bootstrap: cold={cold_ms:.1f}ms | warm_gzip={warm_ms:.1f}ms | etag_304={etag_ms:.1f}ms')


    def test_tasks_pagination_and_slim_bootstrap(self):
        now = 1730000000.0
        old_ts = now - 10 * 86400
        with self.ops.db() as db:
            for i in range(120):
                db.execute(
                    "INSERT INTO tasks(id,title,instructions,employee_id,shop_ids,urgent,status,created,eligible_at,source) "
                    "VALUES(?,?,?,?,?,'0','completed',?,?,'manual')",
                    (f'old-done-{i}', f'历史完成任务 {i}', '说明', 2, '["s1"]', old_ts - i * 60, old_ts - i * 60)
                )
            for i in range(5):
                db.execute(
                    "INSERT INTO tasks(id,title,instructions,employee_id,shop_ids,urgent,status,created,eligible_at,source) "
                    "VALUES(?,?,?,?,?,'0','queued',?,?,'manual')",
                    (f'open-{i}', f'当前待办 {i}', '说明', 2, '["s1"]', now - i * 60, now - i * 60)
                )
        st, _, raw = self.request('GET', '/api/v1/ops/bootstrap', headers={'Authorization': 'Bearer boss-token'})
        self.assertEqual(st, 200)
        boot = json.loads(raw)
        # Old completed tasks (>3 days) must NOT bloat bootstrap!
        self.assertEqual(len(boot['tasks']), 5)
        self.assertEqual(boot['task_counts']['completed'], 120)
        self.assertEqual(boot['task_counts']['all'], 125)

        # Paginated /api/v1/ops/tasks retrieves historical completed tasks cleanly
        st1, hdr1, r1 = self.request('GET', '/api/v1/ops/tasks?status=completed&page=1&page_size=20',
                                     headers={'Authorization': 'Bearer boss-token'})
        self.assertEqual(st1, 200)
        p1 = json.loads(r1)
        self.assertEqual(len(p1['items']), 20)
        self.assertEqual(p1['total'], 120)
        self.assertTrue(p1['has_more'])

        st2, _, r2 = self.request('GET', '/api/v1/ops/tasks?status=completed&page=2&page_size=20',
                                  headers={'Authorization': 'Bearer boss-token'})
        self.assertEqual(st2, 200)
        p2 = json.loads(r2)
        self.assertEqual(len(p2['items']), 20)
        self.assertNotEqual(p1['items'][0]['id'], p2['items'][0]['id'])
        print(f"\n[PAGINATION] bootstrap tasks={len(boot['tasks'])}/125 | page1={len(p1['items'])} total={p1['total']} Server-Timing={hdr1.get('Server-Timing')}")


    def test_selection_logic_fixes_and_n_plus_one(self):
        with self.ops.db() as db:
            db.execute("INSERT OR IGNORE INTO brand_restrictions VALUES('测试禁售牌','禁售','')")
            sid_real = db.execute('SELECT id FROM shops LIMIT 1').fetchone()[0]
            db.execute('UPDATE shop_profiles SET employee_id=2, enabled=1 WHERE shop_id=?', (sid_real,))
        text = (
            "https://v.douyin.com/bad111/ 测试禁售牌高端礼盒装\n"
            "https://v.douyin.com/good222/ 普通手工冻干草莓脆"
        )
        st, _, raw = self.request('POST', '/api/v1/ops/selection/submit', {'text': text},
                                  headers={'Authorization': 'Bearer emp-token', 'Idempotency-Key': 'sel-test-' + str(time.time_ns())})
        self.assertEqual(st, 200)
        res = json.loads(raw)
        self.assertEqual(res['added'], 2)
        self.assertEqual(res['restricted_count'], 1)
        with self.ops.db() as db:
            ov_count = db.execute("SELECT COUNT(*) FROM selection_overrides").fetchone()[0]
            good_row = db.execute("SELECT title, restricted_json FROM selection_items WHERE url='https://v.douyin.com/good222/'").fetchone()
            bad_row = db.execute("SELECT id, restricted_json FROM selection_items WHERE url='https://v.douyin.com/bad111/'").fetchone()
        self.assertEqual(ov_count, 0)
        self.assertEqual(good_row['restricted_json'], '')
        self.assertIn('普通手工冻干草莓脆', good_row['title'])
        self.assertIn('测试禁售牌', bad_row['restricted_json'])

        st_c, _, raw_c = self.request('POST', '/api/v1/ops/selection/claim', {},
                                      headers={'Authorization': 'Bearer emp-token', 'Idempotency-Key': 'sel-test-' + str(time.time_ns())})
        self.assertEqual(st_c, 200)
        bid = json.loads(raw_c)['id']
        self.assertEqual(json.loads(raw_c)['count'], 1)

        st_s, _, _ = self.request('POST', f'/api/v1/ops/selection/{bid}/shop', {'shop_id': sid_real},
                                  headers={'Authorization': 'Bearer emp-token', 'Idempotency-Key': 'sel-test-' + str(time.time_ns())})
        self.assertEqual(st_s, 200)

        st_cl, _, _ = self.request('POST', '/api/v1/ops/selection/clear-flag', {'item_id': bad_row['id']},
                                   headers={'Authorization': 'Bearer emp-token', 'Idempotency-Key': 'sel-test-' + str(time.time_ns())})
        self.assertEqual(st_cl, 200)
        with self.ops.db() as db:
            ov_count2 = db.execute("SELECT COUNT(*) FROM selection_overrides").fetchone()[0]
        self.assertEqual(ov_count2, 1)

        now = 1730000000.0
        with self.ops.db() as db:
            for i in range(40):
                b_id = f'batch-perf-{i}'
                db.execute("INSERT INTO selection_batches(id,employee_id,created) VALUES(?,2,?)", (b_id, now - i * 10))
        q_cnt = 0
        def trace_cb(_sql):
            nonlocal q_cnt
            q_cnt += 1
        with self.ops.db() as db:
            db.set_trace_callback(trace_cb)
            self.ops.selection.get(db, {'id': 1, 'username': 'boss'}, True)
            db.set_trace_callback(None)
        print(f'\n[SELECTION PERF] 40+ batches Selection.get() executed only {q_cnt} SQL queries.')
        self.assertLess(q_cnt, 35)

if __name__ == '__main__':
    unittest.main(verbosity=2)
