---
name: keep-waking-when-wound-down
description: "Under /loop, a wind-down pauses the sprint but the wakes go on (at most 55 minutes apart), so the prompt cache stays warm"
metadata:
  node_type: memory
  type: feedback
  originSessionId: b2f0d85b-eaa8-471c-b873-2399a5b0eb09
  modified: 2026-12-24T16:45:38.968Z
---

"Wind down" in a `/loop` sprint means: finish the issue in hand, checkpoint, start nothing new. It does not end the loop. Keep scheduling wakes of at most 3300 s, each one cheap (`sprint.mjs budget`, and the Inbox when it says so).

**Why:** the owner, 2026-12-24: "Make sure even when we're wound down, we're still looping and waking up to keep the cache warm." The prompt cache lasts an hour, and reading the conversation again without it costs far more.

**How to apply:** after a wind-down's checkpoint run `sprint.mjs wake <s>` and `ScheduleWakeup`, never `sprint.mjs end` or `stop: true`, unless the owner says to end the sprint or the loop. "Wind down and wait for the reset" also means: carry on with issues after the reset. The shared mmp-sprint skill still said a wind-down ends a `/loop` sprint on 2026-12-24. The owner has another agent working in claude-workflow and said not to change it from this sprint.
