---
name: keep-waking-when-wound-down
description: "Under /loop, a wind-down pauses the sprint but the wakes go on (at most 50 minutes apart), so the prompt cache stays warm"
metadata:
  node_type: memory
  type: feedback
  originSessionId: b2f0d85b-eaa8-471c-b873-2399a5b0eb09
  modified: 2026-12-25T00:45:07.125Z
---

"Wind down" in a `/loop` sprint means: finish the issue in hand, checkpoint, start nothing new. It does not end the loop. Keep scheduling wakes of at most 3000 s (50 minutes; it was 3300 until claude-workflow 0.38.0), each one cheap (`sprint.mjs budget`, and the Inbox when it says so).

**Why:** the owner, 2026-12-24: "Make sure even when we're wound down, we're still looping and waking up to keep the cache warm." The prompt cache lasts an hour, and reading the conversation again without it costs far more.

**How to apply:** after a wind-down's checkpoint run `sprint.mjs wake <s>` and `ScheduleWakeup`, never `sprint.mjs end` or `stop: true`, unless the owner says to end the sprint or the loop. "Wind down and wait for the reset" also means: carry on with issues after the reset. The shared mmp-sprint skill says the same since 0.38.0.
