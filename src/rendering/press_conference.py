"""Local HTML/CSS screenshot of the supplied purple press-conference board."""
from base64 import b64encode
from html import escape
from pathlib import Path
from shutil import which
import subprocess
import tempfile
from PIL import Image
from src.routine_policy import ET, stamp

CSS=Path(__file__).with_name("press_conference.css")
STATUS={"a":"Available","d":"Doubt","i":"Injured","s":"Suspended","u":"Unavailable","n":"Not in squad"}


def build_html(board,now,logo=None):
    clubs=board["clubs"]
    if not 1<=len(clubs)<=20:
        raise ValueError("Expected 1–20 participating clubs")
    def e(value):return escape(str(value),quote=True)
    rows=[(c["club"],r) for c in clubs for r in c["updates"]]
    rows.sort(key=lambda pair:stamp(pair[1]["source_at"]),reverse=True)
    reports=board.get("manager_reports",{})
    managers=[(c["club"],reports[c["club"]]) for c in clubs if c["club"] in reports]
    managers.sort(key=lambda pair:pair[1]["date"],reverse=True)
    label="PRESS CONFERENCE" if managers else "PRE-DEADLINE TEAM NEWS"
    def desc(r):
        chance=r.get("chance")
        chance_text=f" · {chance}% chance" if type(chance) is int and r["status"]!="a" else ""
        return f"{r['name']} · {STATUS[r['status']]}{chance_text} — {r['note']}"
    latest="".join(f'<div class="news"><strong>{e(c)}</strong><p>{e(desc(r))}</p></div>' for c,r in rows[:8])
    if not latest:latest='<div class="small">No fresh official FPL player notes reported. Availability is not confirmed for unreported players.</div>'
    feature=(f'<strong>{e(rows[0][0])}</strong><p>{e(desc(rows[0][1]))}</p>' if rows else 'No fresh official player note reported.')
    notes="".join(f'<div class="note"><b>{e(c)}:</b> {e(desc(r))}</div>' for c,r in rows[1:4])
    if not notes:notes='<div class="small">Check the official FPL player status before confirming transfers and captaincy.</div>'
    roundup="".join(f'<div class="club"><span class="rank">{i}</span><span class="name">{e(c["club"])}</span><span class="line">{e(c["updates"][0]["name"]+" · "+STATUS[c["updates"][0]["status"]]+(" +"+str(len(c["updates"])-1) if len(c["updates"])>1 else "") if c["updates"] else "No fresh note")}</span></div>' for i,c in enumerate(clubs,1))
    if managers:
        latest="".join(f'<div class="news"><strong>{e(c)}</strong><p>{e(r["note"])}</p></div>' for c,r in managers[:8])
        feature=f'<strong>{e(managers[0][0])}</strong><p>{e(managers[0][1]["note"])}</p><div class="small">{e(managers[0][1]["source"])} · {e(managers[0][1]["date"])}</div>'
        notes="".join(f'<div class="note"><b>{e(c)}:</b> {e(r["note"])}</div>' for c,r in managers[1:4]) or '<div class="small">Check team availability before the deadline.</div>'
        roundup="".join(f'<div class="club"><span class="rank">{i}</span><span class="name">{e(c["club"])}</span><span class="line">{e(reports[c["club"]]["note"] if c["club"] in reports else "Press report pending")}</span></div>' for i,c in enumerate(clubs,1))
    logo_html="FPL VORTEX"
    if logo and Path(logo).is_file():
        logo_html='<img alt="FPL VORTEX" src="data:image/png;base64,'+b64encode(Path(logo).read_bytes()).decode("ascii")+'">'
    deadline=stamp(board["deadline"]).astimezone(ET)
    year=deadline.year if deadline.month>=7 else deadline.year-1
    coverage=sum(bool(c["updates"]) for c in clubs)
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:"><style>{CSS.read_text(encoding='utf-8')}</style></head><body>
<header><div class="brand">{logo_html}</div><h1>{label}</h1><div class="gw">GAMEWEEK {e(board['gw'])}<br><small>{year}/{str(year+1)[-2:]}</small></div><div class="stamp">{'PRESS REPORTS + OFFICIAL FPL' if managers else 'OFFICIAL FPL TEAM NEWS'} • DATA AS OF {now:%d %b %Y · %H:%M} {e(now.tzname())} • DEADLINE {deadline:%d %b · %I:%M %p} ET</div></header>
<main><section class="panel latest"><h2 class="bar">LATEST NEWS</h2>{latest}</section>
<div class="center"><section class="panel feature"><h2 class="bar">{"KEY MANAGER UPDATES" if managers else "KEY FPL NOTES"}</h2><div class="highlight">{feature}</div><div class="coverage">{len(managers) if managers else coverage}/{len(clubs)} clubs with {"press reports" if managers else "fresh player notes"}</div><div class="small">{"Reported summaries; pending clubs are not confirmed." if managers else "Official FPL reports only. Conference completion not verified."}</div></section>
<section class="panel notes"><h2 class="bar">{"MANAGER'S NOTES" if managers else "AVAILABILITY WATCH"}</h2>{notes}</section></div>
<section class="panel roundup"><h2 class="bar">TEAM NEWS ROUND-UP</h2><div class="rounds" style="--clubs:{len(clubs)}">{roundup}</div></section></main>
<footer><div><strong>STAY UPDATED:</strong> {"Sources: Fantasy Football Scout via Vortex press state + official FPL" if managers else "Official FPL API • No update does not mean fit"} • Check before deadline</div><div class="social"><span>TELEGRAM t.me/FPLVortexDailyBot</span><span>YOUTUBE @FPLVORTEX</span><span>DISCORD @fplvortex</span><span>X @FPLVORTEXM</span></div></footer></body></html>"""


def render_overview(board,now,path,logo=None):
    browser=next((p for name in ("google-chrome","chromium","chromium-browser") if (p:=which(name))),None)
    if not browser:
        raise RuntimeError("Headless Chrome/Chromium is required for the press board")
    with tempfile.TemporaryDirectory() as tmp:
        tmp=Path(tmp)
        source=tmp/"press.html"
        source.write_text(build_html(board,now,logo),encoding="utf-8")
        target=tmp/"press.png"
        subprocess.run([browser,"--headless","--no-sandbox","--disable-gpu","--disable-background-networking",
                        "--disable-dev-shm-usage","--hide-scrollbars","--force-device-scale-factor=1",
                        "--window-size=1920,1080",f"--user-data-dir={tmp/'profile'}",f"--screenshot={target}",
                        source.as_uri()],check=True,timeout=60,capture_output=True)
        with Image.open(target) as im:
            if im.size!=(1920,1080):raise ValueError("Unexpected press conference screenshot dimensions")
            im.convert("RGB").save(path,"PNG",optimize=True)
    return path
