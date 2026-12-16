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
def read(lr):
    row=db.execute('select contents from parcels where lr=?',(lr,)).fetchone()
    return json.loads(row[0]) if row else None
def save(r):
    db.execute('insert into parcels values(?,?) on conflict(lr) do update set contents=excluded.contents',(r[0],json.dumps(r)))
    db.commit()
def enqueue(lr):
    if lr not in pending:
        pending.add(lr)
        jobs.put(lr)
def lookup(page,lr):
    page.goto('https://www.vrlgroup.in/Tracking/TrackShipment',wait_until='domcontentloaded',timeout=90000)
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
    return [origin,dest,field('Booking Date'),field('Consignment Arrived At'),field('Arrived On')],status,field('Number of Package')+' packages · '+field('Delivery Type')
def worker():
    while True:
        lr=jobs.get()
        try:
            with lock:
                if read(lr)[7] in (3,4): continue
            with sync_playwright() as p:
                b=p.chromium.launch(channel=None if container else 'chrome',headless=True)
                vals,s,info=lookup(b.new_page(),lr)
                b.close()
            with lock:
                r=read(lr)
                r[2:7]=vals
                r[8]=info
                r[10]=s
                r[11]='Checked '+time.strftime('%d %b %H:%M')
                if r[7] not in (3,4):
                    r[7]={'DELIVERED':3,'AT DESTINATION':2,'IN-TRANSIT':0,'IN TRANSIT':0}.get(s.upper(),6)
                save(r)
        except Exception as e:
            print(str(e)[:400],flush=True)
            with lock:
                r=read(lr)
                r[11]='Lookup failed · retry or check VRL'
                save(r)
        finally:
            with lock: pending.discard(lr)
        time.sleep(4)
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
        if self.path!='/data':return self.send_error(404)
        with lock:
            rows=[json.loads(x[0]) for x in db.execute('select contents from parcels order by rowid desc')]
            for r in rows:
                if r[0] in pending:r[11]='Checking VRL…'
            self.reply(json.dumps(rows).encode(),'application/json')
    def do_POST(self):
        if self.headers.get('Origin') not in allowed_origins or self.headers.get('Host') not in allowed_hosts or self.headers.get('Content-Type')!='application/json':return self.send_error(403)
        if not self.check_auth():return
        try:
            op,ids,arg=json.loads(self.rfile.read(min(64000,int(self.headers['Content-Length']))))
            with lock:
                for lr in ids:
                    if not re.fullmatch('[0-9]{10}',lr):raise ValueError()
                    r=read(lr)
                    if op=='add' and not r:
                        save([lr,'','—','—','—','—','—',5,'',{},'',''])
                        enqueue(lr)
                    elif op=='refresh' and r and r[7] not in (3,4):enqueue(lr)
                    elif op=='edit' and r:
                        r[1]=arg['name']
                        r[9]=arg
                        save(r)
                    elif op=='state' and r and arg in (3,4,5):
                        r[7]=arg
                        save(r)
                        if arg==5:enqueue(lr)
            self.reply(b'[]','application/json')
        except Exception:self.send_error(400)
if __name__=='__main__':
    server=HTTPServer(('0.0.0.0' if container else '127.0.0.1',8765),Handler)
    threading.Thread(target=worker,daemon=True).start()
    server.serve_forever()

