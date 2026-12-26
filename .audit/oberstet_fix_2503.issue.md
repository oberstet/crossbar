Issue:    crossbario/crossbar#2503
Title:    wamp.session.kill: cut off a session right away
URL:      https://github.com/crossbario/crossbar/issues/2503
State:    OPEN at freeze
Author:   @oberstet
Updated:  2026-12-26T12:47:35Z
Comments: 0
Frozen:   2026-12-26T14:28:34Z by `just new-branch`
SHA-256:  48c3dda8fc4fedbdecd5ab54f175c5942eaae3d8e3507689d0814e916837d9a9 (of everything below the line)

---

`wamp.session.kill`, `wamp.session.kill_by_authid` and `wamp.session.kill_by_authrole` send a `GOODBYE` and rely on the client to complete the closing handshake. A kill should take effect right away and not depend on the client:

- the session is removed from the router before the call returns, and its connection is dropped, as if the network connection was lost
- the client does not get a `GOODBYE`, and hence neither `reason` nor `message`
- the connection of a client behind a proxy worker is dropped as well
- the session of the caller is never killed, as in the WAMP specification

**This changes behaviour**, and differs from the specification, which describes a `GOODBYE` with `reason` and `message`. The specification needs a follow-up.

Checklist

- [ ] router and proxy worker
- [ ] docs
- [ ] tests
- [ ] changelog

_Note: This issue was drafted with AI assistance (Claude Code)._


---

## Comments at freeze (0)

