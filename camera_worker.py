"""Optional camera adapter. Dependencies load only when running a real camera.

The worker deliberately tracks one service target at a time. Once a person is
selected for the current call, other people entering the service ROI are ignored
until the selected person leaves and the server advances to a new call.
"""
import argparse
import json
from pathlib import Path
import time
from urllib.request import Request, urlopen
import uuid


class LockedPresenceGate:
    """Lock the first service target for a call and ignore every other track.

    The lock is scoped to ``call_id``. A target must remain inside the ROI for
    ``arrival`` seconds before an arrival is emitted. After arrival, only the
    locked track leaving the ROI can start the departure timer; other people in
    the ROI do not keep the service alive and cannot become the active target.
    """

    def __init__(self, arrival=1.0, departure=3.0, max_gap=2.0,
                 prearrival_release=1.0):
        self.arrival = arrival
        self.departure = departure
        self.max_gap = max_gap
        self.prearrival_release = prearrival_release
        self.reset(None)

    def reset(self, call_id):
        self.call_id = call_id
        self.locked_track_id = None
        self.present_since = None
        self.missing_since = None
        self.last = None
        self.armed = False
        self.arrival_sent = False
        self.departure_sent = False

    @staticmethod
    def choose_target(candidates):
        """Choose the likely front student from current ROI candidates.

        Each candidate is ``(track_id, area, anchor_distance)``. A person closer
        to the camera usually has the largest detected body box, so area is the
        primary signal. Distance from the service-zone anchor breaks ties.
        """
        if not candidates:
            return None
        return min(candidates, key=lambda c: (-c[1], c[2], c[0]))[0]

    def observe(self, call_id, status, candidates, now):
        """Process tracked people in the ROI.

        ``candidates`` contains tuples of ``(track_id, area, anchor_distance)``.
        Returns ``'arrived'``, ``'departed'`` or ``None``.
        """
        if call_id != self.call_id or (
            self.last is not None and now - self.last > self.max_gap
        ):
            self.reset(call_id)

        if not call_id or status not in ('called', 'serving'):
            self.reset(call_id)
            return None

        self.last = now
        ids_in_roi = {candidate[0] for candidate in candidates}

        if self.locked_track_id is None:
            self.locked_track_id = self.choose_target(candidates)
            if self.locked_track_id is None:
                self.present_since = None
                return None
            self.present_since = now
            self.missing_since = None

        locked_present = self.locked_track_id in ids_in_roi

        if locked_present:
            self.missing_since = None
            if self.present_since is None:
                self.present_since = now

            if now - self.present_since >= self.arrival:
                self.armed = True
                if status == 'called' and not self.arrival_sent:
                    self.arrival_sent = True
                    return 'arrived'
            return None

        # The locked student is outside the ROI. Importantly, other people in
        # the ROI are ignored here and never replace the lock mid-service.
        self.present_since = None
        if self.missing_since is None:
            self.missing_since = now

        if status == 'called' and not self.armed:
            # A passer-by can be selected briefly before the called student
            # arrives. Release that unarmed lock after a short absence.
            if now - self.missing_since >= self.prearrival_release:
                self.locked_track_id = None
                self.missing_since = None
            return None

        if (self.armed and status == 'serving' and
                not self.departure_sent and
                now - self.missing_since >= self.departure):
            self.departure_sent = True
            return 'departed'
        return None


def main():
    parser = argparse.ArgumentParser(description='Single-desk camera occupancy worker')
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--preview', action='store_true')
    args = parser.parse_args()
    cfg = json.loads(args.config.read_text())
    source = cfg['source']
    desk_id = int(cfg['desk_id'])
    if not 1 <= desk_id <= 5:
        parser.error('desk_id must be 1–5')
    roi = cfg['roi']
    if not (len(roi) == 4 and 0 <= roi[0] < roi[2] <= 1 and
            0 <= roi[1] < roi[3] <= 1):
        parser.error('roi must be normalized [left, top, right, bottom]')
    anchor = cfg.get('target_anchor', [0.5, 0.5])
    if not (isinstance(anchor, list) and len(anchor) == 2 and
            all(isinstance(v, (int, float)) and 0 <= v <= 1 for v in anchor)):
        parser.error('target_anchor must be normalized [x, y] inside the ROI')
    if not Path(cfg['model']).is_file():
        parser.error('Provide a local, compatible YOLO person-detection .pt model in config.model')

    import cv2
    from ultralytics import YOLO

    model = YOLO(cfg['model'])
    base = cfg.get('server', 'http://127.0.0.1:8080').rstrip('/')
    key = cfg['camera_key']
    gate = LockedPresenceGate(
        arrival=float(cfg.get('arrival_seconds', 1)),
        departure=float(cfg.get('departure_seconds', 3)),
        prearrival_release=float(cfg.get('prearrival_release_seconds', 1)),
    )
    tracker = cfg.get('tracker', 'bytetrack.yaml')

    def request(path, body=None):
        headers = {'Authorization': 'Bearer ' + key}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers['Content-Type'] = 'application/json'
        with urlopen(Request(base + path, data=data, headers=headers), timeout=3) as response:
            return json.load(response)

    capture = None
    try:
        while True:
            started = time.monotonic()
            try:
                if capture is None or not capture.isOpened():
                    capture = cv2.VideoCapture(source)
                    capture.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                ok, frame = capture.read()
                if not ok:
                    gate.reset(None)
                    request('/api/camera/fault', {'desk_id': desk_id})
                    capture.release()
                    time.sleep(1)
                    continue

                snapshot = request('/api/state')
                desk = next(d for d in snapshot['desks'] if d['id'] == desk_id)
                height, width = frame.shape[:2]
                l, t, r, b = [
                    int(roi[i] * (width if i % 2 == 0 else height))
                    for i in range(4)
                ]
                anchor_x = l + float(anchor[0]) * (r - l)
                anchor_y = t + float(anchor[1]) * (b - t)

                # ByteTrack gives each detected person a short-lived track ID.
                # That ID, not the total number of people in the ROI, is what
                # drives arrival/departure for the active student.
                result = model.track(
                    frame,
                    persist=True,
                    tracker=tracker,
                    classes=[0],
                    conf=float(cfg.get('confidence', 0.5)),
                    verbose=False,
                )[0]

                candidates = []
                preview_tracks = []
                boxes = result.boxes
                ids = None if boxes is None else boxes.id
                if boxes is not None and ids is not None:
                    xyxy = boxes.xyxy.cpu().tolist()
                    track_ids = ids.int().cpu().tolist()
                    for box, track_id in zip(xyxy, track_ids):
                        x1, y1, x2, y2 = box
                        # Use an upper-body/head-biased point for the service
                        # zone because the webcam is intended to face the queue.
                        px = (x1 + x2) / 2
                        py = y1 + 0.25 * (y2 - y1)
                        in_roi = l <= px <= r and t <= py <= b
                        area = max(0.0, (x2 - x1) * (y2 - y1))
                        distance = ((px - anchor_x) ** 2 + (py - anchor_y) ** 2) ** 0.5
                        if in_roi:
                            candidates.append((int(track_id), area, distance))
                        preview_tracks.append((int(track_id), box, in_roi))

                # Multiple people are no longer a camera fault. We heartbeat as
                # long as the camera/tracker pipeline itself is operating.
                request('/api/heartbeat', {'desk_id': desk_id})

                status = desk['status']
                if status == 'called' and desk['deadline'] is None:
                    status = 'awaiting_display'

                event = gate.observe(
                    desk['call_id'], status, candidates, time.monotonic()
                )
                if event:
                    payload = {
                        'events': [{
                            'desk_id': desk_id,
                            'call_id': desk['call_id'],
                            'kind': event,
                            'event_id': str(uuid.uuid4()),
                        }]
                    }
                    # Retry the SAME ID only. No event is queued for replay
                    # after an outage.
                    try:
                        request('/api/camera', payload)
                    except Exception:
                        request('/api/camera', payload)

                if args.preview:
                    cv2.rectangle(frame, (l, t), (r, b), (40, 180, 90), 2)
                    cv2.circle(frame, (int(anchor_x), int(anchor_y)), 5, (40, 180, 90), -1)
                    for track_id, (x1, y1, x2, y2), in_roi in preview_tracks:
                        is_locked = track_id == gate.locked_track_id
                        if is_locked:
                            color = (40, 180, 90)
                            label = f'TARGET ID {track_id}'
                            thickness = 3
                        else:
                            color = (150, 150, 150) if in_roi else (90, 90, 90)
                            label = f'ignored ID {track_id}' if in_roi else f'ID {track_id}'
                            thickness = 1
                        cv2.rectangle(
                            frame,
                            (int(x1), int(y1)),
                            (int(x2), int(y2)),
                            color,
                            thickness,
                        )
                        cv2.putText(
                            frame,
                            label,
                            (int(x1), max(18, int(y1) - 7)),
                            cv2.FONT_HERSHEY_SIMPLEX,
                            0.5,
                            color,
                            1,
                        )

                    target_text = (
                        'none' if gate.locked_track_id is None
                        else str(gate.locked_track_id)
                    )
                    cv2.putText(
                        frame,
                        f'Desk {desk_id} | target {target_text} | ROI people {len(candidates)} | {desk["status"]}',
                        (20, 30),
                        cv2.FONT_HERSHEY_SIMPLEX,
                        0.62,
                        (40, 180, 90),
                        2,
                    )
                    cv2.imshow('Queue camera calibration (Q to stop)', frame)
                    if cv2.waitKey(1) & 0xFF == ord('q'):
                        break
            except KeyboardInterrupt:
                break
            except Exception as exc:
                # Source URL or credentials are deliberately not printed.
                print('Camera/server unavailable:', type(exc).__name__)
                gate.reset(None)
                try:
                    request('/api/camera/fault', {'desk_id': desk_id})
                except Exception:
                    pass
                time.sleep(1)
            time.sleep(max(0, 0.2 - (time.monotonic() - started)))
    finally:
        if capture is not None:
            capture.release()
        cv2.destroyAllWindows()


if __name__ == '__main__':
    main()
