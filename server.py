from datetime import datetime, timedelta, timezone
import os,sys,json,sqlite3,time,threading,re,queue,base64,hmac
from pathlib import Path
from http.server import HTTPServer,BaseHTTPRequestHandler
os.chdir(Path(__file__).resolve().parent)
os.umask(0o077)
container=os.getenv('PARCELDESK_CONTAINER')=='1'
from playwright.sync_api import sync_playwright
db=sqlite3.connect('/data/parcels.db' if container else 'parcels.db',check_same_thread=False)
lock=threading.RLock()
db.execute('create table if not exists parcels(lr text primary key, contents text)')
jobs=queue.Queue()
pending=set()
batch=dict(total=0,failed=0,skipped=0)
db.execute('create table if not exists refresh_meta(id integer primary key,last_ok real)')
IST=timezone(timedelta(hours=5,minutes=30))
GAP=10
RECENT=4*3600
generation=0
def prepare(r):
    if len(r)==12:
        r.append({})
        if r[11].startswith('Checked '):
            now=datetime.now(IST)
            try:
                dt=datetime.strptime(str(now.year)+' '+r[11][8:],'%Y %d %b %H:%M').replace(tzinfo=IST)
                if dt>now:dt=dt.replace(year=now.year-1)
                r[12]['checked']=dt.timestamp()
            except ValueError:pass
    if r[7]==6 and r[10].upper().strip()=='ARRIVED AT DESTINATION':r[7]=2
    return r
def event(r,text):
    prepare(r)[12].setdefault('history',[]).append([time.time(),text])
def stop(reason='Stopped'):
    global generation
    if pending:
        generation+=1
        batch.update(cancelled=len(pending),ended=time.time(),reason=reason)
        pending.clear()
def read(lr):
    row=db.execute('select contents from parcels where lr=?',(lr,)).fetchone()
    return prepare(json.loads(row[0])) if row else None
def save(r):
    db.execute('insert into parcels values(?,?) on conflict(lr) do update set contents=excluded.contents',(r[0],json.dumps(r)))
    db.commit()
def enqueue(lr):
    if lr not in pending:
        if not pending:
            batch.update(total=0,failed=0,skipped=0,cancelled=0,started=time.time(),ended=0,reason='',streak=0)
        batch['total']+=1
        pending.add(lr)
        jobs.put((generation,lr))
def lookup(page,lr):
    response=page.goto('https://www.vrlgroup.in/Tracking/TrackShipment',wait_until='domcontentloaded',timeout=90000)
    if response and response.status in (401,403,429):raise PermissionError('VRL access limited')
    if page.locator('iframe[src*="captcha"]:visible').count():raise PermissionError('Verification required')
    page.locator('#lrnoo').fill(lr)
    page.get_by_role('button',name='Track Consignment').click()
    page.locator('#lrnum').filter(has_text=lr).wait_for(timeout=35000)
    lines=[x.strip() for x in page.locator('body').inner_text().splitlines() if x.strip()]
    def field(key,default='—'):
        for i,s in enumerate(lines[:-1]):
            if s.lower().rstrip(': ')==key.lower(): return lines[i+1]
        return default
    start=next(i for i,s in enumerate(lines) if s.strip('# ')==lr)
    status=field('Current Status',lines[start+1])
    origin,dest=field('Booking From'),field('Delivery To')
    if '—' in (origin,dest): raise ValueError('Incomplete result')
    return [origin,dest,field('Booking Date'),field('Consignment Arrived At'),field('Arrived On')],status,field('Number of Package')+' packages · '+field('Delivery Type'),scan_time(lines)
def scan_time(lines):
    stamps=[]
    for match in re.findall(r'\b\d{1,2}:\d\d,\s*\d{1,2}-[A-Za-z]{3}-\d{4}\b',' '.join(lines)):
        try:stamps.append(datetime.strptime(match,'%H:%M, %d-%b-%Y').replace(tzinfo=IST).timestamp())
        except ValueError:pass
    return max(stamps,default=None)
def fetch_tracking(lr):
    with sync_playwright() as p:
        browser=p.chromium.launch(channel=None if container else 'chrome',headless=True)
        try:return lookup(browser.new_page(),lr)
        finally:browser.close()

def worker():
    ready=0
    while True:
        token,lr=jobs.get()
        with lock:
            if token!=generation:continue
        time.sleep(max(0,ready-time.monotonic()))
        with lock:
            if token!=generation:continue
            if read(lr)[7] in (3,4):
                batch['skipped']+=1
                pending.discard(lr)
                if not pending:batch['ended']=time.time()
                continue
        start=time.monotonic()
        error=None
        try:result=fetch_tracking(lr)
        except Exception as exc:error=exc
        ready=time.monotonic()+GAP
        with lock:
            if token!=generation:continue
            r=read(lr)
            meta=r[12]
            pending.discard(lr)
            if r[7] in (3,4):batch['skipped']+=1
            elif error:
                batch['failed']+=1
                batch['streak']+=1
                r[11]='Lookup failed · retry or check VRL'
                meta.update(seconds=round(time.monotonic()-start,1),attempt=time.time())
                save(r)
                if isinstance(error,PermissionError):stop('Access restricted')
                elif batch['streak']>=3:stop('Paused after 3 failures')
            else:
                vals,status,info,scan=result
                batch['streak']=0
                old=(r[5],r[7],r[10])
                r[2:7]=vals
                r[8]=info
                r[10]=status
                r[11]='Checked '+datetime.now(IST).strftime('%d %b %H:%M')
                r[7]={'DELIVERED':3,'AT DESTINATION':2,'ARRIVED AT DESTINATION':2,'IN-TRANSIT':0,'IN TRANSIT':0}.get(status.strip().upper(),6)
                now=time.time()
                if old!=(r[5],r[7],status):event(r,status+' · '+r[5])
                if r[7]==3:meta['resolved']=now
                if r[7]==2 and r[6]!='—':meta['arrival']=r[6]
                if r[7]==0:meta.pop('arrival',None)
                meta.update(seconds=round(time.monotonic()-start,1),checked=now,attempt=now,scan=scan)
                db.execute('insert or replace into refresh_meta values(1,?)',(now,))
                save(r)
            if not pending:batch['ended']=time.time()
allowed_hosts={h.strip() for h in os.getenv('PARCELDESK_HOSTS','127.0.0.1:8765').split(',') if h.strip()}
allowed_origins={f'http://{h}' for h in allowed_hosts}|{f'https://{h}' for h in allowed_hosts}
auth_user=os.getenv('PARCELDESK_USER','admin')
auth_pass=os.getenv('PARCELDESK_PASS','')
class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def check_auth(self):
        if not auth_pass: return True
        hdr=self.headers.get('Authorization','')
        if hdr.startswith('Basic '):
            try:
                u,p=base64.b64decode(hdr[6:].strip()).decode('utf-8').split(':',1)
                if hmac.compare_digest(u,auth_user) and hmac.compare_digest(p,auth_pass): return True
            except Exception: pass
        self.send_response(401)
        self.send_header('WWW-Authenticate','Basic realm="ParcelDesk"')
        self.end_headers()
        return False
    def reply(self,body,mime):
        self.send_response(200)
        self.send_header('Content-Type',mime+'; charset=utf-8')
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Frame-Options','DENY')
        self.end_headers()
        self.wfile.write(body)
    def do_GET(self):
        if self.headers.get('Host') not in allowed_hosts:return self.send_error(403)
        if self.path=='/healthz':return self.reply(b'ok','text/plain')
        if not self.check_auth():return
        if self.path=='/':return self.reply(Path('index.html').read_bytes(),'text/html')
        if self.path not in ('/data','/dashboard'):return self.send_error(404)
        with lock:
            rows=[prepare(json.loads(x[0])) for x in db.execute('select contents from parcels order by rowid desc')]
            for r in rows:
                if r[0] in pending:r[11]='Checking VRL…'
            if self.path=='/dashboard':
                last=db.execute('select last_ok from refresh_meta where id=1').fetchone()
                rows=dict(rows=rows,progress=dict(batch,remaining=len(pending),last=max([last[0] if last else 0]+[r[12].get("checked",0) for r in rows]),cooldown=RECENT))
            self.reply(json.dumps(rows).encode(),'application/json')
    def do_POST(self):
        if self.headers.get('Origin') not in allowed_origins or self.headers.get('Host') not in allowed_hosts or self.headers.get('Content-Type')!='application/json':return self.send_error(403)
        if not self.check_auth():return
        try:
            op,ids,arg=json.loads(self.rfile.read(min(64000,int(self.headers['Content-Length']))))
            with lock:
                if op=='stop':stop()
                for lr in ids:
                    if not re.fullmatch('[0-9]{10}',lr):raise ValueError()
                    r=read(lr)
                    if op=='add' and not r:
                        r=[lr,'','—','—','—','—','—',5,'',{},'','',{}]
                        event(r,'Shipment added')
                        save(r)
                        enqueue(lr)
                    elif op in ('refresh','bulk') and r and r[7] not in (3,4):
                        if op=='bulk' and not r[11].startswith('Lookup failed') and time.time()-r[12].get('checked',0)<RECENT:continue
                        enqueue(lr)
                    elif op=='edit' and r:
                        labels={'informed':'Customer informed','collected':'COD collected','returning':'Return initiated'}
                        for key,value in arg.items():
                            if key in labels:
                                if type(value)!=bool:raise ValueError()
                            elif key not in ('name','mobile','invoice','notes','cod') or not isinstance(value,str) or len(value)>500:raise ValueError()
                            if r[9].get(key,'')==value:continue
                            if key in labels:event(r,labels[key]+(' ✓' if value else ' cleared'))
                            elif key=='notes':event(r,'Note · '+value if value else 'Notes cleared')
                            else:event(r,key.title()+' updated')
                            r[9][key]=value
                        r[1]=r[9].get('name',r[1])
                        save(r)
                    elif op=='state' and r and arg in (3,4,5):
                        r[7]=arg
                        r[12]['resolved']=time.time() if arg!=5 else None
                        event(r,{3:'Manually delivered',4:'Returned',5:'Reopened'}[arg])
                        save(r)
                        if arg==5:enqueue(lr)
            self.reply(b'[]','application/json')
        except Exception:self.send_error(400)
if __name__=='__main__':
    server=HTTPServer(('0.0.0.0' if container else '127.0.0.1',8765),Handler)
    threading.Thread(target=worker,daemon=True).start()
    server.serve_forever()

