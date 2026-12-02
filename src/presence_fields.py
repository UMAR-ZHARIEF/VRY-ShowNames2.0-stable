"""Crash-proof field readers for the Valorant presence blob.

A "presence" (status blob) is the decoded JSON dict the game publishes about
one account on /chat/v4/presences (inside the base64 "private" field). The
game has shipped two layouts and keeps changing it between patches:

- flat layout: every key sits at the top level of the dict;
- nested layout: the same keys are grouped under the sections
  partyPresenceData, matchPresenceData and playerPresenceData.

Before 2026-12-02 (game version 13.11 dropped the provisioningFlow key) the
program read these keys with direct dict lookups and deliberately raised on
unknown layouts, so one unexpected blob ended the whole session. Everything
in this module reads fields without ever raising: a missing key, a None
value or a layout nobody has seen before just yields the default.

Pure functions, standard library only, no imports from the rest of the
program.
"""

SECTIONS = ("partyPresenceData", "matchPresenceData", "playerPresenceData")

# Keys of the normalized view returned by presence_fields(), in order.
_FIELD_NAMES = (
    "isValid",
    "partyId",
    "partySize",
    "maxPartySize",
    "partyState",
    "partyAccessibility",
    "queueId",
    "provisioningFlow",
    "sessionLoopState",
    "matchMap",
    "accountLevel",
    "competitiveTier",
)

# Layouts (as describe_layout tuples) already reported to the log, so an
# unknown layout is reported once, not on every poll.
_NOTIFIED_LAYOUTS = set()


def as_dict(value):
    """Return value when it is a dict, else an empty dict."""
    return value if isinstance(value, dict) else {}


def get_field(payload, key, default=None):
    """Read one field from a decoded presence blob without ever raising.

    Looks at the top level first, then inside each section in SECTIONS.
    A key that is present but None counts as missing. Returns default
    when the key is not found anywhere.
    """
    data = as_dict(payload)
    for source in (data,) + tuple(as_dict(data.get(section)) for section in SECTIONS):
        value = source.get(key)
        if value is not None:
            return value
    return default


def presence_fields(payload):
    """Normalized view of a presence blob, valid for both known layouts.

    Always returns a dict with exactly the keys in _FIELD_NAMES (missing
    fields are None). provisioningFlow falls back to
    partyOwnerProvisioningFlow, which the game sends on party owners only.
    """
    fields = {name: get_field(payload, name) for name in _FIELD_NAMES}
    if fields["provisioningFlow"] is None:
        fields["provisioningFlow"] = get_field(payload, "partyOwnerProvisioningFlow")
    return fields


def describe_layout(payload):
    """Sorted tuple of the top-level key names of a presence blob (plus the
    known section names, which are themselves top-level keys). Names only,
    never values: safe to log.
    """
    data = as_dict(payload)
    names = set(data.keys())
    names.update(section for section in SECTIONS if section in data)
    return tuple(sorted(names))


def _log_layout_once(payload, log, message_builder):
    """Call log once per distinct layout (names only, never values)."""
    layout = describe_layout(payload)
    if layout in _NOTIFIED_LAYOUTS:
        return
    _NOTIFIED_LAYOUTS.add(layout)
    try:
        log(message_builder(", ".join(layout)))
    except Exception:
        pass


def resolve_game_mode(priv_presence, gamemodes, previous_mode=None, log=None):
    """Work out the game-mode text from a decoded presence blob, never raising.

    Order: "Custom Game" when provisioningFlow is "CustomGame" or partyState
    is "CUSTOM_GAME_SETUP"; else gamemodes.get(queueId) when queueId is not
    None; else previous_mode. On an unknown layout (neither queueId nor
    partyState found anywhere) the layout is logged once (key names only)
    and previous_mode is kept, so one bad blob can never end the session.
    """
    try:
        payload = as_dict(priv_presence)
        if get_field(payload, "provisioningFlow") == "CustomGame":
            return "Custom Game"
        party_state = get_field(payload, "partyState")
        if party_state == "CUSTOM_GAME_SETUP":
            return "Custom Game"
        queue_id = get_field(payload, "queueId")
        if queue_id is not None:
            return gamemodes.get(queue_id)
        if party_state is None and log is not None:
            _log_layout_once(
                payload, log,
                lambda names: "presence layout not recognised (keys: %s); "
                              "keeping the previous game mode" % names,
            )
        return previous_mode
    except Exception:
        return previous_mode
