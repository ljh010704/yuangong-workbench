import os, sys, tempfile, threading, time, unittest, uuid, json
from pathlib import Path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'app')))
class Error(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.message = message
        self.status = status
from operations import Operations

class Base:
    def __init__(self, path):
        self.config = {
            'operations_db': str(path),
            'supervisor_ids': [1],
            'employees': [{'id': 2, 'username': 'emp1', 'name': '小张'}],
        }

class SelectionIssuesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.lock = threading.RLock()
        self.base = Base(Path(self.tmp.name) / 'ops.db')
        self.ops = Operations(self.base, Error, self.lock, lambda: time.time())
        self.boss = {'id': 1, 'username': 'boss', 'name': '老板'}
        self.emp = {'id': 2, 'username': 'emp1', 'name': '小张'}

    def tearDown(self):
        self.tmp.cleanup()

    def call(self, path, value=None, user=None, boss=False):
        user = user or (self.boss if boss else self.emp)
        with self.lock:
            return self.ops.route(
                user, boss,
                'POST' if value is not None else 'GET',
                '/api/v1/ops' + path,
                b'' if value is None else json.dumps(value).encode(),
                str(uuid.uuid4()),
            )

    def test_flag_issue_delete_and_restore_and_match_urls(self):
        url1 = 'https://v.douyin.com/abc111/'
        url2 = 'https://v.douyin.com/abc222/'
        self.call('/selection/submit', {'text': f'测试商品A {url1}\n测试商品B {url2}'})
        matched = self.call('/selection/match-urls', {'urls': [url1, 'https://v.douyin.com/notfound/']})
        self.assertIn(url1, matched['matches'])
        self.assertNotIn('https://v.douyin.com/notfound/', matched['matches'])
        item1_id = matched['matches'][url1]['id']

        res = self.call(f'/selection/item/{item1_id}/flag-issue', {'reason': '商品已下架', 'detail': '抖音页面提示售罄'})
        self.assertEqual(res['id'], item1_id)

        view = self.call('/selection')
        self.assertEqual(view['available'], 1)
        self.assertEqual(len(view['issues']), 1)
        self.assertEqual(view['issues'][0]['id'], item1_id)

        self.call(f'/selection/item/{item1_id}/resolve-issue', {'action': 'restore'})
        view2 = self.call('/selection')
        self.assertEqual(view2['available'], 2)
        self.assertEqual(len(view2['issues']), 0)

        self.call(f'/selection/item/{item1_id}/flag-issue', {'reason': '品牌必填无无品牌'})
        self.call(f'/selection/item/{item1_id}/resolve-issue', {'action': 'delete'}, boss=True)
        view3 = self.call('/selection', boss=True)
        self.assertEqual(view3['available'], 1)
        self.assertEqual(len(view3['issues']), 0)

if __name__ == '__main__':
    unittest.main()
