"""Durable, single-server queue engine. All mutations are SQLite transactions."""
from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3
import time
import uuid


class QueueError(Exception):
    pass


class Queue:
    def __init__(self, path, demo=True, clock=time.time):
        self.path = str(path)
        self.demo = demo
        self.clock = clock
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript('''
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS settings (
                    id INTEGER PRIMARY KEY CHECK(id=1), batch INTEGER, next_number INTEGER);
                INSERT OR IGNORE INTO settings VALUES(1,1,1);
                CREATE TABLE IF NOT EXISTS tickets (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, batch INTEGER NOT NULL,
                    number INTEGER NOT NULL, request_id TEXT NOT NULL UNIQUE,
                    status TEXT NOT NULL, issued_at REAL NOT NULL,
                    UNIQUE(batch,number));
                CREATE TABLE IF NOT EXISTS desks (
                    id INTEGER PRIMARY KEY, status TEXT NOT NULL DEFAULT 'ready',
                    paused INTEGER NOT NULL DEFAULT 0,
                    ticket_id INTEGER UNIQUE REFERENCES tickets(id),
                    call_id TEXT, deadline REAL, display_last REAL, camera_last REAL);
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL,
                    kind TEXT NOT NULL, desk_id INTEGER, ticket_id INTEGER, detail TEXT);
                CREATE TABLE IF NOT EXISTS received_events (
                    event_id TEXT PRIMARY KEY, at REAL NOT NULL);
            ''')
            for i in range(1, 6):
                db.execute('INSERT OR IGNORE INTO desks(id) VALUES(?)', (i,))

    def connect(self):
        db = sqlite3.connect(self.path, timeout=15, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('PRAGMA synchronous=FULL')
        return db

    @contextmanager
    def tx(self):
        db = self.connect()
        try:
            db.execute('BEGIN IMMEDIATE')
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def log(self, db, kind, desk=None, ticket=None, detail=''):
        db.execute('INSERT INTO events(at,kind,desk_id,ticket_id,detail) VALUES(?,?,?,?,?)',
                   (self.clock(), kind, desk, ticket, str(detail)))

    @staticmethod
    def desk(db, desk_id):
        row = db.execute('SELECT * FROM desks WHERE id=?', (desk_id,)).fetchone()
        if not row:
            raise QueueError('Unknown desk')
        return row

    def healthy(self, desk):
        return self.demo or all(desk[k] is not None and 0 <= self.clock()-desk[k] <= 5
                                for k in ('display_last', 'camera_last'))

    def dispatch(self, db):
        for desk in db.execute("SELECT * FROM desks WHERE status='ready' AND paused=0 ORDER BY id").fetchall():
            if not self.healthy(desk):
                continue
            ticket = db.execute("SELECT * FROM tickets WHERE status='waiting' ORDER BY id LIMIT 1").fetchone()
            if not ticket:
                break
            db.execute("UPDATE tickets SET status='called' WHERE id=?", (ticket['id'],))
            db.execute("UPDATE desks SET status='called',ticket_id=?,call_id=?,deadline=NULL WHERE id=?",
                       (ticket['id'], str(uuid.uuid4()), desk['id']))
            self.log(db, 'called', desk['id'], ticket['id'])

    def reserve_ticket(self, request_id):
        if not isinstance(request_id, str) or not 8 <= len(request_id) <= 100:
            raise QueueError('A stable request_id of 8–100 characters is required')
        with self.tx() as db:
            old = db.execute('SELECT * FROM tickets WHERE request_id=?', (request_id,)).fetchone()
            if old:
                return dict(old), False
            cfg = db.execute('SELECT * FROM settings').fetchone()
            batch, number = cfg['batch'], cfg['next_number']
            if number > 500:
                active = db.execute("SELECT COUNT(*) FROM tickets WHERE status NOT IN ('completed','no_show','cancelled')").fetchone()[0]
                if active:
                    raise QueueError('All 500 slips issued. Wait for this batch to finish.')
                batch, number = batch+1, 1
                self.log(db, 'batch_started', detail=batch)
            cur = db.execute("INSERT INTO tickets(batch,number,request_id,status,issued_at) VALUES(?,?,?,'printing',?)",
                             (batch, number, request_id, self.clock()))
            db.execute('UPDATE settings SET batch=?,next_number=?', (batch, number+1))
            self.log(db, 'ticket_reserved', ticket=cur.lastrowid)
            return dict(db.execute('SELECT * FROM tickets WHERE id=?', (cur.lastrowid,)).fetchone()), True

    def finish_print(self, ticket_id, success, detail=''):
        with self.tx() as db:
            t = db.execute('SELECT * FROM tickets WHERE id=?', (ticket_id,)).fetchone()
            if not t or t['status'] != 'printing':
                raise QueueError('Ticket is not awaiting print')
            db.execute('UPDATE tickets SET status=? WHERE id=?', ('waiting' if success else 'print_error', ticket_id))
            self.log(db, 'print_sent' if success else 'print_error', ticket=ticket_id, detail=detail)
            self.dispatch(db)

    def display_ack(self, desk_id, call_id):
        with self.tx() as db:
            d = self.desk(db, desk_id)
            db.execute('UPDATE desks SET display_last=? WHERE id=?', (self.clock(), desk_id))
            # Stale browser snapshots cannot arm a different student's timeout.
            if d['status'] == 'called' and d['call_id'] == call_id and d['deadline'] is None:
                if self.demo or (d['camera_last'] is not None and 0 <= self.clock()-d['camera_last'] <= 5):
                    db.execute('UPDATE desks SET deadline=? WHERE id=?', (self.clock()+30, desk_id))
                    self.log(db, 'display_confirmed', desk_id, d['ticket_id'])
            self.dispatch(db)

    def heartbeat(self, desk_id):
        with self.tx() as db:
            self.desk(db, desk_id)
            db.execute('UPDATE desks SET camera_last=? WHERE id=?', (self.clock(), desk_id))
            self.dispatch(db)

    def camera_fault(self, desk_id):
        with self.tx() as db:
            d = self.desk(db, desk_id)
            db.execute('UPDATE desks SET camera_last=NULL,deadline=NULL WHERE id=?', (desk_id,))
            if d['camera_last'] is not None:
                self.log(db, 'camera_uncertain', desk_id, d['ticket_id'])

    def finish(self, db, d, status):
        db.execute('UPDATE tickets SET status=? WHERE id=?', (status, d['ticket_id']))
        db.execute("UPDATE desks SET status='ready',ticket_id=NULL,call_id=NULL,deadline=NULL WHERE id=?", (d['id'],))
        self.log(db, status, d['id'], d['ticket_id'])

    def sensor(self, observations):
        if not isinstance(observations, list) or not 1 <= len(observations) <= 5:
            raise QueueError('Provide 1–5 camera events')
        with self.tx() as db:
            # Same submitted batch: smaller desk ID receives the earlier token.
            for event in sorted(observations, key=lambda e: int(e['desk_id'])):
                event_id = event.get('event_id')
                if not isinstance(event_id, str) or not 8 <= len(event_id) <= 100:
                    raise QueueError('Invalid event_id')
                if event.get('kind') not in ('arrived', 'departed'):
                    raise QueueError('Invalid camera event')
                if db.execute('SELECT 1 FROM received_events WHERE event_id=?', (event_id,)).fetchone():
                    continue
                d = self.desk(db, event['desk_id'])
                db.execute('INSERT INTO received_events VALUES(?,?)', (event_id, self.clock()))
                if d['call_id'] != event.get('call_id') or not d['ticket_id']:
                    self.log(db, 'stale_camera_event', d['id'], detail=event_id)
                    continue
                if event['kind'] == 'arrived' and d['status'] == 'called' and (self.demo or d['deadline'] is not None):
                    db.execute("UPDATE desks SET status='serving',deadline=NULL WHERE id=?", (d['id'],))
                    db.execute("UPDATE tickets SET status='serving' WHERE id=?", (d['ticket_id'],))
                    self.log(db, 'arrived', d['id'], d['ticket_id'])
                elif event['kind'] == 'departed' and d['status'] == 'serving':
                    self.finish(db, d, 'completed')
            self.dispatch(db)

    def tick(self):
        with self.tx() as db:
            for d in db.execute("SELECT * FROM desks WHERE status='called' AND deadline IS NOT NULL").fetchall():
                if not self.healthy(d):
                    db.execute('UPDATE desks SET deadline=NULL WHERE id=?', (d['id'],))
                    self.log(db, 'timer_suspended_connection', d['id'], d['ticket_id'])
                elif self.clock() >= d['deadline']:
                    self.finish(db, d, 'no_show')
            self.dispatch(db)

    def admin(self, action, desk_id=None, ticket_id=None, call_id=None):
        with self.tx() as db:
            if action == 'cancel_print':
                t = db.execute('SELECT * FROM tickets WHERE id=?', (ticket_id,)).fetchone()
                if not t or t['status'] != 'print_error':
                    raise QueueError('Only failed/uncertain print tickets can be cancelled')
                db.execute("UPDATE tickets SET status='cancelled' WHERE id=?", (ticket_id,))
                self.log(db, 'print_cancelled', ticket=ticket_id)
            elif action == 'recall':
                t = db.execute('SELECT * FROM tickets WHERE id=?', (ticket_id,)).fetchone()
                batch = db.execute('SELECT batch FROM settings').fetchone()[0]
                if not t or t['batch'] != batch or t['status'] != 'no_show':
                    raise QueueError('Recall is allowed only for a no-show in the current batch')
                # Return to original FIFO position; occupied desks are not interrupted.
                db.execute("UPDATE tickets SET status='waiting' WHERE id=?", (ticket_id,))
                self.log(db, 'recalled', ticket=ticket_id)
            else:
                d = self.desk(db, desk_id)
                if action in ('pause', 'unpause'):
                    db.execute('UPDATE desks SET paused=? WHERE id=?', (int(action == 'pause'), desk_id))
                else:
                    if not call_id or d['call_id'] != call_id:
                        raise QueueError('Desk changed. Refresh before trying again.')
                    if action == 'hold' and d['status'] == 'serving':
                        db.execute("UPDATE desks SET status='held' WHERE id=?", (desk_id,))
                        db.execute("UPDATE tickets SET status='held' WHERE id=?", (d['ticket_id'],))
                    elif action == 'resume' and d['status'] == 'held':
                        db.execute("UPDATE desks SET status='serving',call_id=? WHERE id=?", (str(uuid.uuid4()), desk_id))
                        db.execute("UPDATE tickets SET status='serving' WHERE id=?", (d['ticket_id'],))
                    elif action == 'resolve' and d['status'] in ('held', 'serving'):
                        self.finish(db, d, 'completed')
                    elif action == 'no_show' and d['status'] == 'called':
                        self.finish(db, d, 'no_show')
                    else:
                        raise QueueError('Action not available in the current desk state')
                self.log(db, 'admin_'+action, desk_id, d['ticket_id'])
            self.dispatch(db)

    def recover(self):
        with self.tx() as db:
            # Never reprint an uncertain physical receipt automatically.
            db.execute("UPDATE tickets SET status='print_error' WHERE status='printing'")
            db.execute('UPDATE desks SET display_last=NULL,camera_last=NULL,deadline=NULL')
            self.log(db, 'server_restarted', detail='Display timers await a fresh acknowledgement')

    def snapshot(self, private=False):
        db = self.connect()
        try:
            db.execute('BEGIN')
            cfg = dict(db.execute('SELECT batch,next_number FROM settings').fetchone())
            cfg.update(now=self.clock(), demo=self.demo, max_tokens=500, arrival_seconds=30)
            cfg['desks'] = [dict(r) for r in db.execute('''
                SELECT d.*,t.number,t.batch FROM desks d LEFT JOIN tickets t ON d.ticket_id=t.id ORDER BY d.id''')]
            cfg['waiting'] = [dict(r) for r in db.execute("SELECT id,number,batch FROM tickets WHERE status='waiting' ORDER BY id LIMIT 30")]
            cfg['counts'] = {r['status']:r['n'] for r in db.execute('SELECT status,COUNT(*) n FROM tickets WHERE batch=? GROUP BY status', (cfg['batch'],))}
            if private:
                cfg['exceptions'] = [dict(r) for r in db.execute("SELECT id,number,batch,status FROM tickets WHERE status IN ('no_show','print_error') AND batch=? ORDER BY id DESC LIMIT 100", (cfg['batch'],))]
                cfg['events'] = [dict(r) for r in db.execute('''SELECT e.*,t.number,t.batch FROM events e
                    LEFT JOIN tickets t ON e.ticket_id=t.id ORDER BY e.id DESC LIMIT 100''')]
            return cfg
        finally:
            db.close()
