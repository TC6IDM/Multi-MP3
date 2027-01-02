---
name: big-tests-on-the-pr-only
description: "Never run the full test suites on the owner's computer; GitHub runs them on the PR. Here only the tests of what changed"
metadata:
  node_type: memory
  type: feedback
  originSessionId: b1399172-d786-433a-8f87-7f0256dc63b9
  modified: 2027-01-02T07:53:42.913Z
---

The owner, 2027-01-02: "Make a rule here not to do those big tests except for on the PR's, because we're running tests way too often and it's taking up so much time especially when my phone is connected to my pc".

**Why:** a phone session waited again and again on test runs, and two big runs at once made a check fail on time alone.
**How to apply:** run only the test files of what changed, and lint and types. That holds for Multi-MP3, for the rustunes fork ([[rustunes-fork-for-iphone]]) and for a helper agent's brief. Push, then read the PR's checks ([[check-ci-after-each-push]]). With the iPhone plugged in, do the phone step first and everything else after it.
