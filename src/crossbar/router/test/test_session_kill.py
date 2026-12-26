#####################################################################################
#
#  Copyright (c) typedef int GmbH
#  SPDX-License-Identifier: EUPL-1.2
#
#####################################################################################

from unittest import mock

from autobahn.wamp import message
from autobahn.wamp.role import RoleCalleeFeatures, RoleCallerFeatures, RolePublisherFeatures, RoleSubscriberFeatures
from autobahn.wamp.types import TransportDetails
from twisted.internet import reactor
from twisted.internet.task import Clock
from twisted.trial import unittest

from crossbar.router.protocol import WampRawSocketServerProtocol
from crossbar.router.role import RouterRoleStaticAuth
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
