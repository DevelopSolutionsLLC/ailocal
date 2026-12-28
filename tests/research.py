#!/usr/bin/env python3
"""Test the research MCP: network boundary, Brave budget, answers, registration.

Staged loopback backends; no paid queries; temp state only.
"""
import asyncio, contextlib, io, json, socket, subprocess, sys, tempfile, threading
from datetime import datetime, timedelta, timezone
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlsplit

REPO = Path(__file__).resolve().parent.parent
SRC = REPO / 'src/ailocal/resources/integrations/local-research'
sys.path[:0] = [str(SRC), str(REPO / 'src'), str(REPO / 'tests')]

import brave as B
import research as R
import server as RS
import transport as T
from ailocal import clients as C, mcp as launcher
from harness import unittest_main

# [REAL] shape of this account's Brave headers, 2026-10-19: no monthly cap.
HEADERS = {'x-ratelimit-limit': '50, 0', 'x-ratelimit-policy': '50;w=1, 0;w=2678400',
           'x-ratelimit-remaining': '49, 0', 'x-ratelimit-reset': '1, 1120380'}
WIKI = 'en.wikipedia.org'
DOCS = ['docs.example.org']
BRAVE_KEY = 'fixture-brave-key'


class Backend:
    """Serve SearXNG (/config, /search), Brave (/brave) and the model.

    Query markers: `many` returns six results, `loose` matches one term,
    as Bing did (#152), `refused`/`silent` fail Keenable, `engines-down` all;
    `void` empties every engine (#167); `dated` gives each engine a page
    published today, one 60 days ago and one undated, mwmbl undated only (#216).
    """
    ENGINES = ('keenable', 'mwmbl', 'github', 'stackoverflow', 'hackernews', 'meta.discourse',
               'openalex', 'arxiv')

    def __init__(self):
        self.brave, self.prompt, self.engines = [], None, self.ENGINES
        self.requests = []
        self.answer = 'Supported by the supplied evidence [S1].'

    async def handle(self, reader, writer):
        try:
            lines = (await reader.readuntil(b'\r\n\r\n')).decode().split('\r\n')
            path = lines[0].split()[1]
            headers = dict(line.split(': ', 1) for line in lines[1:] if ': ' in line)
            body = await reader.readexactly(int(headers.get('Content-Length', '0')))
            extra, args = b'', parse_qs(urlsplit(path).query)
            q = args.get('q', [''])[0]
            domain = q.split('site:')[-1] if 'site:' in q else 'docs.example.org'
            today = datetime.now(timezone.utc)
            new, old = today.isoformat(), (today - timedelta(days=60)).isoformat()
            if path != '/config':
                self.requests.append((urlsplit(path).path, {k: v[0] for k, v in args.items()}))
            if path == '/config':
                data = {'engines': [{'name': e, 'time_range_support': e in ('hackernews', 'meta.discourse')}
                                    for e in self.engines]}
            elif path.startswith('/brave?'):
                self.brave.append(headers)
                data = {'web': {'results': [{'url': f'https://{domain}/brave/page', 'title': 't',
                                             'description': q, 'data': {}}]}}
                if 'dated' in q:
                    # An undated copy of the page Keenable dates 60 days ago.
                    data['web']['results'][0]['page_age'] = new
                    data['web']['results'] += [
                        {'url': f'https://{domain}/brave/old', 'title': 't', 'description': q, 'page_age': old},
                        {'url': f'https://{domain}/keenable/page1', 'title': 't', 'description': q}]
                extra = ''.join(f'{k}: {v}\r\n' for k, v in HEADERS.items()).encode()
            elif path.startswith('/search?'):
                engine = args['engines'][0].split(',')[0]
                text = q.split()[0] if 'loose' in q else q
                data = {'results': [{'url': f'https://{domain}/{engine}/page{i}', 'title': 's', 'content': text,
                                     'engines': [engine]} for i in range(6 if 'many' in q else 1)]}
                if 'dated' in q:
                    data = {'results': [
                        {'url': f'https://{domain}/{e}/page{i}', 'title': 's', 'content': q, 'engines': [e],
                         **({'publishedDate': when} if when and e != 'mwmbl' else {})}
                        for e in args['engines'][0].split(',') for i, when in enumerate((new, old, None))]}
                if engine == 'keenable' and 'refused' in q:
                    data = {'results': [], 'unresponsive_engines': [['keenable', 'Suspended: access denied']]}
                elif engine == 'keenable' and 'silent' in q:
                    data = {'results': []}
                if 'void' in q:
                    data = {'results': []}
                if 'engines-down' in q:
                    data = {'results': [], 'unresponsive_engines': [[e, 'HTTP error'] for e in
                                                                    args['engines'][0].split(',')]}
            else:
                self.prompt = json.loads(body)
                data = {'choices': [{'message': {'content': self.answer}}], 'usage': {'prompt_tokens': 1, 'completion_tokens': 1}}
            wire = json.dumps(data).encode()
            writer.write(b'HTTP/1.1 200 X\r\n' + extra
                         + f'Content-Type: application/json\r\nContent-Length: {len(wire)}\r\n\r\n'.encode() + wire)
            await writer.drain()
        finally:
            writer.close()


def connection(raw, *addresses):
    """Fake pinned DNS answers and one canned response for transport.request."""
    class Writer:
        def write(self, data): pass
        async def drain(self): pass
        def close(self): pass
    reader = asyncio.StreamReader()
    reader.feed_data(raw)
    reader.feed_eof()
    return (AsyncMock(side_effect=[[(socket.AF_INET, socket.SOCK_STREAM, 6, '', (a, 443))] for a in addresses]),
            AsyncMock(return_value=(reader, Writer())))


class Search(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.backend = Backend()
        self.server = await asyncio.start_server(self.backend.handle, '127.0.0.1', 0)
        self.url = 'http://127.0.0.1:' + str(self.server.sockets[0].getsockname()[1])
        self.config = R.Config(self.url, self.url + '/v1', 'fixture-model', 'fixture-secret', Path(self.tmp), True,
                               brave_key=BRAVE_KEY, brave_url=self.url + '/brave')
        self.r = R.Research(self.config)

    async def asyncTearDown(self):
        self.r.cache.db and self.r.cache.db.close()
        self.server.close()
        await self.server.wait_closed()

    async def test_only_answer_needs_the_model_and_it_refuses_a_source_it_was_not_given(self):
        env = {'LOCAL_RESEARCH_SEARCH_URL': 'http://127.0.0.1:1', 'LOCAL_RESEARCH_MODEL_URL': 'http://127.0.0.1:2',
               'LOCAL_RESEARCH_MODEL': 'm', 'LOCAL_RESEARCH_STATE': '/nonexistent'}
        for answer, needed in (('0', ['search']), ('1', ['search', 'model'])):
            with patch.dict(RS.os.environ, env | {'LOCAL_RESEARCH_ENABLE_ANSWER': answer}), \
                    patch.object(RS, 'configure_logging'), patch.object(RS, 'build_mcp'), \
                    patch.object(RS, 'wait_for_backends') as wait:
                RS.main()
            self.assertEqual([name for name, _ in wait.call_args.args[0]], needed)
        page = AsyncMock(return_value={'text': 'Evidence. ' * 20, 'evidence': 'page_text', 'fetch_status': 'read'})
        with patch.object(self.r, 'page', page):
            self.assertIn('[S1]', (await self.r.answer('What is documented?', DOCS))['answer'])
            for i, invented in enumerate(('Invented support [S999].', 'See [S1] at https://invented.example.org/page.')):
                self.backend.answer = invented
                with self.assertRaisesRegex(T.ResearchError, 'INVALID_CITATIONS'):
                    await self.r.answer(f'q{i}', DOCS)

    async def test_a_search_keeps_its_scope_and_date_floor_and_a_failure_names_each_cause_never_the_key(self):
        # The wikipedia preset narrows the site engine to en.wikipedia (#163).
        wiki = await self.r.search('ownership types', preset='wikipedia', use_brave=False)
        self.assertEqual({urlsplit(s['url']).hostname for s in wiki['sources']}, {'en.wikipedia.org'})
        self.assertEqual([(a['engines'], a['site']) for a in wiki['attempts']], [(['keenable'], 'en.wikipedia.org')])
        result = await self.r.search('task groups', DOCS)
        self.assertEqual([h.get('X-Subscription-Token') for h in self.backend.brave], [BRAVE_KEY])
        self.assertNotIn(BRAVE_KEY, json.dumps(result))
        # #152: six results matching one query term are not coverage.
        enough = await self.r.search('many healthcheck retries interval')
        loose = await self.r.search('many loose healthcheck retries interval')
        self.assertEqual([(c['sources'], c['on_topic'], c['thin']) for c in (enough['coverage'], loose['coverage'])],
                         [(6, 6, False), (7, 1, True)])
        self.assertEqual(([s['engines'] for s in loose['sources'] if s['on_topic']], len(self.backend.brave),
                          loose['fallbacks'], 'brave' in json.dumps(enough['attempts'])),
                         ([['brave']], 2, [{'from': 'keyless', 'to': 'brave', 'reason': 'thin keyless coverage'}], False))
        self.assertEqual(loose['sources'][0]['engines'], ['brave'])   # on-topic first
        # A site-only preset keeps its scope whenever Brave runs.
        early = await self.r.search('ownership types', preset='wikipedia', use_brave=True)
        self.assertEqual([a['site'] for a in early['attempts'] if a['engines'] == ['brave']], [WIKI])
        # #167: a keyword retry never exceeds the SearXNG request cap.
        with patch.object(R, 'MAX_SEARX_REQUESTS', 1):
            capped = await self.r.search('void structured concurrency groups', preset='code', use_brave=True)
        self.assertEqual(sum(a['engines'] != ['brave'] for a in capped['attempts']), 1)
        wb = await self.r.search('engines-down ownership', preset='wikipedia')
        self.assertEqual(([(a['engines'], a['site']) for a in wb['attempts']],
                          {urlsplit(s['url']).hostname for s in wb['sources']}),
                         ([(['keenable'], WIKI), (['brave'], WIKI)], {WIKI}))
        # Measured 2026-12-02: a first-term page, and the page a host names.
        searxng = R.query_terms('searxng mojeek engine suspended access denied')
        self.assertEqual((R.query_terms('What are the asyncio tasks?'), R.query_terms('what is it'),
                          R.on_topic(searxng, 'SearXNG', 'a free internet metasearch engine'),
                          R.on_topic(['rust', 'ownership'], 'Rust - Explore, Build and Survive'),
                          R.on_topic(['rust', 'ownership'], 'Ownership', '', 'doc.rust-lang.org', '/book/ownership.html'),
                          R.on_topic(['kqueue'], 'kqueue(2) manual'), R.on_topic(searxng, 'Access Denied', 'test engineer')),
                         (['asyncio', 'task'], ['what', 'is', 'it'], False, False, True, True, False))
        # #178: no keyless engine stands in for a refused or silent site engine.
        for marker, code in (('refused', r'^ENGINES_FAILED: .*\(keenable: Suspended: access denied; brave: not requested\)'),
                             ('silent', '^NO_EVIDENCE')):
            with self.assertRaisesRegex(T.ResearchError, code):
                await self.r.search(f'{marker} task groups', DOCS, use_brave=False)
        keyed = Path(self.tmp) / 'keyed.sqlite3'
        with self.assertRaises(T.ResearchError) as error:   # nothing listens on port 9
            await B.Brave(BRAVE_KEY, B.Ledger(keyed, 1000), 'http://127.0.0.1:9').search('query')
        self.assertNotIn(BRAVE_KEY, str(error.exception))
        for ledger in (keyed, Path(self.tmp) / 'brave-ledger.sqlite3'):
            self.assertNotIn(BRAVE_KEY.encode(), ledger.read_bytes())
        # No provider answered: the error names each one, not the query.
        down = R.Research(R.Config(self.url, self.url + '/v1', 'fixture-model', 'fixture-secret', Path(self.tmp),
                                   True, brave_key=BRAVE_KEY, brave_url='http://127.0.0.1:9'))
        with self.assertRaisesRegex(T.ResearchError, r'^ENGINES_FAILED: .*keenable: HTTP error.*mwmbl: HTTP error.*brave: '):
            await down.search('engines-down outage')
        with self.assertRaises(T.ResearchError) as error:
            await down.search('engines-down outage', use_brave=False)
        self.assertNotIn(BRAVE_KEY, str(error.exception))
        self.assertIn('brave: not requested', str(error.exception))
        with self.assertRaisesRegex(T.ResearchError, r'ENGINES_FAILED: no search provider answered \(keenable: HTTP error; brave: not requested\)'):
            await down.search('engines-down outage', DOCS, use_brave=False)
        down.cache.db and down.cache.db.close()
        keyless = R.Research(R.Config(self.url, self.url + '/v1', 'fixture-model', 'fixture-secret', Path(self.tmp), True))
        with self.assertRaisesRegex(T.ResearchError, r'brave: BRAVE_NOT_CONFIGURED.*search\.brave\.com/register.*BRAVE_API'):
            await keyless.search('engines-down outage')
        # A thin keyless result carries the sign-up URL in the relayed summary.
        self.assertIn('/register', (await keyless.search('thin keyless result'))['brave']['summary'])
        # #167: without its site engine or a key, wikipedia never widens.
        self.backend.engines = tuple(e for e in Backend.ENGINES if e != R.SITE_ENGINE)
        with self.assertRaisesRegex(T.ResearchError, '^NO_ENGINES_AVAILABLE'):
            await keyless.search('ownership types', preset='wikipedia', use_brave=True)
        self.backend.engines = Backend.ENGINES
        keyless.cache.db and keyless.cache.db.close()
        # #216: since filters where an engine can and marks what it could not.
        self.backend.requests.clear()
        today = datetime.now(timezone.utc).date()
        since = (today - timedelta(days=3)).isoformat()
        for bad in ('2026-13-01', '12/08/2026', '2026-12-08T00:00', ' 2026-12-08', '', 20261208,
                    (today + timedelta(days=2)).isoformat()):
            with self.assertRaisesRegex(T.ResearchError, '^INVALID_SINCE'):
                await self.r.search('dated firmware reports', since=bad)
        self.assertEqual(self.backend.requests, [])
        self.assertEqual([R.time_range((today - timedelta(days=d)).isoformat(), today)
                          for d in (-1, 0, 1, 6, 7, 27, 28, 364, 365)],
                         ['day', 'day', 'week', 'week', 'month', 'month', 'year', 'year', None])
        self.assertEqual([R.published_date(v) for v in ('2026-12-10T08:00:00', '2026-12-10', '2026-13-40', 'today', None)],
                         ['2026-12-10', '2026-12-10', None, None, None])

        def sent(path, engines=None):
            return [a for p, a in self.backend.requests if p == path and (not engines or a['engines'] == engines)]
        # Without since nothing is filtered and no engine receives a date.
        plain = await self.r.search('dated firmware notes', use_brave=True)
        self.assertEqual((plain['since'], {s['date_filtered'] for s in plain['sources']},
                          [a for _, a in self.backend.requests if 'time_range' in a or 'freshness' in a],
                          sum(s['published'] is not None for s in plain['sources'])), (None, {False}, [], 4))
        self.backend.requests.clear()

        # web: neither keyless engine filters; Brave takes a freshness range.
        web = await self.r.search('dated firmware reports', use_brave=True, since=since)
        by_path = {urlsplit(s['url']).path: (s['published'], s['date_filtered']) for s in web['sources']}
        self.assertEqual(by_path, {
            '/keenable/page0': (today.isoformat(), True), '/keenable/page2': (None, False),
            '/mwmbl/page0': (None, False), '/mwmbl/page1': (None, False), '/mwmbl/page2': (None, False),
            '/brave/page': (today.isoformat(), True)})
        searx, brave = web['attempts']
        self.assertEqual((sent('/search'), sent('/brave')[0]['freshness'], brave['freshness']),
                         ([{'q': 'dated firmware reports', 'format': 'json', 'engines': 'keenable,mwmbl'}],
                          f'{since}to{today.isoformat()}', f'{since}to{today.isoformat()}'))
        self.assertEqual((searx['since'], brave['since'], web['since'], web['coverage']['date_filtered']),
                         ({'engines': {'keenable': 'post_filtered', 'mwmbl': 'unsupported'},
                           'dropped_older': 1, 'undated': 4},
                          {'engines': {'brave': 'native'}, 'dropped_older': 1, 'undated': 0},
                          {'date': since, 'native': ['brave'], 'post_filtered': ['keenable'],
                           'unsupported': ['mwmbl'], 'dropped_older': 2, 'unverified_sources': 4}, 2))
        self.assertIn(f'SINCE_NOT_APPLIED: 4 of 6 sources have date_filtered false (no engine date filter and no '
                      f'publication date) and may predate {since}; engines that applied no filter and returned no dates: mwmbl',
                      web['warnings'])
        self.backend.requests.clear()

        # forums: Hacker News takes SearXNG's time_range; site searches do not.
        forums = await self.r.search('dated firmware reports', preset='forums', use_brave=False, since=since)
        self.assertEqual(([a.get('time_range') for a in sent('/search', 'hackernews')],
                          [a.get('time_range') for a in sent('/search', 'keenable')], sent('/brave')),
                         (['week'], [None] * 4, []))
        hn = forums['attempts'][0]
        self.assertEqual((hn['time_range'], hn['since'], forums['since']['native'], forums['since']['post_filtered'],
                          {s['date_filtered'] for s in forums['sources'] if s['engines'] == ['hackernews']}),
                         ('week', {'engines': {'hackernews': 'native'}, 'dropped_older': 1, 'undated': 1},
                          ['hackernews'], ['keenable'], {True}))
        self.assertFalse(any(s['published'] and s['published'] < since for s in forums['sources']))
        # A date changes the search: it is not a repeat of the undated one.
        other = await self.r.search('dated firmware reports', preset='forums', use_brave=False,
                                    since=(today - timedelta(days=400)).isoformat())
        self.assertNotIn('time_range', other['attempts'][0])
        self.assertEqual(other['attempts'][0]['since']['engines'], {'hackernews': 'post_filtered'})
        self.assertFalse(any('REPEATED_CALL' in w for w in other['warnings']))

    async def test_transport_never_connects_to_a_private_address(self):
        self.assertFalse(any(map(T.public_address, ('127.0.0.1', '10.0.0.1', '169.254.169.254', '::1', '::ffff:127.0.0.1',
                                                    '224.0.0.1', '64:ff9b::7f00:1', '2002:7f00:1::'))))
        with self.assertRaisesRegex(T.ResearchError, 'PRIVATE_ADDRESS'):
            await T.request(self.url, public=True)
        loop = asyncio.get_running_loop()
        # DNS pinned once (no rebinding); TLS still names the host.
        resolve, connect = connection(b'HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok', '8.8.8.8', '127.0.0.1')
        with patch.object(loop, 'getaddrinfo', resolve), patch('transport.asyncio.open_connection', connect):
            await T.request('https://docs.example.org/page', public=True)
        self.assertEqual((resolve.await_count, connect.call_args.args[0], connect.call_args.kwargs['server_hostname']),
                         (1, '8.8.8.8', 'docs.example.org'))
        resolve, connect = connection(b'HTTP/1.1 302 Found\r\nLocation: http://127.0.0.1/p\r\nContent-Length: 0\r\n\r\n',
                                      '8.8.8.8', '127.0.0.1')
        with patch.object(loop, 'getaddrinfo', resolve), patch('transport.asyncio.open_connection', connect), \
                self.assertRaisesRegex(T.ResearchError, 'PRIVATE_ADDRESS'):
            await T.request('http://docs.example.org/page', public=True)
        self.assertEqual(connect.await_count, 1)   # the redirect is refused before a second connection


class BraveLedger(unittest.TestCase):
    def test_spend_never_exceeds_the_budget_and_a_search_waits_for_the_request_learning_the_period(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / 'ledger.sqlite3'
        first = B.Ledger(path, 1000).reserve(1000)
        B.Ledger(path, 1000).settle(first, 200, HEADERS, now=1000)
        lost = B.Ledger(path, 1000).reserve(1000)
        B.Ledger(path, 1000).settle(lost, None, now=1000)   # sent, response lost: may be billed
        grants, barrier = [], threading.Barrier(20)
        def reserve():
            barrier.wait()
            grants.append(B.Ledger(path, 6).reserve(1001))
        threads = [threading.Thread(target=reserve) for _ in range(20)]
        [t.start() for t in threads]; [t.join() for t in threads]
        self.assertEqual(sorted(str(g.refusal) for g in grants), ['BRAVE_BUDGET_EXHAUSTED'] * 16 + ['None'] * 4)
        # #150: a search racing the request that learns the period waits for it.
        racing, lost = path.with_name('racing.sqlite3'), path.with_name('lost.sqlite3')
        held = B.Ledger(racing, 1000).reserve()
        async def race():
            asyncio.get_running_loop().call_later(0.3, B.Ledger(racing, 1000).settle, held, 200, HEADERS)
            return await B.Brave(BRAVE_KEY, B.Ledger(racing, 1000)).search('query')
        page = json.dumps({'web': {'results': [{'url': 'https://docs.example.org/page'}]}}).encode()
        with patch.object(B, 'request', AsyncMock(return_value=(200, HEADERS, page))):
            self.assertEqual(len(asyncio.run(race())), 1)
            # A reservation that never settles still refuses, after the bound.
            B.Ledger(lost, 1000).reserve()
            with patch.object(B, 'ESTABLISHING_WAIT', 0.3), \
                    self.assertRaisesRegex(T.ResearchError, 'BRAVE_QUOTA_ESTABLISHING'):
                asyncio.run(B.Brave(BRAVE_KEY, B.Ledger(lost, 1000)).search('query'))
            # #177: AILOCAL_BRAVE_SESSION_CAP sets the per-session cap.
            for value in ('-1', 'many'):
                with patch.object(launcher.runtime, 'env_value', {'AILOCAL_BRAVE_SESSION_CAP': value}.get), \
                        self.assertRaisesRegex(RuntimeError, 'AILOCAL_BRAVE_SESSION_CAP must be'):
                    launcher.brave_allowance('AILOCAL_BRAVE_SESSION_CAP', 30)
            with patch.object(launcher.runtime, 'env_value', {'AILOCAL_BRAVE_SESSION_CAP': '1'}.get):
                cap = launcher.brave_allowance('AILOCAL_BRAVE_SESSION_CAP', 30)
            capped = R.Research(R.Config('', '', '', '', path.parent / 'capped', brave_key=BRAVE_KEY,
                                         brave_session_cap=cap))
            asyncio.run(capped.brave.search('query'))
            with self.assertRaisesRegex(T.ResearchError, 'BRAVE_SESSION_CAP'):
                asyncio.run(capped.brave.search('query'))
            capped.cache.db and capped.cache.db.close()


class Provisioning(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.enterContext(contextlib.redirect_stderr(io.StringIO()))

    def test_provisioning_survives_a_python_upgrade_and_never_displaces_a_foreign_server(self):
        # Built through ailocal's venv, the runtime linked Homebrew's Cellar
        # 3.15.2, which `brew upgrade` deleted: the MCP servers stopped.
        home = self.root / 'opt/python@3.15/bin'
        home.mkdir(parents=True)
        stable = home / f'python{sys.version_info[0]}.{sys.version_info[1]}'
        stable.write_text('')
        stable.chmod(0o755)
        (self.root / 'pyvenv.cfg').write_text(f'home = {home}\n')
        with patch.object(C.sys, 'prefix', str(self.root)), patch.object(C.sys, 'base_prefix', '/'):
            self.assertEqual(C._venv_base_python(), str(stable))

        (self.root / 'requirements.txt').write_text('mcp\n')
        venv = self.root / 'state/local-research/.venv'
        calls = []
        def sh(*args, **_):
            calls.append(args[:3])
            if args[1:3] == ('-m', 'venv'):
                (venv / 'bin').mkdir(parents=True, exist_ok=True)
                for stale in venv.iterdir():
                    if stale.is_file():
                        stale.unlink()   # --clear
                (venv / 'bin/python').unlink(missing_ok=True)
                (venv / 'bin/python').write_text('')
            return 0
        def provision():
            calls.clear()
            return C.provision_mcp_runtime(self.root, 'local-research')
        rebuild = [(str(stable), '-m', 'venv'), (str(venv / 'bin/python'), '-m', 'pip')]
        with patch.object(C.policy, 'state_root', return_value=self.root / 'state'), \
                patch.object(C, '_venv_base_python', return_value=str(stable)), \
                patch.object(C, '_sh', side_effect=sh):
            self.assertEqual(provision(), venv / 'bin/python')
            self.assertEqual(calls, rebuild)
            provision()
            self.assertEqual(calls, [], 'a converged runtime is left alone')
            (venv / '.base-python').unlink()   # built before this fix
            provision()
            self.assertEqual(calls, rebuild)
            (venv / 'bin/python').unlink()
            (venv / 'bin/python').symlink_to(self.root / 'Cellar/3.15.2/python3.15')
            provision()
            self.assertEqual(calls, rebuild, 'a dangling interpreter is rebuilt')

        cj = self.root / '.claude.json'
        def native(args, **kwargs):   # `claude mcp add-json`, which owns the write
            # Without CLAUDE_CONFIG_DIR the CLI writes the hosted home.
            self.assertEqual((args[:6], kwargs['env']['CLAUDE_CONFIG_DIR']),
                             (['claude', 'mcp', 'add-json', '--scope', 'user', 'research'], str(self.root)))
            data = json.loads(cj.read_text())
            data.setdefault('mcpServers', {})['research'] = json.loads(args[6])
            cj.write_text(json.dumps(data))
            return subprocess.CompletedProcess(args, 0)
        with patch.object(C, 'provision_mcp_runtime', return_value=self.root / 'python'), \
                patch.object(C.policy, 'data_root', return_value=SRC.parent.parent), \
                patch.object(C.subprocess, 'run', side_effect=native):
            cj.write_text('{}')
            self.assertTrue(C.provision_local_research(self.root))
            self.assertEqual(json.loads(cj.read_text())['mcpServers']['research'], launcher.registration())
            # Unparseable file or foreign `research` entry → refused untouched.
            for original in ('{broken', json.dumps({'mcpServers': {'research': {'command': 'foreign'}}})):
                cj.write_text(original)
                self.assertFalse(C.provision_local_research(self.root))
                self.assertEqual(cj.read_text(), original)

if __name__ == '__main__':
    unittest_main()
