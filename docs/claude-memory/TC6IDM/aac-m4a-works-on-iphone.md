---
name: aac-m4a-works-on-iphone
description: "The owner's 2026-12-19 phone test proved AAC .m4a and ALAC work through CopyTrans → Apple Music (tags, cover, sort order)"
metadata:
  node_type: memory
  type: project
  originSessionId: b2f0d85b-eaa8-471c-b873-2399a5b0eb09
  modified: 2026-12-24T08:15:05.586Z
---

On 2026-12-19 the owner moved a test set through CopyTrans to Apple Music on their iPhone. It held AAC-LC 160 kb/s .m4a files with `©nam`, `sonm`, `©ART`, `©alb`, `aART`, `trkn` and `covr`, one MP3 control and one ALAC .m4a. Everything worked: the files played, titles were clean, covers showed, and the order followed the sort title (`sonm`).

**Why:** CLAUDE.md used to say only MP3 was proven. That doubt is settled; the owner wants .m4a to save space, and on 2026-12-19 said to make it the default once #218, #219 and #220 were built. They were built in the 2026-12-24 sprint (PR #270), which made it the default.

**How to apply:** Don't ask for another AAC phone test. Still to try once on the phone: the app's own files, one per provider, levelled (`src/aac.py` changes the audio's gain; spotdl's files are plain `isom` MP4s, not ffmpeg's `M4A `). Until that passes, don't call it proven. Copying the iPhone over USB fails if usbipd has the device "Shared (forced)" for WSL; see [[iphone-usbipd-conflict]].
