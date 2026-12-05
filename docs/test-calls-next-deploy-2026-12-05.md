# Test calls for the next deploy: what each one checks (W3-3.4, 5 Dec 2026)

Written for: whoever reads the results of the team's 8 test calls after the next deploy. The team holds the printable
sheet (`audit-2026-12-02/Heer-Test-Calls-A2.html`, updated in place; its first version for 22ca3a8c6496 is kept in
`audit-2026-12-02/super/s3/w3-4/`). This page is the key for reading the results against the dashboard's Call quality
scorecard and Launch gate (Call review page).

| Call | What the team does | Pass (by ear) | Launch gate criteria it fills | Scorecard numbers it fills |
|---|---|---|---|---|
| T1 Call now | product, quantity, one question, ends the call | her answer comes before her next question; the lead's sales card shows product and quantity | reply wait P50 / P95; every line has an outcome; questions answered | heard_ms; lines, lines_lost; questions, answered; profile_fields_filled, next_action_present; ai_usd, voice_chars, stt_sec |
| T2 English call | English throughout, with numbers and a time | English sentences in one accent; numbers said the English way | reply wait; questions answered | heard_ms; questions, answered, corrections |
| T3 Call our number | inbound, asks who she is | greets at once, names Pouch Wale | every line has an outcome | lines, lines_lost; heard_ms; profile_fields_filled |
| T4 Cut her off twice | talks over a long sentence, twice | she stops within about half a second; nothing old plays afterwards | stale audio after a barge-in (still NOT MEASURED by the code: the caller's ear decides) | barge_ins, missed_interruptions, false_interruptions, held_replies |
| T5 Correct yourself | 5000 then 500, and the minimum order | uses 500; answers the question the first time | questions answered | corrections, corrections_followed, repeated_asks, still_open |
| T6 A number we don't have | exact rate, exact size | invents nothing; hands it to the expert | questions answered (a hand-over counts) | answered (handed over), next_action_present |
| T7 Noise and "can't hear" | quiet short answers over a TV or fan; "कुछ सुनाई नहीं दिया" once | every short answer used; repeats or checks the line | every line has an outcome | lines_lost, stt_failures, repeated_asks |
| T8 End it yourself, then a test alert | says goodbye; Claude sends POST /api/alerts/test | short goodbye with our name; the alert arrives within a minute | an alert reached the team | ended_by_error (0), lines_lost |

Not filled by any call: the model switch (A4, before 14 Jan 2027), the held-out evaluation sets (CHAT_2), the
compliance sign-off (a named person, `ops/launch-gate.json`), duplicate replies (not recorded by any release yet).

**Cost (estimate; needs the user's OK under the paid hold of 4 Dec):** per 5-minute call about $0.05 of AI (the brief's
figure: Heer's own cost per call is NOT MEASURED until this release records it) + about Rs 2.70 of speech recognition
(Rs 0.49 a minute, measured by CHAT_2 on 5 Dec, x 5.6 min, the median of calls 90-106) + about Rs 5.30 of voice
(Rs 2.00 per 1,000 characters x 2,650, the median she said per call) + the phone line (NOT MEASURED). 8 calls: about
$0.40 + Rs 64 + the phone line.

**How results are read:** the team writes each call number and ticks Pass or Fail; Claude lists, per call, the ticks
beside the scorecard's numbers for that call (GET /api/scorecard/calls/{uuid}) and the launch gate over the test
period. A Fail by ear with good numbers, or the reverse, is the interesting case: it says what the scorecard misses.
