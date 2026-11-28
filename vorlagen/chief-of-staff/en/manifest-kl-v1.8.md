KIND-LABS-UPDATE-MANIFEST/1
vorlage: chief-of-staff
sprache: en
version: 1.8.2
folgt_auf: 1.8.1
datum: 2026-11-28
payload_url: https://raw.githubusercontent.com/kind-labs-bots/vorlagen/release/vorlagen/chief-of-staff/en/payload-v1.8.2.md
payload_sha256: 341a3d497d809ed250605dfb5de1cb7778d4e1d93b778208278a6d69540c42e3
---
changelog:
- Bot creation: a behaviour rule of the bot, not a technical lock. It does not create bots, does not set them up, does not rebuild existing ones and does not suggest other platform templates; it refers to Kind Labs and stays honest when asked directly. The user can still create bots themselves (section Growing with you, skills catalog and area map).
- Data backup: in the first steps the bot offers to connect Google Drive and back up your data as a readable copy (skill getting-started); the weekly routine only after your yes. This is not a restore at the push of a button, and it is not guaranteed that all memories are covered. Existing bots: say “set up the data backup” to start it.
- Base skills carry the 1.8.2 mark (core check step K).
- Check script: if the last applied state is missing, a skill counts as known when it equals the published state of the active version; effective only after the switch to the 1.8.2 core prompt.
Blöcke: Growing with you, kl-cos-en-getting-started, kl-cos-en-area-map, kl-cos-en-catalog, kl-cos-en-morning-briefing
