"""Per-update crash guard: one failed update cycle must never end the program.

Background (2026-12-02): a Valorant patch (game version 13.11) stopped
sending the key "provisioningFlow" in the private presence, and the update
cycle in main.py crashed with KeyError about ten seconds after start. The
bare except at the bottom of main.py then showed a red fatal banner and the
session was over. CycleGuard is the safety net the update cycle now runs
behind: the caller wraps the cycle body in try/except Exception and calls
handle() from the except block, so a failed cycle is logged, reported once,
slowed down and then retried instead of ending the program. The caller also
calls begin_cycle() at the top of every loop pass: the failure count then
means "failed passes in a row", and a pass that does not fail clears it.

Terminology, defined once:
- "update cycle": one pass of the main loop that gathers presence data and
  redraws the scoreboard table.
- "private presence": the status blob the game publishes about our own
  account. The game changes its layout between patches.
- "signature": a short, stable identity of one error, built only from the
  exception type, its message and the innermost frame (file name and line
  number) of its traceback. The same error in the same place always gives
  the same signature.

This module is pure and testable: it imports nothing from the rest of the
program. Logging, console output, sleeping and the clock are injected by the
caller, which keeps unit tests deterministic.
"""

import sys
import time
import traceback


class CycleGuard:
    """Counts consecutive failed update cycles and keeps the program alive.

    The caller uses two entry points. handle() runs from the except block
    of a failed update cycle. begin_cycle() runs at the top of every loop
    pass: it keeps the count when the previous pass called handle() and
    clears it otherwise. Both never raise, even when the injected log,
    console_print or sleep helpers are broken, and even when there is no
    active exception at all.
    """

    def __init__(
        self,
        log,
        console_print=None,
        sleep=None,
        clock=None,
        log_interval_seconds=60,
        slow_after=3,
        slow_delay_seconds=30,
    ):
        self._log = log
        # Default to the built-in print so the guard works without any
        # console library.
        self._console_print = console_print if console_print is not None else print
        self._sleep = sleep if sleep is not None else time.sleep
        # Monotonic clock: immune to system time changes mid-session.
        self._clock = clock if clock is not None else time.monotonic
        self._log_interval_seconds = log_interval_seconds
        self._slow_after = slow_after
        self._slow_delay_seconds = slow_delay_seconds
        self._consecutive_failures = 0
        # Set by handle(), read and cleared by begin_cycle(): did the
        # previous loop pass fail? Decides keep versus clear of the count.
        self._previous_pass_failed = False
        # signature -> clock time of the last full traceback log entry
        self._last_full_log = {}

    def begin_cycle(self):
        """Call at the top of every loop pass, before the update body.

        Keeps the consecutive failure count when the previous pass called
        handle() (it failed), and clears the count otherwise. This makes
        the count "failed passes in a row": a pass that ends early through
        a normal skip (for example no agent select data yet) does not
        preserve the count, so failures separated by such skips no longer
        add up to a slowdown.
        """
        if not self._previous_pass_failed:
            self._consecutive_failures = 0
        self._previous_pass_failed = False

    def handle(self, exc_info=None):
        """Handle one failed update cycle. Never raises.

        exc_info: an optional (type, value, traceback) triple, as handed to
        an except block. When it is None, the currently handled exception
        (if any) is used.

        Returns a dict with the keys consecutive_failures, slowed_down and
        logged_full_traceback.
        """
        try:
            return self._handle(exc_info)
        except Exception:
            # The guard itself must never take the program down, no
            # matter how broken its helpers are.
            return {
                "consecutive_failures": self._consecutive_failures,
                "slowed_down": False,
                "logged_full_traceback": False,
            }

    def _handle(self, exc_info):
        # Step 1: build the traceback text and write it to the log. The
        # full traceback goes to the log at most once per
        # log_interval_seconds per distinct signature; in between, each
        # occurrence gets one short line.
        if exc_info is None:
            # No explicit exception: use the one being handled right now.
            # With no active exception this still works (format_exc gives
            # "NoneType: None"), handle() must survive that case.
            exc = sys.exc_info()[1]
            traceback_text = traceback.format_exc()
        else:
            exc = exc_info[1]
            traceback_text = "".join(traceback.format_exception(*exc_info))

        # Step 2: count consecutive failed cycles (used by the short log
        # line and by the slowdown decision below).
        self._consecutive_failures += 1
        self._previous_pass_failed = True

        type_name, message, filename, lineno = self._parts(exc)
        signature = "%s: %s (%s:%d)" % (type_name, message, filename, lineno)
        now = self._clock()
        last_full = self._last_full_log.get(signature)
        logged_full = last_full is None or (now - last_full) >= self._log_interval_seconds
        if logged_full:
            self._last_full_log[signature] = now
            self._call(self._log, traceback_text)
        else:
            self._call(
                self._log,
                "update failed again (%d in a row): %s"
                % (self._consecutive_failures, signature),
            )

        # Step 3: exactly one line for the user. main.py colors it yellow
        # through its console_print wrapper and escapes rich markup in the
        # text, so this stays plain text here.
        slowed_down = self._consecutive_failures >= self._slow_after
        line = "Last update failed (%s: %s); retrying" % (type_name, message)
        if slowed_down:
            line += "; retrying every %d seconds" % self._slow_delay_seconds
        self._call(self._console_print, line)

        # Step 4: once failures repeat, pause between retries so the game
        # is not hammered while it is in a bad state.
        if slowed_down:
            self._call(self._sleep, self._slow_delay_seconds)

        # Step 5: status for callers and tests.
        return {
            "consecutive_failures": self._consecutive_failures,
            "slowed_down": slowed_down,
            "logged_full_traceback": logged_full,
        }

    @staticmethod
    def _parts(exc):
        """Return (type name, message, innermost file, innermost line).

        Every step is guarded: an exception object with a broken __str__ or
        without a traceback must not break the guard.
        """
        type_name = "NoneType"
        message = "None"
        if exc is not None:
            type_name = type(exc).__name__
            try:
                message = str(exc)
            except Exception:
                message = "<unprintable message>"
        filename = "<unknown>"
        lineno = 0
        tb = getattr(exc, "__traceback__", None)
        while tb is not None:
            filename = tb.tb_frame.f_code.co_filename
            lineno = tb.tb_lineno
            tb = tb.tb_next
        return type_name, message, filename, lineno

    @staticmethod
    def _call(func, *args):
        """Call a helper (log, console_print, sleep) and swallow its errors."""
        if func is None:
            return
        try:
            func(*args)
        except Exception:
            pass
