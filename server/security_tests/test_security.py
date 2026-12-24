"""Offline regressions: run from server with `python -m unittest discover -s security_tests`."""
import os
import sqlite3
import unittest
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from urllib.parse import parse_qs, urlparse

os.environ['JWT_SECRET_KEY'] = 'isolated-test-secret-with-at-least-32-bytes'

from fastapi import HTTPException
from jose import jwt
from pydantic import ValidationError

from src.api import auth
from src.api.schemas import SignupRequest
from src.api.security import SecurityMiddleware
from src.analytics import tracker
from src.memory import db


class SignupTests(unittest.TestCase):
    def test_password_and_email_limits(self):
        self.assertEqual(SignupRequest(email=' Alice@Example.com ', password='long-password').email,
                         'alice@example.com')
        for email, password in [('a@b', ''), ('a@b', 'short'), ('a@b', 'x' * 73),
                                ('a@b', '界' * 25), ('bad', 'long-password'),
                                ('a@@b', 'long-password'), ('a b@c', 'long-password')]:
            with self.subTest(email=email, length=len(password)), self.assertRaises(ValidationError):
                SignupRequest(email=email, password=password)

    def test_bcrypt_does_not_receive_truncated_passwords(self):
        with patch.object(auth, '_pwd_context') as context:
            self.assertFalse(auth.verify_password('a' * 73, 'stored'))
            self.assertFalse(auth.verify_password('界' * 25, 'stored'))
            context.verify.assert_not_called()
            with self.assertRaises(ValueError):
                auth.hash_password('short')
            context.hash.assert_not_called()


class AuthTests(unittest.IsolatedAsyncioTestCase):
    async def test_tokens_require_expiration_and_recheck_database_role(self):
        claims = {'sub': 'alice', 'email': 'alice@example.com', 'role': 'admin'}
        row = {**claims, 'id': 'alice', 'role': 'viewer'}
        with patch.object(auth, 'get_user_by_email', AsyncMock(return_value=row)) as lookup:
            for extra in [{}, {'exp': datetime.now(UTC) - timedelta(minutes=1)}]:
                token = jwt.encode({**claims, **extra}, auth.JWT_SECRET_KEY, algorithm='HS256')
                with self.assertRaises(HTTPException):
                    await auth.get_current_user_from_token(token)
            lookup.assert_not_called()
            valid = auth.create_access_token(claims)
            user = await auth.get_current_user_from_token(valid)
            self.assertEqual(user.role, 'viewer')
            lookup.return_value = None
            with self.assertRaises(HTTPException):
                await auth.get_current_user_from_token(valid)

    async def test_signup_returns_attribute_based_database_row(self):
        conn = AsyncMock()
        result = MagicMock()
        result.fetchone.return_value = SimpleNamespace(id='alice', email='alice@example.com', role='viewer')
        conn.execute.return_value = result
        engine = MagicMock()
        engine.begin.return_value.__aenter__.return_value = conn
        with patch.object(auth, '_get_engine', return_value=engine), \
             patch.object(auth, 'get_user_by_email', AsyncMock(return_value=None)), \
             patch.object(auth, 'run_in_threadpool', AsyncMock(return_value='hashed')):
            user = await auth.create_user('Alice@Example.com', 'long-password')
        self.assertEqual(user.workspace_id, 'alice')
        self.assertEqual(conn.execute.call_args.args[1]['email'], 'alice@example.com')

    async def test_seed_does_not_overwrite_existing_account(self):
        for seed in [auth.seed_admin, auth.seed_demo_user]:
            conn = AsyncMock()
            engine = MagicMock()
            engine.begin.return_value.__aenter__.return_value = conn
            with patch.multiple(auth, _ADMIN_EMAIL='admin@example.com', _ADMIN_PASSWORD='long-password',
                                _DEMO_EMAIL='demo@example.com', _DEMO_PASSWORD='long-password'), \
                 patch.object(auth, '_get_engine', return_value=engine), \
                 patch.object(auth, 'hash_password', return_value='hash'):
                await seed()
            self.assertIn('ON CONFLICT (email) DO NOTHING', str(conn.execute.call_args.args[0]))


class DatabaseConfigTests(unittest.TestCase):
    def test_tls_modes_are_passed_to_asyncpg(self):
        for mode in ['require', 'verify-ca', 'verify-full', 'disable']:
            with patch.dict(os.environ, DATABASE_URL=f'postgresql://u:p@db/app?sslmode={mode}'), \
                 patch.object(db, '_engine', None), patch.object(db, '_session_factory', None), \
                 patch.object(db, 'create_async_engine') as create, patch.object(db, 'async_sessionmaker'):
                db._get_engine()
                query = parse_qs(urlparse(create.call_args.args[0]).query)
                self.assertEqual(query, {'ssl': [mode]})

    def test_unsupported_security_options_fail_explicitly(self):
        for query in ['ssl=require&sslmode=disable', 'channel_binding=require']:
            with patch.dict(os.environ, DATABASE_URL=f'postgresql://u:p@db/app?{query}'), \
                 patch.object(db, '_engine', None), patch.object(db, 'create_async_engine') as create:
                with self.assertRaises(ValueError):
                    db._get_engine()
                create.assert_not_called()


class BodyLimitTests(unittest.IsolatedAsyncioTestCase):
    async def request(self, chunks, limit=8):
        sent = []
        received = []

        async def app(scope, receive, send):
            received.append((await receive())['body'])
            await send({'type': 'http.response.start', 'status': 200, 'headers': []})
            await send({'type': 'http.response.body', 'body': b'ok'})

        events = iter({'type': 'http.request', 'body': chunk, 'more_body': i < len(chunks) - 1}
                      for i, chunk in enumerate(chunks))

        async def receive():
            return next(events)

        async def send(message):
            sent.append(message)

        await SecurityMiddleware(app, limit)({'type': 'http'}, receive, send)
        return sent, received

    async def test_chunked_body_cannot_bypass_limit(self):
        sent, received = await self.request([b'12345', b'6789'])
        self.assertEqual(sent[0]['status'], 413)
        self.assertEqual(received, [])
        self.assertIn((b'cache-control', b'no-store'), sent[0]['headers'])

    async def test_exact_limit_is_replayed_intact(self):
        sent, received = await self.request([b'1234', b'5678'])
        self.assertEqual(sent[0]['status'], 200)
        self.assertEqual(received, [b'12345678'])
        self.assertIn((b'x-content-type-options', b'nosniff'), sent[0]['headers'])

    async def test_idle_body_times_out(self):
        async def receive():
            raise TimeoutError
        send = AsyncMock()
        app = AsyncMock()
        await SecurityMiddleware(app)({'type': 'http'}, receive, send)
        self.assertEqual(send.call_args_list[0].args[0]['status'], 408)
        app.assert_not_called()

    async def test_websocket_passes_through(self):
        app = AsyncMock()
        receive, send = AsyncMock(), AsyncMock()
        scope = {'type': 'websocket'}
        await SecurityMiddleware(app)(scope, receive, send)
        app.assert_awaited_once_with(scope, receive, send)


class SQLiteConnection:
    """Execute production analytics SQL with only PostgreSQL date syntax translated."""
    def __init__(self):
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        self.db.execute('''CREATE TABLE conversation_events (
            session_id TEXT, owner_id TEXT, workspace_id TEXT, turn_number INTEGER,
            objection_label TEXT, sentiment_label TEXT, persona_label TEXT, confidence REAL,
            did_convert BOOLEAN, variant TEXT, created_at TIMESTAMP)''')

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass

    async def execute(self, sql, params=None):
        sql = str(sql).replace("DATE(created_at AT TIME ZONE 'UTC')", 'DATE(created_at)')
        sql = sql.replace("now() - INTERVAL '30 days'", "datetime('now', '-30 days')")
        params = {key: value.isoformat() if isinstance(value, datetime) else value
                  for key, value in (params or {}).items()}
        rows = self.db.execute(sql, params).fetchall()
        return SimpleNamespace(scalar=lambda: rows[0][0] if rows else None,
                               fetchall=lambda: [SimpleNamespace(**dict(row)) for row in rows])


class AnalyticsTests(unittest.IsolatedAsyncioTestCase):
    async def test_all_dashboard_aggregates_exclude_other_owners_workspaces_and_legacy_rows(self):
        conn = SQLiteConnection()
        engine = SimpleNamespace(connect=lambda: conn, begin=lambda: conn)
        state = {'objection': {'label': 'price', 'confidence': 0.8},
                 'sentiment': {'label': 'positive'}, 'persona': {'label': 'CEO'}}
        with patch.object(tracker, '_get_engine', return_value=engine):
            await tracker.log_event('mine', state, True, owner_id='alice', workspace_id='one')
            other = {**state, 'objection': {'label': 'secret', 'confidence': 0.1}}
            await tracker.log_event('other', other, owner_id='bob', workspace_id='one')
            await tracker.log_event('workspace', other, owner_id='alice', workspace_id='two')
            conn.db.execute("INSERT INTO conversation_events(session_id, objection_label, confidence) VALUES ('legacy','legacy',0)")
            data = await tracker.get_dashboard_data('alice', 'one')
            self.assertEqual(data['total_sessions'], 1)
            self.assertEqual(data['conversion_rate'], 1)
            self.assertEqual(data['objection_distribution'], {'price': 1})
            self.assertEqual(data['persona_distribution'], {'CEO': 1})
            self.assertEqual(data['sentiment_trend'][0]['positive'], 1)
            self.assertEqual(data['avg_confidence'], 0.8)
            empty = await tracker.get_dashboard_data('nobody', 'one')
            self.assertEqual(empty['total_sessions'], 0)
            self.assertIsNone(empty['avg_confidence'])
            with self.assertRaises(ValueError):
                await tracker.get_dashboard_data('', '')
        conn.db.close()



class ApiBoundaryTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        from src.api.main import app
        from src.api.routes import chat
        cls.app, cls.chat = app, chat
        cls.user = auth.User(id='alice', email='alice@example.com', role='admin', workspace_id='one')

    async def asyncSetUp(self):
        import httpx
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url='http://test')

    async def asyncTearDown(self):
        await self.client.aclose()
        self.app.dependency_overrides.clear()
        self.chat._ws_rate_limits.clear()

    async def test_unqualified_index_stays_disabled(self):
        from src.rag.retriever import KnowledgeBaseUnavailableError, retrieve

        with self.assertRaises(KnowledgeBaseUnavailableError):
            retrieve("example")

    async def test_metrics_requires_authentication(self):
        self.assertEqual((await self.client.get('/metrics')).status_code, 401)

    async def test_validation_response_does_not_echo_password(self):
        response = await self.client.post('/auth/signup', json={'email': 'a@b', 'password': 'sensitive'})
        self.assertEqual(response.status_code, 422)
        self.assertNotIn('sensitive', response.text)
        self.assertEqual(response.headers['cache-control'], 'no-store')

    async def test_oversized_login_body_rejected_before_parsing(self):
        response = await self.client.post('/auth/token', content=b'x' * 65537)
        self.assertEqual(response.status_code, 413)

    async def websocket(self, origin='http://localhost:4000'):
        import json
        from starlette.websockets import WebSocket
        scope = {'type': 'websocket', 'headers': [(b'origin', origin.encode()),
                 (b'sec-websocket-protocol', b'auralis,bearer.test')]}
        receive = AsyncMock(side_effect=[{'type': 'websocket.connect'},
            {'type': 'websocket.receive', 'text': json.dumps({'session_id': 'mine', 'message': 'hello'})}])
        send = AsyncMock()
        await self.chat.chat_websocket(WebSocket(scope, receive, send))
        return [call.args[0] for call in send.call_args_list]

    async def test_expired_or_demoted_websocket_cannot_run_turn(self):
        for next_user, code in [(HTTPException(401), 4401),
                                (auth.User('alice', 'alice@example.com', 'viewer', 'one'), 4403)]:
            with patch.object(self.chat, 'get_current_user_from_token',
                              AsyncMock(side_effect=[self.user, next_user])), \
                 patch.object(self.chat, '_run_chat_turn', AsyncMock()) as turn:
                sent = await self.websocket()
                self.assertEqual(sent[-1]['code'], code)
                turn.assert_not_awaited()

    async def test_foreign_websocket_origin_rejected_before_auth(self):
        with patch.object(self.chat, 'get_current_user_from_token', AsyncMock()) as lookup:
            sent = await self.websocket('https://foreign.example')
            self.assertEqual(sent[-1]['code'], 4403)
            lookup.assert_not_awaited()

    async def test_failed_session_save_cannot_publish_events(self):
        async def current_user():
            return self.user
        self.app.dependency_overrides[auth.get_current_user] = current_user
        memory = MagicMock()
        memory.get_facts.return_value = {}
        memory._messages = []
        with patch.object(self.chat, '_run_chat_turn', AsyncMock(return_value=(MagicMock(), {}, memory))), \
             patch.object(self.chat, 'save_session', AsyncMock(side_effect=PermissionError('Denied'))), \
             patch.object(self.chat, '_record_chat_turn', AsyncMock()) as record:
            response = await self.client.post('/chat', json={'session_id': 'mine', 'message': 'hello'})
        self.assertEqual(response.status_code, 403)
        record.assert_not_awaited()


if __name__ == '__main__':
    unittest.main()
