"""Official FPL fixture facts, optional documented PitchAPI live enrichment."""
from datetime import datetime, timedelta, timezone
import os
import re
import unicodedata
import requests
from src.routine_policy import stamp

FPL="https://fantasy.premierleague.com/api/"
PITCH="https://api.pitchapi.dev/v1/"
AGE=timedelta(hours=24)
METRICS=("Possession","Shots","Shots on target","Corners","Fouls","Yellow cards","Passes","Saves")
STAT_LABELS={"ballpossession":"Possession","possession":"Possession",
             "totalshots":"Shots","shots":"Shots","shotsontarget":"Shots on target",
             "cornerkicks":"Corners","corners":"Corners","fouls":"Fouls",
             "foulscommitted":"Fouls","yellowcards":"Yellow cards","totalpasses":"Passes",
             "passes":"Passes","goalkeepersaves":"Saves","saves":"Saves"}


def norm(s):
    return "".join(c for c in unicodedata.normalize("NFKD",str(s or "").casefold()) if c.isalnum() and not unicodedata.combining(c))


def get(path, key=None, **params):
    base=PITCH if key else FPL
    headers={"Accept":"application/json","User-Agent":"FPLVortexBot/2.0"}
    if key:
        headers["X-API-KEY"]=key
    response=requests.get(base+path,headers=headers,params=params,timeout=(5,15),allow_redirects=False)
    response.raise_for_status()
    if response.status_code!=200:
        raise ValueError("Unexpected provider response")
    data=response.json()
    return data["data"] if key else data


def official():
    boot, fixtures=get("bootstrap-static/"),get("fixtures/")
    teams=boot["teams"]; players=boot["elements"]; events=boot["events"]
    if len(teams)!=20 or len({t["id"] for t in teams})!=20 or len(players)<100 or len({p["id"] for p in players})!=len(players):
        raise ValueError("Incomplete official player or team registry")
    if not events or len(fixtures)<100 or len({f["id"] for f in fixtures})!=len(fixtures):
        raise ValueError("Incomplete official fixture schedule")
    return boot,fixtures


def score(f):
    a,b=f.get("team_h_score"),f.get("team_a_score")
    return [a,b] if type(a) is int and type(b) is int and min(a,b)>=0 else None


def final(f):
    return f.get("finished") is True or f.get("finished_provisional") is True


def recent(f,now):
    try:
        return type(f.get("event")) is int and f.get("started") is True and timedelta(0)<=now-stamp(f["kickoff_time"])<=AGE
    except (ValueError,KeyError,TypeError,AttributeError):
        return False


def counts(f):
    result={}
    for group in f.get("stats") or []:
        ident=group.get("identifier")
        if ident not in {"goals_scored","assists","own_goals","yellow_cards","red_cards","saves","bonus"}:
            continue
        for side in ("h","a"):
            for row in group.get(side,[]):
                pid,value=row.get("element"),row.get("value")
                if type(pid) is int and pid>0 and type(value) is int and value>=0:
                    result[(ident,side,pid)]=value
    return result


def official_stats(f):
    c=counts(f)
    result={}
    # Do not treat an absent stat group as zero.
    present={row.get("identifier") for row in f.get("stats") or []}
    for key,label in (("yellow_cards","Yellow cards"),("red_cards","Red cards"),("saves","Saves"),
                      ("goals_scored","Player goals"),("assists","FPL assists")):
        if key in present:
            result[label]=[sum(v for (k,s,p),v in c.items() if k==key and s==side) for side in ("h","a")]
    return result


def name_match(team, provider):
    a=norm(provider)
    names={norm(team.get("name")),norm(team.get("short_name"))}
    # Generic suffix and abbreviations only; never infer from a hardcoded club list.
    b=re.sub(r"(footballclub|fc)$","",a)
    names={re.sub(r"(footballclub|fc)$","",x) for x in names if x}
    if b in names:
        return True
    words=re.findall(r"[A-Za-z]+",str(provider or ""))
    abbr="".join(w[0] for w in words).casefold()
    if len(abbr)>=3 and abbr in names:
        return True
    short=norm(team.get("short_name"))
    if len(short)>=3 and any(norm(w).startswith(short) for w in words):
        return True
    # Dynamic token abbreviations such as a shortened city name; require both
    # ordered teams and a unique kickoff candidate in bind_match.
    left=[norm(w) for w in re.findall(r"[A-Za-z]+",str(team.get("name") or "")) if norm(w) not in {"fc","afc"}]
    right=[norm(w) for w in words if norm(w) not in {"fc","afc"}]
    def compatible(x,y):
        return x==y or min(len(x),len(y))>=3 and (x.startswith(y) or y.startswith(x))
    return bool(left) and len(left)==len(right) and all(compatible(x,y) for x,y in zip(left,right))


def bind_match(f,teams,rows):
    kickoff=stamp(f["kickoff_time"])
    candidates=[]
    for row in rows:
        try:
            if norm(row["league"]["name"]) not in {"premierleague","englishpremierleague","englandpremierleague"}:
                continue
            if abs(stamp(row["time_utc"])-kickoff)>timedelta(minutes=5):
                continue
            if (name_match(teams[f["team_h"]],row["home_team"]["name"]) and
                name_match(teams[f["team_a"]],row["away_team"]["name"]) and
                re.fullmatch(r"m_[A-Za-z0-9_-]+",row["id"])):
                candidates.append(row)
        except (KeyError,ValueError,TypeError,AttributeError):
            continue
    return candidates[0] if len(candidates)==1 else None


def number(v):
    if not isinstance(v,(int,float,str)) or isinstance(v,bool):
        raise ValueError("Invalid stat")
    m=re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*%?(?:\s*\(\d+(?:\.\d+)?%\))?\s*",str(v))
    if not m:
        raise ValueError("Unparseable stat")
    x=float(m[1])
    return int(x) if x.is_integer() else x


def rich_stats(rows):
    out={}; invalid=set()
    for row in rows:
        label=STAT_LABELS.get(norm(row.get("title"))) or STAT_LABELS.get(norm(row.get("key")))
        if not label or label in invalid:
            continue
        try:
            pair=[number(row["home"]),number(row["away"])]
            if label=="Possession" and (max(pair)>100 or not 98<=sum(pair)<=102):
                continue
            if label!="Possession" and any(type(x) is not int for x in pair):
                continue
            if label in out and out[label]!=pair:
                out.pop(label,None); invalid.add(label); continue
            out[label]=pair
        except (TypeError,ValueError,KeyError):
            continue
    return out


def pitch_snapshot(f, bound, data, now):
    if data.get("match_id")!=bound["id"] or data.get("status") not in {"started","finished"}:
        raise ValueError("Provider fixture identity/status mismatch")
    if final(f) and data["status"]!="finished":
        raise ValueError("Final statistics still pending")
    observed=stamp(data["fetched_at"])
    if data.get("stale") is not False or not timedelta(0)<=now-observed<=timedelta(minutes=10):
        raise ValueError("Stale live snapshot")
    if [data.get("score_home"),data.get("score_away")]!=score(f):
        raise ValueError("Provider score differs from current official fixture; retry enrichment")
    for side in ("home","away"):
        a=data[side+"_team"]; b=bound[side+"_team"]
        if a.get("id")!=b.get("id") and norm(a.get("name"))!=norm(b.get("name")):
            raise ValueError("Provider team identity mismatch")
    timeline=[]
    for row in data.get("events",[]):
        if row.get("type") not in {"goal","own_goal","penalty"}:
            continue
        player=row.get("player") or {}; assist=row.get("assist") or {}
        m=row.get("minute"); extra=row.get("added",0)
        if type(m) is not int or not 0<=m<=130 or type(extra) is not int or not 0<=extra<=30 or not player.get("name"):
            continue
        timeline.append({"player":player["name"],"assist":assist.get("name"),"type":row["type"],
                         "minute":str(m)+(f"+{extra}" if extra else ""),
                         "score":[row.get("score_home"),row.get("score_away")]})
    return {"stats":rich_stats(data.get("stats",[])),"timeline":timeline,
            "minute":(data.get("clock") or {}).get("minute"),"at":observed.isoformat()}


def final_stats(f,bound,data,now):
    if data.get("match_id")!=bound["id"] or bound.get("status")!="finished" or [
            bound.get("score_home"),bound.get("score_away")]!=score(f):
        raise ValueError("Final match identity or result mismatch")
    for side in ("home","away"):
        a=data[side+"_team"]; b=bound[side+"_team"]
        if a.get("id")!=b.get("id") and norm(a.get("name"))!=norm(b.get("name")):
            raise ValueError("Final statistic team mismatch")
    periods=[p for p in data.get("periods",[]) if norm(p.get("period")) in {"all","fulltime","fullmatch","match"}]
    if len(periods)!=1:
        raise ValueError("Missing full-match statistic period")
    rows=[item for g in periods[0].get("groups",[]) for item in g.get("items",[])]
    return {"stats":rich_stats(rows),"timeline":[],"minute":90,"at":now.isoformat()}


def enrich(fixtures,teams,now,key=None):
    if not key:
        print("::warning::PITCHAPI_API_KEY is not configured; official FPL counts only. Missing match statistics remain unavailable.")
        return {}
    # Fetch only active/recent fixtures. A refused request is never retried around access controls.
    result={}; dates={}
    for f in fixtures:
        if not recent(f,now) or score(f) is None:
            continue
        try:
            day=stamp(f["kickoff_time"]).astimezone(timezone.utc).date().isoformat()
            if day not in dates:
                dates[day]=get("date/"+day,key,status="all")["matches"]
            bound=bind_match(f,teams,dates[day])
            if bound is None:
                print(f"::warning::No unique supplemental match mapping for FPL fixture {f['id']}")
                continue
            data=get("matches/"+bound["id"]+"/live",key)
            try:
                result[f["id"]]=pitch_snapshot(f,bound,data,datetime.now(timezone.utc))
            except (ValueError,TypeError,KeyError,AttributeError):
                if not final(f):
                    raise
                data=get("matches/"+bound["id"]+"/stats",key)
                result[f["id"]]=final_stats(f,bound,data,datetime.now(timezone.utc))
        except requests.HTTPError as exc:
            print(f"::warning::Supplemental match feed HTTP {exc.response.status_code if exc.response is not None else 'unknown'}")
            if exc.response is not None and exc.response.status_code in {401,403,429}:
                break
        except (requests.RequestException,ValueError,TypeError,KeyError,AttributeError) as exc:
            print(f"::warning::Supplemental match feed unavailable for fixture {f['id']} ({type(exc).__name__})")
    return result
