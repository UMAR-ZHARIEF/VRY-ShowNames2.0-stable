from src.presence_fields import describe_layout, presence_fields

# Layouts (describe_layout tuples) already reported, so an unrecognized
# presence layout is logged once, not on every poll. Key names only.
_REPORTED_LAYOUTS = set()


def _warn_unknown_layout(log, site, decodedPresence):
    """Log one unrecognized presence layout once, using key names only
    (never values), so a new game layout cannot spam the log or crash."""
    layout = describe_layout(decodedPresence)
    if layout in _REPORTED_LAYOUTS:
        return
    _REPORTED_LAYOUTS.add(layout)
    try:
        log("presence layout not recognised in '%s' (keys: %s); missing fields use defaults"
            % (site, ", ".join(layout)))
    except Exception:
        pass


class Menu:
    def __init__(self, Requests, log, presences):
        self.Requests = Requests
        self.log = log
        self.presences = presences

    def get_party_json(self, GamePlayersPuuid, presencesDICT):
        party_json = {}
        # The status request can fail and return None (or anything that is
        # not a list): return quietly instead of crashing on the loop.
        if not isinstance(presencesDICT, list):
            return party_json
        for presence in presencesDICT:
            # Entries can be malformed after a patch (not a dict, or no
            # "puuid"); skip them instead of raising.
            puuid = presence.get("puuid") if isinstance(presence, dict) else None
            if puuid is None:
                continue # Skip entries without a puuid (non-dict entries)
            if puuid in GamePlayersPuuid:
                decodedPresence = self.presences.decode_presence(presence.get("private"))
                if decodedPresence["isValid"]:
                    
                    # Riot swaps between nested and flat presence layouts
                    # (and has shipped unknown ones): presence_fields()
                    # reads both and never raises.
                    fields = presence_fields(decodedPresence)
                    party_size = fields["partySize"]
                    party_id = fields["partyId"]
                    if party_size is None or party_id is None:
                        _warn_unknown_layout(self.log, "get_party_json", decodedPresence)
                    party_size = 0 if party_size is None else party_size
                    party_id = "" if party_id is None else party_id

                    if party_size > 1:
                        try:
                            party_json[party_id].append(puuid)
                        except KeyError:
                            party_json.update({party_id: [puuid]})

        #remove non-in-game parties from with one player in game
        parties_to_delete = []
        for party in party_json:
            if len(party_json[party]) == 1:
                parties_to_delete.append(party)
        for party in parties_to_delete:
            del party_json[party]

        self.log(f"retrieved party json: {party_json}")
        return party_json

    def get_party_members(self, self_puuid, presencesDICT):
        res = []
        party_id = ""
        seen_puuids = set()

        # The status request can fail and return None (or anything that is
        # not a list): return quietly instead of crashing on the loop.
        if not isinstance(presencesDICT, list):
            return res
        for presence in presencesDICT:
            # Entries can be malformed after a patch (not a dict, or no
            # "puuid"); skip them instead of raising.
            puuid = presence.get("puuid") if isinstance(presence, dict) else None
            if puuid == self_puuid:
                # If multiple XMPP resources are online for the same
                # account (e.g. official Riot Client + V3 probe session),
                # the presence dict contains one entry per resource.
                # De-dup so the user appears only once.
                if self_puuid in seen_puuids:
                    continue
                seen_puuids.add(self_puuid)
                decodedPresence = self.presences.decode_presence(presence.get("private"))
                if decodedPresence["isValid"]:
                    
                    # Riot swaps between nested and flat presence layouts
                    # (and has shipped unknown ones): presence_fields()
                    # reads both and never raises.
                    fields = presence_fields(decodedPresence)
                    party_id = fields["partyId"]
                    account_level = fields["accountLevel"]
                    if party_id is None or account_level is None:
                        _warn_unknown_layout(self.log, "get_party_members (self)", decodedPresence)
                    party_id = "" if party_id is None else party_id
                    account_level = 0 if account_level is None else account_level
                    res.append({"Subject": puuid, "PlayerIdentity": {"AccountLevel": account_level}})
        
        # Find other party members
        for presence in presencesDICT:
            # Entries can be malformed after a patch (not a dict, or no
            # "puuid"); skip them instead of raising. Self is already added.
            puuid = presence.get("puuid") if isinstance(presence, dict) else None
            if puuid is None or puuid == self_puuid:
                continue # Skip self, and skip entries without a puuid
            if puuid in seen_puuids:
                continue
            seen_puuids.add(puuid)

            decodedPresence = self.presences.decode_presence(presence.get("private"))
            if decodedPresence["isValid"]:
                
                # Riot swaps between nested and flat presence layouts
                # (and has shipped unknown ones): presence_fields()
                # reads both and never raises.
                fields = presence_fields(decodedPresence)
                current_party_id = fields["partyId"]
                account_level = fields["accountLevel"]
                if current_party_id is None or account_level is None:
                    _warn_unknown_layout(self.log, "get_party_members (other)", decodedPresence)
                current_party_id = "" if current_party_id is None else current_party_id
                account_level = 0 if account_level is None else account_level

                if current_party_id == party_id:
                    res.append({"Subject": puuid, "PlayerIdentity": {"AccountLevel": account_level}})
                    
        self.log(f"retrieved party members: {res}")
        return res