"""Evidence-led FPL copy. No invented ownership, prices, minutes or certainty."""
import re
from datetime import datetime, timezone


def weight(text):
    return sum(2 if ord(c)>0xffff else 1 for c in text)


def compose(fact, advice, tags, optional=()):
    fact=" ".join(fact.split())
    suffix="\n\n"+" ".join(tags)
    for extra in optional:
        candidate=f"{fact} {extra} {advice}"+suffix
        if weight(candidate)<=280:
            return candidate
    for takeaway in (advice,""):
        body=" ".join(x for x in (fact,takeaway) if x)+suffix
        if weight(body)<=280:
            return body
    raise ValueError("Verified core fact does not fit the X caption")


def availability(facts,event):
    player=str(facts["subject_name"]); club=str(facts["club_name"])
    state=facts["fpl_status"]; chance=facts.get("chance_of_playing")
    label={"a":"available again","d":"doubtful","i":"injured","u":"unavailable","n":"unavailable","s":"suspended"}[state]
    verb=f"FPL lists {player} ({club}) as {label}."
    if state!="a" and type(chance) is int:
        verb+=f" Chance of playing this round: {chance}%."
    advice={
        "a":"Check likely minutes before buying back; a cleared flag isn't a guaranteed start.",
        "d":"Own him? Wait for the next update if you can; keep bench cover.",
        "i":"Own him? Compare bench cover with the cost of a replacement before taking a hit.",
        "u":"If you own him, check bench cover before spending a transfer.",
        "n":"If you own him, check bench cover and the next squad update.",
        "s":"If you own him, bench with cover or compare replacements; don't take a hit automatically."
    }[state]
    note=" ".join(str(facts.get("injury_status" if event=="INJURY" else "suspension_status") or "").split())
    # Never truncate a source note into a different meaning. Graphics carry full verified facts.
    extras=[f"FPL note: {note.rstrip('.')}."] if note and state!="a" and not re.search(r"https?://|[#@]",note) else []
    # Actual source timestamp makes distinct real transitions clear; timestamp-only
    # polling changes are already blocked by the upstream semantic event key.
    observed=datetime.fromisoformat(facts["fpl_source_at"].replace("Z","+00:00")).astimezone(timezone.utc)
    verb+=f" ({observed:%d %b %H:%M} UTC)"
    return compose(verb,advice,["#FPL","#FPLTeamNews","#PremierLeague"],extras)


REPORT_ADVICE={
    "TEAM_STATS":("Shortlist assets from productive teams, then compare price and secure minutes.","Compare price and minutes."),
    "xG":("Use this to shortlist attackers; check minutes and fixtures before buying.","Check minutes and fixtures before buying."),
    "DEFCON":("For a defender, compare repeatable threshold hits with price and clean-sheet chances.","Compare DEFCON, price and minutes."),
    "GAME_STATE":("Look for role and minutes across game states rather than chasing the last score.","Check role and minutes."),
    "OPPONENT_EXPLOIT":("Target the favourable positions, then check likely starters before transferring.","Check likely starters before buying."),
    "OWNERSHIP":("Ownership shows rank exposure, not who you must buy. Compare projected points first.","Compare upside, not popularity."),
    "NEXT6_XPTS":("Compare the six-GW upside against your current player before spending a transfer.","Compare the gain before transferring."),
    "CHIP_STRATEGY":("Use your own squad and chip eligibility before locking the plan.","Check your squad and chip eligibility.")
}
BOILERPLATE={
    "TEAM_STATS":"Goals, xG, clean sheets, DEFCON hits and next fixtures.",
    "GAME_STATE":"Context matters when picking FPL players.",
    "OPPONENT_EXPLOIT":"The matrix shows which defences allow chances to each position, split by venue.",
    "OWNERSHIP":"Current FPL transfer market: price, ownership, transfers in and net moves."
}


def report_caption(report,original):
    tags=re.findall(r"(?<!\w)#\w+",original)
    if len(tags)!=3 or len(set(tags))!=3:
        raise ValueError("Invalid verified source caption tags")
    fact=" ".join(re.sub(r"(?<!\w)#\w+","",original).split())
    if report in BOILERPLATE:
        fact=fact.replace(BOILERPLATE[report],"").strip()
    # Retain source's provisional notices and every numerical claim.
    if report=="CHIP_STRATEGY":
        fact=fact.replace("Reference-squad estimates; check your eligibility.","Reference-squad estimates.")
    if "no eligible players" in fact.casefold():
        return compose(fact,"No transfer recommendation from this sample.",tags)
    for action in REPORT_ADVICE[report]:
        result=f"{fact} {action}\n\n"+" ".join(tags)
        if weight(result)<=280:
            return result
    # Long factual captions are preferable to deleting a number or qualifier
    # for the sake of adding a generic line.
    return compose(fact,"",tags)


def match_takeaway(meta,lines):
    if meta["kind"]=="summary":
        leaders=meta.get("top_points") or []
        if leaders:
            who,pts=leaders[0]
            label="provisional " if not meta.get("points_checked") else ""
            return f"{who} leads the {label}FPL points board on {pts}. Review the fixture run before chasing this week's returns."
        return "Review your minutes and bench cover before using a transfer."
    if any("correction" in s.casefold() or "restored" in s.casefold() for s in lines):
        return "Recheck the official points before judging rank impact."
    if any("FPL ASSIST" in s or "GOAL" in s for s in lines):
        return "Owners and captainers: check the official points; one return isn't a reason to rush a transfer."
    stats=meta.get("stats",{})
    if meta.get("final") and 0 in meta.get("score",[]):
        return "Defender owners: check minutes and official points before changing your back line."
    if "Saves" in stats and max(stats["Saves"])>0:
        return "For keeper picks, compare saves with price and future fixtures."
    return "Use the match evidence to reassess roles and minutes before the deadline."
