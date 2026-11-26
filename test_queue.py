import concurrent.futures
import json
from pathlib import Path
import socket
import tempfile
import threading
import unittest
from urllib.request import Request, urlopen
from urllib.error import HTTPError
import uuid

from app import Application, make_handler
from http.server import ThreadingHTTPServer
from camera_worker import LockedPresenceGate
from queue_core import Queue, QueueError


class Clock:
    def __init__(self): self.now = 1000.0
    def __call__(self): return self.now
    def advance(self, seconds): self.now += seconds


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.clock = Clock()
        self.q = Queue(Path(self.tmp.name)/'test.db', clock=self.clock)

    def tearDown(self): self.tmp.cleanup()

    def issue(self, request=None):
        ticket, created = self.q.reserve_ticket(request or str(uuid.uuid4()))
        if created: self.q.finish_print(ticket['id'], True)
        return ticket

    def desk(self, i): return self.q.snapshot()['desks'][i-1]

    def event(self, i, kind, event_id=None):
        return dict(desk_id=i, call_id=self.desk(i)['call_id'], kind=kind,
                    event_id=event_id or str(uuid.uuid4()))

    def numbers(self): return [d['number'] for d in self.q.snapshot()['desks']]

    def test_first_five_and_next_available_desk(self):
        for _ in range(8): self.issue()
        self.assertEqual(self.numbers(), [1,2,3,4,5])
        self.q.sensor([self.event(3, 'arrived')])
        self.q.sensor([self.event(3, 'departed')])
        self.assertEqual(self.numbers(), [1,2,6,4,5])

    def test_simultaneous_departures_are_atomic_and_ordered(self):
        for _ in range(8): self.issue()
        self.q.sensor([self.event(i, 'arrived') for i in (1,2,3)])
        self.q.sensor([self.event(3, 'departed')])
        self.q.sensor([self.event(2, 'departed'), self.event(1, 'departed')])
        self.assertEqual(self.numbers(), [7,8,6,4,5])

    def test_threaded_issuance_unique_fifo_numbers(self):
        with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
            tickets=list(pool.map(lambda _: self.issue(), range(100)))
        self.assertEqual(sorted(t['number'] for t in tickets), list(range(1,101)))
        self.assertEqual(len({d['ticket_id'] for d in self.q.snapshot()['desks']}), 5)

    def test_same_issue_request_is_idempotent(self):
        request=str(uuid.uuid4())
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            results=list(pool.map(lambda _: self.q.reserve_ticket(request), range(20)))
        self.assertEqual(sum(created for _,created in results), 1)
        self.assertEqual({t['number'] for t,_ in results}, {1})

    def test_timeout_begins_only_after_display_ack(self):
        self.issue(); self.clock.advance(300); self.q.tick()
        self.assertEqual(self.desk(1)['status'], 'called')
        self.q.display_ack(1, self.desk(1)['call_id'])
        self.clock.advance(29.99); self.q.tick()
        self.assertEqual(self.desk(1)['status'], 'called')
        self.clock.advance(.01); self.q.tick()
        self.assertEqual(self.desk(1)['status'], 'ready')
        self.assertEqual(self.q.snapshot()['counts']['no_show'], 1)

    def test_service_has_no_thirty_second_limit(self):
        self.issue(); self.q.sensor([self.event(1,'arrived')])
        self.clock.advance(3600); self.q.tick()
        self.assertEqual(self.desk(1)['status'], 'serving')

    def test_empty_without_arrival_never_advances(self):
        for _ in range(6):self.issue()
        self.q.sensor([self.event(1,'departed')])
        self.assertEqual(self.numbers(), [1,2,3,4,5])

    def test_duplicate_and_stale_camera_events_do_not_skip(self):
        for _ in range(7):self.issue()
        self.q.sensor([self.event(1,'arrived')])
        old=self.event(1,'departed')
        self.q.sensor([old]);self.q.sensor([old])
        old['event_id']=str(uuid.uuid4());self.q.sensor([old])
        self.assertEqual(self.desk(1)['number'], 6)

    def test_hold_blocks_departure_then_support_can_resolve(self):
        for _ in range(6):self.issue()
        self.q.sensor([self.event(1,'arrived')])
        self.q.admin('hold',1,call_id=self.desk(1)['call_id'])
        self.q.sensor([self.event(1,'departed')])
        self.assertEqual(self.desk(1)['number'],1)
        self.q.admin('resolve',1,call_id=self.desk(1)['call_id'])
        self.assertEqual(self.desk(1)['number'],6)

    def test_stale_support_action_is_rejected(self):
        self.issue();old=self.desk(1)['call_id']
        self.q.sensor([self.event(1,'arrived')]);self.q.sensor([self.event(1,'departed')])
        with self.assertRaises(QueueError):self.q.admin('resolve',1,call_id=old)

    def test_paused_desk_gets_no_new_ticket(self):
        self.q.admin('pause',1);self.issue()
        self.assertEqual(self.numbers(),[None,1,None,None,None])

    def test_print_error_never_called(self):
        t,_=self.q.reserve_ticket(str(uuid.uuid4()))
        self.q.finish_print(t['id'],False)
        self.assertEqual(self.numbers(),[None]*5)
        self.q.admin('cancel_print',ticket_id=t['id'])
        self.assertEqual(self.q.snapshot()['counts']['cancelled'],1)

    def test_restart_preserves_service_and_resets_call_deadline(self):
        self.issue();self.issue()
        self.q.sensor([self.event(1,'arrived')])
        old=self.desk(1)['call_id']
        self.q.display_ack(2,self.desk(2)['call_id'])
        self.q=Queue(self.q.path,clock=self.clock);self.q.recover()
        self.assertEqual(self.desk(1)['call_id'],old)
        self.assertEqual(self.desk(1)['status'],'serving')
        self.assertIsNone(self.desk(2)['deadline'])

    def test_restart_uncertain_print_is_not_reprinted(self):
        t,_=self.q.reserve_ticket(str(uuid.uuid4()));self.q.recover()
        replay,created=self.q.reserve_ticket(t['request_id'])
        self.assertFalse(created);self.assertEqual(replay['status'],'print_error')

    def test_batch_500_blocks_and_then_rolls_over(self):
        for i in range(1,501):
            t=self.issue();self.assertEqual(t['number'],i)
            if i==500:
                with self.assertRaises(QueueError):self.issue()
            self.q.sensor([self.event(1,'arrived')]);self.q.sensor([self.event(1,'departed')])
        t=self.issue();self.assertEqual((t['batch'],t['number']),(2,1))

    def test_recall_current_batch_no_show(self):
        t=self.issue();self.q.admin('no_show',1,call_id=self.desk(1)['call_id'])
        self.q.admin('recall',ticket_id=t['id'])
        self.assertEqual(self.desk(1)['number'],1)

    def test_live_camera_or_display_loss_suspends_timeout(self):
        self.q.demo=False
        self.q.heartbeat(1);self.q.display_ack(1,None);self.issue()
        self.q.display_ack(1,self.desk(1)['call_id'])
        self.clock.advance(6);self.q.tick()
        self.assertEqual(self.desk(1)['status'],'called');self.assertIsNone(self.desk(1)['deadline'])
        self.q.heartbeat(1);self.q.display_ack(1,self.desk(1)['call_id'])
        self.assertEqual(self.desk(1)['deadline'],self.clock()+30)

    def test_camera_ambiguity_immediately_suspends_timer(self):
        self.issue();self.q.display_ack(1,self.desk(1)['call_id']);self.q.camera_fault(1)
        self.assertIsNone(self.desk(1)['deadline'])

    def test_simultaneous_http_issuance_print_order(self):
        app=Application(Path(self.tmp.name)/'app')
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            results=list(pool.map(lambda _:app.issue(str(uuid.uuid4())),range(30)))
        self.assertEqual(sorted(r['ticket']['number'] for r in results),list(range(1,31)))
        self.assertEqual([d['number'] for d in app.queue.snapshot()['desks']],[1,2,3,4,5])
        self.assertEqual(len(list((app.data/'receipts').glob('*.txt'))),30)


class PresenceTests(unittest.TestCase):
    def c(self, track_id, area=1000, distance=10):
        return (track_id, area, distance)

    def test_arrival_and_departure_debounce_for_locked_target(self):
        gate=LockedPresenceGate()
        self.assertIsNone(gate.observe('a','called',[self.c(1)],0))
        self.assertEqual(gate.observe('a','called',[self.c(1)],1),'arrived')
        self.assertIsNone(gate.observe('a','serving',[],1.5))
        self.assertIsNone(gate.observe('a','serving',[],3))
        self.assertIsNone(gate.observe('a','serving',[],4))
        self.assertEqual(gate.observe('a','serving',[],4.5),'departed')

    def test_other_people_do_not_replace_or_keep_target_alive(self):
        gate=LockedPresenceGate()
        gate.observe('a','called',[self.c(1,5000,5),self.c(2,3000,2)],0)
        self.assertEqual(gate.locked_track_id,1)
        self.assertEqual(gate.observe('a','called',[self.c(1,5000,5),self.c(2,8000,1)],1),'arrived')
        # ID 2 stays in the ROI after ID 1 leaves. The lock remains on ID 1.
        self.assertIsNone(gate.observe('a','serving',[self.c(2,8000,1)],1.5))
        self.assertEqual(gate.locked_track_id,1)
        self.assertIsNone(gate.observe('a','serving',[self.c(2,8000,1)],2.5))
        self.assertIsNone(gate.observe('a','serving',[self.c(2,8000,1)],3.5))
        self.assertEqual(gate.observe('a','serving',[self.c(2,8000,1)],4.5),'departed')

    def test_new_call_can_select_next_person(self):
        gate=LockedPresenceGate()
        gate.observe('a','called',[self.c(1)],0)
        gate.observe('a','called',[self.c(1)],1)
        gate.observe('b','called',[self.c(2)],1.2)
        self.assertEqual(gate.locked_track_id,2)


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.config={'keys':{r:'test-only-'+r for r in ('admin','kiosk','display','camera')}}
        self.app=Application(self.tmp.name,demo=False,config=self.config)
        self.server=ThreadingHTTPServer(('127.0.0.1',0),make_handler(self.app))
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        self.base='http://127.0.0.1:'+str(self.server.server_port)

    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.thread.join();self.tmp.cleanup()

    def test_live_api_requires_correct_role_and_blocks_simulator(self):
        with self.assertRaises(HTTPError) as error:urlopen(self.base+'/api/admin/state')
        self.assertEqual(error.exception.code,401)
        req=Request(self.base+'/api/demo/events',data=b'{"events":[]}',headers={'Authorization':'Bearer test-only-admin','Content-Type':'application/json'})
        with self.assertRaises(HTTPError) as error:urlopen(req)
        self.assertEqual(error.exception.code,403)
        req=Request(self.base+'/api/admin/state',headers={'Authorization':'Bearer test-only-admin'})
        self.assertIn('events',json.load(urlopen(req)))

    def test_static_and_public_state(self):
        self.assertIn(b'Accounts Queue',urlopen(self.base+'/').read())
        self.assertEqual(len(json.load(urlopen(self.base+'/api/state'))['desks']),5)
        with self.assertRaises(HTTPError):urlopen(self.base+'/../local-config.json')

    def test_printer_adapter_sends_one_receipt_on_retry(self):
        receiver=socket.socket();receiver.bind(('127.0.0.1',0));receiver.listen(1);receiver.settimeout(3)
        output=[]
        def capture():
            conn,_=receiver.accept()
            with conn:
                result=b''
                while True:
                    part=conn.recv(4096)
                    if not part:break
                    result+=part
                output.append(result)
        thread=threading.Thread(target=capture);thread.start()
        self.app.config['printer']={'host':'127.0.0.1','port':receiver.getsockname()[1]}
        request=str(uuid.uuid4());first=self.app.issue(request);second=self.app.issue(request)
        thread.join();receiver.close()
        self.assertEqual(len(output),1);self.assertIn(b'ACCOUNTS OFFICE',output[0])
        self.assertEqual(first['ticket']['id'],second['ticket']['id'])
        self.assertTrue(second['duplicate_request'])
        self.assertEqual(first['print_mode'],'sent_unconfirmed')


if __name__=='__main__':unittest.main()
