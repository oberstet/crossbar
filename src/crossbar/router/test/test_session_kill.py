#####################################################################################
#
#  Copyright (c) typedef int GmbH
#  SPDX-License-Identifier: EUPL-1.2
#
#####################################################################################

from unittest import mock

from autobahn.wamp import message
from autobahn.wamp.exception import ApplicationError
from autobahn.wamp.role import RoleCalleeFeatures, RoleCallerFeatures, RolePublisherFeatures, RoleSubscriberFeatures
from autobahn.wamp.types import TransportDetails
from twisted.internet import reactor
from twisted.internet.defer import Deferred
from twisted.internet.task import Clock
from twisted.trial import unittest

from crossbar.common.checkconfig import InvalidConfigException, check_router_realm_role
from crossbar.router.protocol import WampRawSocketServerProtocol
from crossbar.router.role import RouterRoleDynamicAuth, RouterRoleStaticAuth
from crossbar.router.session import RouterSession
from crossbar.router.test.helpers import RouterRealmContainer, add_realm_to_router, make_router
from crossbar.worker.proxy import ProxyBackendSession

ROLES = {
    "caller": RoleCallerFeatures(),
    "callee": RoleCalleeFeatures(),
    "publisher": RolePublisherFeatures(),
    "subscriber": RoleSubscriberFeatures(),
}
ALLOW = {"uri": "", "match": "prefix", "allow": dict(call=True, register=True, publish=True, subscribe=True)}


class RemoteSessions(object):
    """
    Sessions of clients which are connected to the router, using a mocked connection.
    """

    def setUp(self):
        self.clock = Clock()
        self.patch(reactor, "callLater", self.clock.callLater)
        self.router_factory, _, self.session_factory = make_router()
        self.router_factory._worker = RouterRealmContainer(self.router_factory)
        self.router = add_realm_to_router(self.router_factory, self.session_factory, "realm1")
        self.router.add_role(RouterRoleStaticAuth(self.router, "user", default_permissions=ALLOW))
        self.service = self.router._realm.session

    def _join(self, role="user", authid="user1"):
        transport = mock.Mock(
            spec=WampRawSocketServerProtocol,
            _authid=authid,
            _authrole=role,
            _authmethod="ticket",
            _authprovider="cookie",
            _authrealm="realm1",
            _authextra={},
            _cbtid=None,
            transport_details=TransportDetails(),
            peer="",
        )
        transport._serializer = mock.Mock()
        transport._serializer.stats.side_effect = dict
        transport.factory = mock.Mock(_config={"auth": {"cookie": {}}}, _cookiestore=None)
        session = RouterSession(self.router_factory)
        session.onOpen(transport)
        session.onMessage(message.Hello("realm1", ROLES, ["cookie"]))
        self.assertIsInstance(self._sent(session)[-1], message.Welcome)
        session.test_transport = transport
        return session

    def _sent(self, session):
        transport = session._transport or session.test_transport
        return [call.args[0] for call in transport.send.call_args_list]


class TestKill(RemoteSessions, unittest.TestCase):
    """
    A killed session is cut off right now, and can not delay or prevent that.
    """

    def _call(self, session, procedure, *args, **kwargs):
        session.onMessage(message.Call(1000, procedure, args=list(args), kwargs=kwargs))
        self.clock.advance(0)
        reply = self._sent(session)[-1]
        return reply.error if isinstance(reply, message.Error) else reply.args[0] if reply.args else None

    def _assert_cut_off(self, session, sent):
        self.assertFalse(self.router.is_attached(session))
        self.assertEqual(len(self._sent(session)), sent)
        session.test_transport.transport.abortConnection.assert_called_once_with()
        session.test_transport.close.assert_not_called()

        # what is still received is ignored, and so is the end of the connection
        for msg in [
            message.Subscribe(1, "com.example.x"),
            message.Call(2, "com.example.y"),
            message.Publish(3, "com.example.x"),
            message.Goodbye(),
            message.Hello("realm1", ROLES, ["cookie"]),
        ]:
            session.onMessage(msg)
        session.onClose(False)
        self.assertEqual(len(self._sent(session)), sent)
        self.assertEqual(self.flushLoggedErrors(), [])

    def test_kill(self):
        admin, victim = self._join(authid="admin"), self._join()
        victim_id = victim._session_id
        victim.onMessage(message.Subscribe(1, "com.example.x"))
        admin.onMessage(message.Subscribe(1, "wamp.session.on_leave"))
        self.clock.advance(0)
        sent = len(self._sent(victim))

        self.assertIsNone(self._call(admin, "wamp.session.kill", victim_id, reason="com.example.banned"))
        left = [msg.args for msg in self._sent(admin) if isinstance(msg, message.Event)]
        self.assertEqual(left, [(victim_id,)])
        self.assertNotIn(victim_id, self._call(admin, "wamp.session.list"))
        self.assertEqual(self._call(admin, "wamp.session.kill", victim_id), "wamp.error.no_such_session")

        admin.onMessage(message.Publish(2, "com.example.x"))
        self._assert_cut_off(victim, sent)

    def test_kill_many(self):
        """
        All sessions but the one of the caller are killed.
        """
        for by, value in [("authid", "user1"), ("authrole", "user")]:
            sessions = [self._join() for _ in range(5)]
            ids, sent = [s._session_id for s in sessions], [len(self._sent(s)) for s in sessions]
            killed = self._call(sessions[0], "wamp.session.kill_by_" + by, value)
            self.assertEqual(sorted(killed), sorted(ids[1:]))
            for session, n in list(zip(sessions, sent))[1:]:
                self._assert_cut_off(session, n)
            self.assertTrue(self.router.is_attached(sessions[0]))
            self.assertEqual(self._call(sessions[0], "wamp.session.kill", ids[0]), "wamp.error.no_such_session")
            self.assertTrue(self.router.is_attached(sessions[0]))
            sessions[0].onClose(True)

    def test_testament(self):
        admin, victim = self._join(authid="admin"), self._join()
        admin.onMessage(message.Subscribe(1, "com.example.gone"))
        self._call(victim, "wamp.session.add_testament", "com.example.gone", ["bye"], {})
        self._call(admin, "wamp.session.kill", victim._session_id)
        events = [list(msg.args) for msg in self._sent(admin) if isinstance(msg, message.Event)]
        self.assertEqual(events, [["bye"]])

    def test_behind_proxy(self):
        """
        When the router cuts the backend session, a proxy worker cuts the connection of the client.
        """
        for left in [False, True]:
            backend, frontend = ProxyBackendSession(), mock.Mock()
            frontend._backend_session = None if left else backend
            backend.onOpen(mock.Mock(_proxy_other_side=frontend))
            backend.onJoin(mock.Mock(realm="realm1", authid="user1", authrole="user"))
            backend._session_id = 1
            backend.onClose(False)
            self.assertEqual(frontend.transport.transport.abortConnection.called, not left)
            frontend.transport.send.assert_not_called()
            frontend._abort_opening.assert_not_called()


class TestPendingAuthorizations(RemoteSessions, unittest.TestCase):
    """
    The number of requests of a session which wait for a dynamic authorizer is limited.
    """

    def setUp(self):
        RemoteSessions.setUp(self)
        self.calls = []

        def authorize(*args):
            self.calls.append(Deferred())
            return self.calls[-1]

        self.successResultOf(self.service.register(authorize, "com.example.authorize"))

    def _role(self, name, *args):
        self.router.add_role(RouterRoleDynamicAuth(self.router, name, "com.example.authorize", *args))
        return self._join(role=name)

    def _errors(self, session):
        return [(msg.request, msg.error) for msg in self._sent(session) if isinstance(msg, message.Error)]

    def test_limit(self):
        for session, limit in [(self._role("dyn1"), 100), (self._role("dyn2", 7), 7)]:
            self.calls.clear()
            for n in range(1, limit + 6):
                session.onMessage(message.Subscribe(n, "com.example.x{}".format(n)))
            self.assertEqual(len(self.calls), limit)
            rejected = [(n, "wamp.error.authorization_failed") for n in range(limit + 1, limit + 6)]
            self.assertEqual(self._errors(session), rejected)

            # other sessions have their own limit
            other = self._join(role=session._authrole)
            other.onMessage(message.Subscribe(1, "com.example.x"))
            self.assertEqual(len(self.calls), limit + 1)

            # there is room again, as soon as the authorizer has answered
            self.calls[0].callback(True)
            self.calls[1].errback(ApplicationError("com.example.error"))
            self.flushLoggedErrors()
            for n in range(1001, 1004):
                session.onMessage(message.Subscribe(n, "com.example.x"))
            self.assertEqual(len(self.calls), limit + 3)
            self.assertEqual(self._errors(session)[-1][0], 1003)
            for call in self.calls[2:]:
                call.callback(True)
            self.assertEqual(self.router._roles[session._authrole]._pending, {})

    def test_all_actions(self):
        session = self._role("dyn", 1)
        session.onMessage(message.Subscribe(1, "com.example.x"))
        session.onMessage(message.Subscribe(2, "com.example.x"))
        session.onMessage(message.Publish(3, "com.example.x", acknowledge=True))
        session.onMessage(message.Register(4, "com.example.y"))
        self.successResultOf(self.service.register(lambda: None, "com.example.z"))
        session.onMessage(message.Call(5, "com.example.z"))
        self.assertEqual([request for request, _ in self._errors(session)], [2, 3, 4, 5])
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.flushLoggedErrors(), [])

    def test_killed_while_waiting(self):
        """
        A request does not have any effect if the session is gone when the authorizer answers.
        """
        session = self._role("dyn")
        published, called = [], []
        self.successResultOf(self.service.subscribe(lambda: published.append(1), "com.example.x"))
        self.successResultOf(self.service.register(lambda: called.append(1), "com.example.z"))
        for msg in [
            message.Subscribe(1, "com.example.new"),
            message.Register(2, "com.example.new"),
            message.Publish(3, "com.example.x"),
            message.Call(4, "com.example.z"),
        ]:
            session.onMessage(msg)
        session.kill()
        for call in self.calls:
            call.callback(True)
        self.clock.advance(1)
        self.assertEqual((len(self.calls), published, called), (4, [], []))
        self.assertIsNone(self.router._broker._subscription_map.get_observation("com.example.new"))
        self.assertIsNone(self.router._dealer._registration_map.get_observation("com.example.new"))
        self.assertEqual(self.flushLoggedErrors(), [])

    def test_config(self):
        role = {"name": "user", "authorizer": "com.example.authorize"}
        check_router_realm_role(None, dict(role, max_pending_authorizations=1))
        for value in [0, -1, "100", True]:
            self.assertRaises(
                InvalidConfigException, check_router_realm_role, None, dict(role, max_pending_authorizations=value)
            )
        self.assertRaises(
            InvalidConfigException, check_router_realm_role, None, {"name": "user", "max_pending_authorizations": 1}
        )
