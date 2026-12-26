Issue:    crossbario/crossbar#2504
Title:    Limit how many requests of a session wait for a dynamic authorizer
URL:      https://github.com/crossbario/crossbar/issues/2504
State:    OPEN at freeze
Author:   @oberstet
Updated:  2026-12-26T12:47:41Z
Comments: 0
Frozen:   2026-12-26T15:39:17Z by `just new-branch`
SHA-256:  452b38a7fa3ee4b4856c18cee51269e1fc468e27f07d7bee046b192708c15b4a (of everything below the line)

---

Requests of a session wait until the dynamic authorizer has answered, and there is no limit for how many.

- Add an attribute `max_pending_authorizations` for roles with an `authorizer`, with a default of 100 per session. More requests are rejected with `wamp.error.authorization_failed`.
- A request which still waits when the session ends should not have any effect any more.

**This changes behaviour:** a client which sends hundreds of requests at once, e.g. subscribes to many topics when it starts, may need a higher limit.

Checklist

- [ ] limit, with config check and docs
- [ ] tests
- [ ] changelog

_Note: This issue was drafted with AI assistance (Claude Code)._


---

## Comments at freeze (0)

