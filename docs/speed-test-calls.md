# Speed test calls: the same call every round

One round = **4 calls** with the lines below, said in the same order, by the same person, from the same phone, in a
quiet room. Four calls give about 40 answers, which is what the median and the P95 need. Only one thing may differ
between two rounds: the one switch that round is testing.

## Before the round

1. The round is written in `SUPER.md` under "Test rounds" (which switch is on, who calls, when).
2. Start Heer ("Start Heer" on the desktop). Open the dashboard and check that no campaign is running.
3. Call Heer's number (an inbound call), or use "Call now" on a test lead. Use the same way in every round.

## The lines

Wait for her greeting to finish, then say each line after she has answered the one before. Speak at your normal
speed. Do not help her: if she answers the wrong thing, just go on with the next line.

| # | Say this | How | What it measures |
|---|---|---|---|
| 1 | हाँ जी, बोलिए। | right after her greeting | a short reply to her greeting |
| 2 | मुझे नमकीन के लिए pouch बनवाने हैं। | normally | the plain wait |
| 3 | हमारी company का नाम … Test Namkeen Bhandar है। | stop for **one second** at the dots | she must not start during your pause |
| 4 | Quantity अभी … उम्म … पाँच हज़ार pieces चाहिए। | hesitate at the dots | a sentence that is not finished yet |
| 5 | Delivery कितने दिन में मिलेगी? | normally | a question she answers from her facts |
| 6 | अच्छा। | **while she is answering line 5**, once, softly | she must keep talking |
| 7 | आपकी company कहाँ है? | normally | a second question |
| 8 | एक minute, एक minute — minimum order कितना है? | **cut in while she is answering line 7** | she must stop at once, then answer this |
| 9 | हाँ। | to her next question, one word | a one-word answer |
| 10 | देखिए, अभी हम दूसरे supplier से ले रहे हैं, zipper वाला stand-up pouch, दो सौ ग्राम का, design ready है, और हमें अगले महीने तक चाहिए। | in one breath | a long message, understood whole |
| 11 | ठीक है, धन्यवाद। Bye. | normally | the ending |

If she asks something between two lines, answer in two or three words ("हाँ", "अभी नहीं", "बाद में बताता हूँ") and go
on with the next line.

## While you call, note by ear (one tick per call)

- She started speaking while I was still talking (not counting line 8): yes / no, and at which line.
- She stopped when I cut in at line 8: at once / late / not at all.
- She kept talking through my "अच्छा" at line 6: yes / no.
- Any answer that felt slow: which line.

## After the round

Tell the chat the calls are done. It runs, on a copy of the database (free, nothing is sent anywhere):

    python tools/speed_report.py --live "D:\GP3 Voice Agent\backend\data\voice_agent.db" --round baseline=113-116 --round end-of-turn=117-120

Each round is one column: the wait (median, P95, longest), every step of it, how often the AI's early start was
used, and beside them the interruptions. A switch stays on only if the wait got shorter **and** the interruptions did
not get worse.

## What a round costs

About Rs 6 a call (the voice about Rs 4, speech recognition about Rs 1.50, the AI under Rs 1), so about Rs 25 for a
round of four, plus the phone line (not measured). From calls 109-112: the AI cost US$0.004 a call, the voice read
about 1,300 characters and speech recognition ran 2.3 minutes per call; a script call is a little longer.
