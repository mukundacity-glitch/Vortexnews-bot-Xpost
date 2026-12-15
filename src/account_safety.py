"""Conservative, auditable limits for the one approved X account.

Not a claim about X's private anti-spam thresholds. Publishing volume is
a ceiling, not a target; no attempts to conceal automated activity.
"""
from datetime import datetime,timedelta,timezone
from collections import Counter
from difflib import SequenceMatcher
from email.utils import parsedate_to_datetime
from pathlib import Path
import json
import os
import re
import subprocess
import unicodedata

LEDGER=Path("data/x_account_safety.json")
GAP=timedelta(minutes=45)
DAILY=6
WEEKLY=35
STOPWORDS=set("a an the is are was were be been to of in on at for and or that this with from as it its".split())


def enabled():
    return os.getenv("X_ACCOUNT_POLICY_REQUIRED")=="true"


def clock():
    return datetime.now(timezone.utc)


def stamp(value):
    t=datetime.fromisoformat(value.replace("Z","+00:00"))
    if t.tzinfo is None:
        raise ValueError("Account receipt lacks timezone")
    return t


def load():
    if not LEDGER.exists():
        return {"schema":1,"attempts":[]}
    s=json.loads(LEDGER.read_text(encoding="utf-8"))
    if s.get("schema")!=1 or not isinstance(s.get("attempts"),list):
        raise ValueError("Invalid account safety ledger; publishing blocked")
    for row in s["attempts"]:
        stamp(row["at"])
        if row["status"] not in {"reserved","accepted","rejected","uncertain"} or not isinstance(row["caption"],str):
            raise ValueError("Malformed account attempt")
    if s.get("cooldown_until"):
        stamp(s["cooldown_until"])
    return s


def checkpoint(s):
    LEDGER.parent.mkdir(exist_ok=True)
    body=json.dumps(s,indent=2,ensure_ascii=False,sort_keys=True)+"\n"
    if LEDGER.exists() and LEDGER.read_text(encoding="utf-8")==body:
        return
    tmp=LEDGER.with_suffix(".tmp")
    tmp.write_text(body,encoding="utf-8")
    tmp.replace(LEDGER)
    subprocess.run(["git","add","--",str(LEDGER)],check=True,timeout=30)
    subprocess.run(["git","-c","user.name=FPL Vortex publishing policy","-c","user.email=bot@users.noreply.github.com","commit","-m","Persist X account safety state [skip ci]","--",str(LEDGER)],check=True,timeout=30)
    for _ in range(3):
        subprocess.run(["git","pull","--rebase","--autostash","origin","main"],check=True,timeout=60)
        if subprocess.run(["git","push","origin","HEAD:main"],timeout=60).returncode==0:
            return
    raise RuntimeError("Account policy checkpoint not confirmed; no external send")


def normalized(text):
    t=unicodedata.normalize("NFKC",text).casefold()
    # Hashtags and punctuation cannot turn old content into new content.
    t=re.sub(r"(?<!\w)#\w+","",t)
    return " ".join(re.findall(r"\d+(?:[.,]\d+)*%?|[^\W\d_]+",t))


def duplicate(text,state,now):
    current=normalized(text)
    if not current:
        return True
    words=current.split()
    content=Counter(w for w in words if w not in STOPWORDS)
    for row in reversed(state["attempts"]):
        if row["status"]=="rejected":
            continue  # explicit refusal is not a publication
        old=row["caption"]
        if current==old:
            return True
        # Block highly similar phrasing when the substantive words and numbers
        # have not changed. Never erase a genuinely changed player's name/value.
        if timedelta(0)<=now-stamp(row["at"])<=timedelta(days=7):
            other=Counter(w for w in old.split() if w not in STOPWORDS)
            if content==other and SequenceMatcher(None,current,old,autojunk=False).ratio()>=.85:
                return True
    return False


def times_for_budget(state,receipts):
    attempts=[stamp(r["at"]) for r in state["attempts"]]
    # All post-policy submissions pass this gate. Existing receipts before
    # activation count too. Separate confirmed-receipt count catches delayed
    # delivery without double-counting each attempted + confirmed post.
    before=[t for t in receipts if not attempts or t<min(attempts)]
    return attempts+before


def hold(now,receipts,state=None):
    from src.routine_policy import window,ET
    s=load() if state is None else state
    if s.get("manual_review"):
        return "account_manual_review"
    if s.get("cooldown_until") and now<stamp(s["cooldown_until"]):
        return "account_cooldown"
    if not window(now):
        return "outside_posting_window"
    times=times_for_budget(s,receipts)
    if any(t>now for t in times+list(receipts)):
        return "account_clock_mismatch"
    if any(now-t<GAP for t in times+list(receipts)):
        return "account_minimum_gap"
    def maximum(period):
        return max(sum(timedelta(0)<=now-t<period for t in times),
                   sum(timedelta(0)<=now-t<period for t in receipts))
    if maximum(timedelta(hours=24))>=DAILY:
        return "account_rolling_24h_cap"
    if max(sum(t.astimezone(ET).date()==now.astimezone(ET).date() for t in times),
           sum(t.astimezone(ET).date()==now.astimezone(ET).date() for t in receipts))>=DAILY:
        return "account_local_day_cap"
    if maximum(timedelta(days=7))>=WEEKLY:
        return "account_rolling_7d_cap"
    return None


class Deferred(RuntimeError):
    """Local policy stopped a request before any external mutation."""


def reserve(text,now=None,save=checkpoint):
    from src.routine_policy import account_receipts
    now=now or clock()
    s=load()
    _,receipts=account_receipts()
    reason=hold(now,receipts,s)
    if reason:
        raise Deferred(reason)
    if duplicate(text,s,now):
        raise Deferred("duplicate_or_substantially_similar_caption")
    if len(text)>280 or sum(2 if ord(c)>0xffff else 1 for c in text)>280:
        raise Deferred("standard_x_caption_limit")
    s["attempts"].append({"at":now.isoformat(),"caption":normalized(text),"status":"reserved"})
    save(s)
    return s


def retry_after(raw,now):
    try:
        seconds=int(raw)
        return now+timedelta(seconds=max(0,seconds))
    except (ValueError,TypeError,OverflowError):
        try:
            t=parsedate_to_datetime(raw)
            return t if t.tzinfo else now
        except (ValueError,TypeError,OverflowError):
            return now


def note_failure(status=None,header=None,*,now=None,save=checkpoint):
    now=now or clock()
    s=load()
    if status in {401,403}:
        s["manual_review"]="Provider authentication or account restriction; resolve and explicitly clear this flag."
    else:
        delay=timedelta(hours=6 if status==429 else 2)
        until=max(now+delay,retry_after(header,now))
        if s.get("cooldown_until"):
            until=max(until,stamp(s["cooldown_until"]))
        s["cooldown_until"]=until.isoformat()
    save(s)


def outcome(status,post=None,save=checkpoint):
    s=load()
    if not s["attempts"] or s["attempts"][-1]["status"]!="reserved":
        raise ValueError("Missing shared account reservation")
    row=s["attempts"][-1]
    row["status"]=status
    if post and post.get("id"):
        row["buffer_id"]=post["id"]
    save(s)
