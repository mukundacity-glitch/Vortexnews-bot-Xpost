"""Durable weekly report obligations and single-item X delivery from verified artifacts."""
from __future__ import annotations
import argparse
import asyncio
import hashlib
import json
import os
import re
import subprocess
import tempfile
import zipfile
from datetime import date, datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from urllib.parse import urlsplit

import requests
from PIL import Image
from src.buffer_x import BufferX, BufferRejected, BufferDeferred, BufferError, CHANNEL, receipt
from src.routine_policy import ET, stamp, routine_allowed, routine_send_allowed, read_ledger, routine_gap, live_backlog
from src.xg8_notebook import REPORTS, SOURCE_SHA256, sha

LEDGER = "data/xg8_receipts.json"
START = date(2026,12,16)
MAX_AGE = timedelta(hours=24)
MAX_ZIP = 40_000_000
DAYS = (0,0,1,1,2,2,3,3)


def slots(now, state, ahead=timedelta(0)):
    """Every seven-day cycle creates eight obligations, never erased by missed ticks.
    Rebuild older unfulfilled slots as well; no fixed end-of-window expiry.
    """
    local = now.astimezone(ET)
    day = START
    while day <= (local+ahead).date():
        for i, report in enumerate(REPORTS):
            key = f"{day.isoformat()}-{report}"
            row = state.get(key, {})
            if row.get("status") in {"sent","reserved","awaiting","needs_review"}:
                continue
            if row.get("retry_at") and stamp(row["retry_at"]) > now:
                continue
            # Different morning/afternoon slots each cycle; no random sleep or hard collision.
            seed = int(hashlib.sha256(key.encode()).hexdigest()[:8],16)
            hour = (8 if i%2==0 else 14) + seed%3
            due = datetime.combine(day+timedelta(days=DAYS[i]), datetime.min.time(), ET).replace(hour=hour, minute=(seed//3)%60)
            if due <= local+ahead:
                # A delayed report must not publish a second edition within seven days.
                recent = [stamp(r["sent_at"]) for r in state.values() if r.get("report")==report and r.get("status")=="sent" and r.get("sent_at")]
                if recent and now-max(recent) < timedelta(days=7):
                    continue
                yield key, report, due
        day += timedelta(days=7)


def api(path, **params):
    repo = os.environ["GITHUB_REPOSITORY"]
    token = os.environ["GITHUB_TOKEN"]
    response = requests.get(f"https://api.github.com/repos/{repo}{path}", params=params,
                            headers={"Authorization":"Bearer "+token,"Accept":"application/vnd.github+json"},
                            timeout=(5,25),allow_redirects=False)
    response.raise_for_status()
    return response.json()


def artifact_name(key):
    return "xg8-ready-"+key


def ready_artifact(key, now):
    rows = api("/actions/artifacts", name=artifact_name(key), per_page=100)["artifacts"]
    rows = sorted(rows, key=lambda r:r["created_at"],reverse=True)
    for row in rows:
        if row.get("name") != artifact_name(key) or row.get("expired") or not timedelta(0)<=now-stamp(row["created_at"])<=MAX_AGE:
            continue
        run_id = row.get("workflow_run",{}).get("id")
        if type(run_id) is not int:
            continue
        run = api(f"/actions/runs/{run_id}")
        if (run.get("head_branch")=="main" and run.get("path",".").split("@")[0]==".github/workflows/xg8-generate.yml"
                and run.get("event") in {"schedule","workflow_dispatch"} and run.get("status")=="completed"
                and run.get("head_repository",{}).get("full_name")==os.environ["GITHUB_REPOSITORY"]
                and re.fullmatch(r"sha256:[0-9a-f]{64}",row.get("digest") or "")
                and 0<row.get("size_in_bytes",0)<=MAX_ZIP):
            return row
    return None


def plan(now):
    if not routine_allowed(now):
        return []
    state=read_ledger(LEDGER)
    selected=[]
    seen=set()
    for key, report, _ in slots(now,state,timedelta(hours=3)):
        if report in seen:
            continue
        seen.add(report)
        if not ready_artifact(key,now):
            selected.append({"slot":key,"report":report})
        if len(selected)==2:
            break
    return selected


def download(row):
    url=f"https://api.github.com/repos/{os.environ['GITHUB_REPOSITORY']}/actions/artifacts/{row['id']}/zip"
    response=requests.get(url,headers={"Authorization":"Bearer "+os.environ["GITHUB_TOKEN"]},timeout=(5,25),allow_redirects=False)
    if response.status_code!=302:
        raise ValueError("XG artifact download not authorized")
    location=response.headers.get("Location","")
    p=urlsplit(location)
    if p.scheme!="https" or p.username or p.password or not p.hostname or not p.hostname.endswith((".blob.core.windows.net",".actions.githubusercontent.com")):
        raise ValueError("Invalid artifact redirect")
    data=bytearray()
    with requests.get(location,stream=True,timeout=(5,60),allow_redirects=False) as response:
        response.raise_for_status()
        for chunk in response.iter_content(65536):
            data.extend(chunk)
            if len(data)>MAX_ZIP:
                raise ValueError("Artifact too large")
    raw=bytes(data)
    if "sha256:"+sha(raw)!=row["digest"]:
        raise ValueError("Artifact digest mismatch")
    return raw


def validate(raw,key,report,now):
    with zipfile.ZipFile(BytesIO(raw)) as z:
        names=z.namelist()
        expected={"1.png","1.txt","1.metadata.json","manifest.json"}
        if set(names)!=expected or len(names)!=len(expected) or sum(m.file_size for m in z.infolist())>MAX_ZIP:
            raise ValueError("Unexpected report archive contents")
        manifest=json.loads(z.read("manifest.json"))
        if manifest.get("slot")!=key or manifest.get("report")!=report or manifest.get("source_sha256")!=SOURCE_SHA256 or not timedelta(0)<=now-stamp(manifest["generated_at"])<=MAX_AGE:
            raise ValueError("Stale or wrong report manifest")
        for name in expected-{"manifest.json"}:
            if sha(z.read(name))!=manifest["sha256"][name]:
                raise ValueError("Report file integrity mismatch")
        raw_image=z.read("1.png")
        caption=z.read("1.txt").decode("utf-8").strip()
        meta=json.loads(z.read("1.metadata.json"))
        if meta.get("report")!=report or not timedelta(0)<=now-stamp(meta["retrieved_utc"])<=MAX_AGE:
            raise ValueError("Report evidence is stale or mismatched")
        if not caption or sum(2 if ord(c)>=0x2600 else 1 for c in caption)>280 or len(re.findall(r"(?<!\w)#\w+",caption))!=3:
            raise ValueError("Invalid report caption")
        with Image.open(BytesIO(raw_image)) as image:
            if image.format!="PNG" or image.size!=(2160,3840):
                raise ValueError("Report must be original 4K")
            image.verify()
        return raw_image,caption


def checkpoint(state):
    path=Path(LEDGER)
    path.parent.mkdir(exist_ok=True)
    tmp=path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state,indent=2,sort_keys=True)+"\n")
    tmp.replace(path)
    subprocess.run(["git","add","--",LEDGER],check=True,timeout=30)
    subprocess.run(["git","-c","user.name=FPL Vortex XG","-c","user.email=bot@users.noreply.github.com","commit","-m","Record weekly XG receipt [skip ci]","--",LEDGER],check=True,timeout=30)
    for _ in range(3):
        subprocess.run(["git","pull","--rebase","--autostash","origin","main"],check=True,timeout=60)
        if subprocess.run(["git","push","origin","HEAD:main"],timeout=60).returncode==0:
            return
    raise RuntimeError("Could not persist weekly XG receipt; no blind retry")


async def reconcile(client,row,state,save=checkpoint,result=None):
    if not row.get("buffer_id"):
        raise BufferError("XG reservation has no Buffer ID; manual reconciliation required")
    result=result if result is not None else await client.fetch(row["buffer_id"])
    if result.get("status")=="error" and result.get("channelId")==CHANNEL and result.get("channelService")=="twitter":
        row.update(status="needs_review")
        save(state)
        raise BufferError("Buffer reported error; inspect before retry")
    link=receipt(result)
    if link is None:
        print("XG receipt pending; no additional submission")
        return False
    row.update(status="sent",sent_at=datetime.now(timezone.utc).isoformat(),x_url=link.url)
    save(state)
    print("Confirmed weekly XG:",link.url)
    return True


async def send(client,key,report,raw,caption,state,save=checkpoint,guard=routine_send_allowed):
    if state.get(key,{}).get("status") in {"sent","reserved","awaiting","needs_review"} or not guard(LEDGER):
        return False
    with tempfile.TemporaryDirectory() as td:
        path=Path(td)/"report.png"
        path.write_bytes(raw)
        media=await client.upload_media(path)
        if not guard(LEDGER):
            return False
        attempts=state.get(key,{}).get("attempts",0)+1
        row=state[key]={"status":"reserved","report":report,"attempts":attempts,"image_sha256":sha(raw)}
        save(state)
        if not guard(LEDGER):
            row.update(status="retry",retry_at=datetime.now(timezone.utc).isoformat())
            save(state)
            return False
        try:
            result=await client.submit(caption,media)
        except BufferDeferred as exc:
            row.update(status="retry",attempts=attempts-1,reason=str(exc),retry_at=(datetime.now(timezone.utc)+timedelta(minutes=45)).isoformat())
            save(state)
            print(f"[X POLICY] Weekly report retained: {exc}")
            return False
        except BufferRejected:
            row.update(status="retry",retry_at=(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat())
            save(state)
            raise
        row.update(status="awaiting",buffer_id=result["id"])
        save(state)
        return await reconcile(client,row,state,save,result)


async def publish_due():
    state=read_ledger(LEDGER)
    pending=[r for r in state.values() if r.get("status") in {"reserved","awaiting"}]
    if pending:
        if len(pending)!=1:
            raise BufferError("Multiple unresolved weekly XG receipts")
        client=BufferX(os.environ.get("BUFFER_X_API_KEY"))
        await client.verify_account()
        await reconcile(client,pending[0],state)
        return
    now=datetime.now(timezone.utc)
    if not routine_allowed(now) or live_backlog(now):
        return
    for key,report,_ in slots(now,state):
        try:
            row=ready_artifact(key,now)
            if row is None:
                continue
            raw,caption=validate(download(row),key,report,datetime.now(timezone.utc))
        except (ValueError,KeyError,TypeError,requests.RequestException,zipfile.BadZipFile) as exc:
            print(f"::warning::XG {key} remains queued ({type(exc).__name__})")
            continue
        if routine_gap(datetime.now(timezone.utc),exclude=LEDGER):
            # A ready weekly item deserves the next gap, but not over matchday news.
            hold=os.getenv("FDR_NEWS_HOLD_FILE")
            if hold and routine_allowed():
                Path(hold).touch()
            return
        if not routine_send_allowed(LEDGER):
            return
        client=BufferX(os.environ.get("BUFFER_X_API_KEY"))
        await client.verify_account()
        await send(client,key,report,raw,caption,state)
        return


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("action",choices=("plan","publish"))
    args=parser.parse_args()
    if args.action=="plan":
        matrix=plan(datetime.now(timezone.utc))
        with open(os.environ["GITHUB_OUTPUT"],"a") as out:
            out.write("matrix="+json.dumps(matrix,separators=(",",":"))+"\n")
            out.write("due="+("true" if matrix else "false")+"\n")
    else:
        asyncio.run(publish_due())
