"""Is the customer's sound still reaching us?

On call 100 (2026-12-01) this PC's Wi-Fi failed in the middle of a call, and nothing came from the phone any more. To Heer
that looked like a customer who says nothing: she asked whether they could hear her, said goodbye into a dead line, and
the call was saved as "Customer hung up". Plivo's own record says that our audio stream had stopped (code 4010), and the
customer had been telling her that her voice wasn't clear.

Plivo sends the customer's side as a small packet about every 20 ms for the whole call, silence included (its
documentation: "sent continuously during the call"). So a quiet customer is a stream that goes on, and a stream that
stops is a dead line. Another provider may send nothing while nobody speaks, so every call has to show it first:
PROOF_SEC of quiet sound without a break. Until then, and on browser test calls, everything stays as it was.

No sound at all in the whole call is the connection too. Call 102, the same day: 25 s with every sample at zero, not even
a room, and the customer was scored cold. Of 76 recordings no other one is like that: each call of more than a second has
some sound, also those of 6 to 9 s (Plivo's noise cancellation leaves a quiet room at zero, but never a whole call).
"""
from __future__ import annotations

STEADY_GAP_SEC = 0.5  # packets this close together are one unbroken stream, whatever the network does to their timing
PROOF_SEC = 3.0       # this much quiet sound in one unbroken stream: this line sends silence too
BREAKING_SEC = 1.0    # then nothing for this long is odd: she waits
LOST_AFTER_SEC = 2.5  # and for this long: the line is down
GIVE_UP_SEC = 30.0    # still nothing: nobody waits longer than this on a dead line
NEVER_SEC = 10.0      # by now some sound has come on every working call
MAX_TICK_SEC = 0.5    # the most one look at the clock counts: after a stall of our own, packets are waiting to be read


class PhoneLine:
    """The customer's packets on one call: packet() for each one, tick() a few times a second."""

    def __init__(self) -> None:
        self.proven = False     # it sends quiet sound too, so a break in it means something
        self.down = False
        self.packets = 0        # how many came
        self.sound = False      # one of them was more than zeros
        self.drops = 0          # how often it went down
        self.longest_gap = 0.0  # the longest time without a packet (the call-review agent and the log get it)
        self._last = 0.0        # when the newest packet came
        self._quiet = 0.0       # quiet sound since the last break
        self._missing = 0.0     # time without packets while we were awake ourselves
        self._ticked = 0.0

    def silent_for(self, now: float) -> float:
        """How long nothing has come (0 before the first packet)."""
        return max(0.0, now - self._last) if self._last else 0.0

    def breaking(self, now: float) -> bool:
        """Nothing has come for a moment, so something may be wrong with our connection."""
        return self.proven and self.silent_for(now) >= BREAKING_SEC

    def stopped(self, now: float) -> bool:
        """Nothing has come for so long that the line is down, also when tick() hasn't seen it yet."""
        return self.down or (self.proven and self.silent_for(now) >= LOST_AFTER_SEC)

    def packet(self, now: float, quiet: bool, sound: bool = True) -> float:
        """A packet of theirs (quiet: nobody speaks in it; sound: it is more than zeros). How long the line had been down
        when this one brings it back, else 0. The proof counts real time: sound that was held up and comes all at once
        proves nothing."""
        self.packets += 1
        self.sound = self.sound or sound
        gap = self.silent_for(now)
        self.longest_gap = max(self.longest_gap, gap)
        if gap > STEADY_GAP_SEC:
            self._quiet = 0.0
        elif quiet:
            self._quiet += gap
            self.proven = self.proven or self._quiet >= PROOF_SEC
        self._last, self._missing = now, 0.0
        was_down, self.down = self.down, False
        return gap if was_down else 0.0

    def tick(self, now: float) -> bool:
        """True when the line has just gone down. Only time in which we were running counts (MAX_TICK_SEC): when this PC
        was busy or asleep, the packets are there and we haven't read them yet."""
        passed = now - self._ticked if self._ticked else 0.0
        self._ticked = now
        if not self.proven or self.down:
            return False
        self._missing += min(passed, MAX_TICK_SEC)
        if self._missing < LOST_AFTER_SEC:
            return False
        self.down = True
        self.drops += 1
        return True

    def close(self, now: float) -> None:
        """The call is over: the time since the last packet counts as a gap too."""
        self.longest_gap = max(self.longest_gap, self.silent_for(now))
