# Accounts Smart Queue

A camera-assisted queue management prototype for university accounts offices.

Students request a numbered ticket from a self-service kiosk. The system assigns waiting tickets to available desks and displays where each student should go. An optional webcam worker detects arrival and departure, allowing the queue to advance without routine officer clicks.

Supports a five-desk setup and a single-desk launcher for testing with fewer resources.

> **Project status:** Working local prototype. The queue logic has automated tests, but real camera accuracy, physical printing, and production deployment still require validation. The current interface primarily uses Bengali.

## Why This Project Exists

Students often crowd around accounts desks when ticket announcements are unclear or numbers appear to skip unexpectedly.

This project provides:

- One central waiting list.
- A clear ticket number for each desk.
- Automatic assignment when a desk becomes available.
- A record of ticket activity for troubleshooting.
- A way to test camera-assisted service completion.

## Features

- Sequential ticket numbers from **1 to 500** per batch.
- Automatic assignment of the oldest waiting ticket.
- One active ticket per desk.
- **30 seconds to arrive** after a ticket is displayed.
- Automatic no-show handling.
- No fixed time limit once service starts.
- Persistent tickets and history in SQLite.
- Recovery after a server restart.
- Duplicate-request and duplicate-event protection.
- Optional webcam-based arrival and departure detection.
- Single-target service lock: once the front student is selected, other people entering the same service ROI are ignored until that student leaves.
- Support controls for Hold, Resume, Pause, Recall, and exceptional service completion.
- Demo receipts and an initial network ESC/POS printer adapter.

## How It Works

1. A student presses **Get Token** on the kiosk.
2. The server creates a ticket and processes its receipt.
3. An available desk receives the oldest waiting ticket.
4. The desk display shows the ticket number.
5. The student has 30 seconds to arrive.
6. Arrival changes the ticket to **Serving**.
7. Confirmed departure completes the ticket.
8. The desk receives the next waiting ticket.

If the student does not arrive within the allowed time, the ticket becomes **No-show**.

Only issued tickets can be called. An empty waiting list does not generate new ticket numbers automatically.

### Example: Five Desks

The desks initially receive tickets 1, 2, 3, 4, and 5.

If Desk 3 finishes first, it receives ticket 6.

If Desks 1 and 2 then finish in the same submitted event batch, they receive tickets 7 and 8 respectively. For separate requests, assignment follows the order in which the server processes them.

### Example: One Desk

Desk 1 calls ticket 1. After that service finishes, it calls ticket 2, followed by ticket 3.

Other issued tickets remain in the waiting list.

## Requirements

### Basic Demo

- Python **3.10 or later**
- A modern web browser

The basic demo uses Python's standard library. It does not require a camera, printer, or additional Python packages.

### Webcam Testing

- A working webcam
- The packages in `requirements-camera.txt`
- Compatible YOLO person-detection model weights
- Internet access for the initial package and model downloads

### Physical Printing

The included hardware adapter targets compatible **network ESC/POS printers over TCP**.

USB-only printers and proprietary ticket machines require additional integration.

## Quick Start

Download or clone the repository, then open a terminal in the project folder containing `app.py`.

### Five-Desk Demo

```bash
python app.py
```

### Single-Desk Demo

If `one_desk.py` is included in your checkout:

```bash
python one_desk.py
```

The single-desk launcher creates a separate runtime folder and database.

Run only one server on port 8080 at a time. To switch between setups, stop the current server with `Ctrl+C` before starting the other.

On systems where Python is available as `python3`, use that command instead.

### Open the Application

| Page | Address |
|---|---|
| Home | http://127.0.0.1:8080/ |
| Ticket kiosk | http://127.0.0.1:8080/kiosk |
| Waiting-area display | http://127.0.0.1:8080/board |
| Desk 1 display | http://127.0.0.1:8080/desk?id=1 |
| Test and support console | http://127.0.0.1:8080/admin |

For the five-desk setup, change `id=1` to `id=2`, `id=3`, `id=4`, or `id=5`.

Keep the server terminal open while using the application.

## Test Without a Camera

1. Open the kiosk and request several tickets.
2. Open the test and support console.
3. On a called desk, click **Student Arrived** before the 30-second timer expires.
4. Confirm that the desk changes to **Serving**.
5. Click **Student Left**.
6. Confirm that the next waiting ticket appears.

These buttons simulate camera events. They are not required for normal operation once a working camera integration is in use.

### Interface Labels

| Bengali label | Meaning |
|---|---|
| টোকেন নিন | Get Token |
| পরীক্ষা ও সহায়তা | Test and Support |
| শিক্ষার্থী এসেছে | Student Arrived |
| শিক্ষার্থী চলে গেছে | Student Left |
| সেবা চলছে | Serving |
| অপেক্ষমাণ টোকেন | Waiting Tickets |
| ডেস্ক চালু করুন | Unpause Desk |

If no ticket is waiting, the desk becomes idle after completion.

## Test With a Laptop Webcam

Start with one desk and one webcam.

### 1. Install Camera Dependencies

In a separate terminal, from the project folder:

```bash
python -m pip install -r requirements-camera.txt
```

A virtual environment is recommended if you want to keep these dependencies separate from other Python projects.

### 2. Download Model Weights

```bash
python -c "from ultralytics import YOLO; YOLO('yolo11n.pt')"
```

The following configuration assumes `yolo11n.pt` is available in the project folder.

### 3. Create the Camera Configuration

Create `camera-local.json` beside `camera_worker.py`:

```json
{
  "server": "http://127.0.0.1:8080",
  "desk_id": 1,
  "source": 0,
  "camera_key": "",
  "model": "yolo11n.pt",
  "tracker": "bytetrack.yaml",
  "roi": [0.1, 0.05, 0.9, 0.95],
  "target_anchor": [0.5, 0.5],
  "confidence": 0.5,
  "arrival_seconds": 1.0,
  "departure_seconds": 3.0,
  "prearrival_release_seconds": 1.0
}
```

| Setting | Purpose |
|---|---|
| `server` | Queue server address |
| `desk_id` | Desk monitored by this worker |
| `source` | Webcam index or supported camera stream URL |
| `camera_key` | Authentication key for hardware pilot mode |
| `model` | Local person-detection model weights path |
| `tracker` | Ultralytics tracker configuration; `bytetrack.yaml` is the default used for target locking |
| `roi` | Service area: `[left, top, right, bottom]`, normalized from 0 to 1 |
| `target_anchor` | Preferred point inside the ROI, normalized relative to the ROI; used as a tie-breaker when first selecting a target |
| `confidence` | Minimum person-detection confidence |
| `arrival_seconds` | Required duration of continuous presence before the selected student is marked arrived |
| `departure_seconds` | Required duration the selected student must be outside the ROI before service completes |
| `prearrival_release_seconds` | How quickly an unconfirmed passer-by lock is released before service begins |

The empty camera key is for the loopback-only demo. Hardware pilot mode requires a configured key.

Camera index `0` attempts to open the first camera; it is not guaranteed to identify the intended webcam on every computer.

### 4. Start the Server

```bash
python one_desk.py
```

### 5. Start the Camera Worker

In the second terminal:

```bash
python camera_worker.py --config camera-local.json --preview
```

A camera preview should open with a rectangle marking the monitored service area.

### 6. Test Automatic Events

1. Request several tickets from the kiosk.
2. Keep the Desk 1 display visible.
3. Position the first student inside the monitored service area.
4. Confirm the preview labels that person as `TARGET ID ...`.
5. Let one or two other people move partly into the same ROI. They may be shown as `ignored ID ...`; they must not replace the target or create an additional service event.
6. Wait for the desk to change to **Serving**.
7. Have only the locked target leave the monitored area. Even if other people remain visible inside the ROI, the departure timer is based on the locked target.
8. After the target has been outside the ROI for about three seconds, the next waiting ticket should be called and the next service target can be selected.

This is tracking, not biometric face recognition. The included `yolo11n.pt` detects people and ByteTrack keeps a temporary track ID for the active person during the service interaction. No face identity database is required.

Do not press the simulated arrival or departure buttons during this test.

Keep the browser display and camera preview visible side by side. Display acknowledgements are not sent by a hidden browser tab.

The application still shows **Demo** because receipt printing is simulated, even when the camera worker is using a real webcam.

Press `Q` in the preview window to stop the worker.

## Hardware Pilot Mode

Pilot mode enables role-based pairing keys, requires camera and display health for new assignments, and uses the network printer adapter.

### Generate Configuration

For five desks:

```bash
python app.py --init-config
```

For one desk:

```bash
python one_desk.py --init-config
```

The five-desk configuration is created at `local-config.json`. The single-desk launcher creates it at `single-desk/local-config.json`.

Edit the generated configuration:

- Set the printer's LAN address and port.
- Enable the cutter option only if supported by the printer.
- Keep the generated pairing keys private.

### Start the Pilot

Five desks:

```bash
python app.py --pilot --host 0.0.0.0 --data pilot-data
```

One desk:

```bash
python one_desk.py --pilot --host 0.0.0.0
```

Open the pages using the server computer's LAN IP address.

Pair each page with the appropriate key:

| Component | Configuration key |
|---|---|
| Kiosk | `keys.kiosk` |
| Desk displays | `keys.display` |
| Support console | `keys.admin` |
| Camera workers | `keys.camera` |

Copy `keys.camera` into each worker's `camera_key` setting.

Use one configuration and worker process per camera. Each worker must point to its assigned desk.

> This is an isolated LAN pilot setup, not an internet-ready deployment.

## Ticket and Recovery Rules

### Arrival Timer

The 30-second timer starts after the display page acknowledges the current call.

It limits arrival time only. Once service begins, the ticket does not expire after 30 seconds.

### No-show and Recall

A no-show ticket can be returned to the waiting list through the support console while its batch is still current.

Recall returns it to its original FIFO position. It does not interrupt a service already in progress.

### Batch Rollover

After 500 tickets have been issued:

- New issuance waits until all active tickets are resolved.
- The next ticket request starts a new batch at number 1.
- Completed, no-show, and cancelled tickets are treated as resolved.
- Unresolved print errors require support action.
- Tickets from older batches cannot be recalled into the new batch.

### Hold and Pause

- **Hold:** Stops automatic departure completion for the current service.
- **Resume:** Restarts that service; the camera must establish presence again.
- **Pause:** Prevents new assignments to that desk while allowing its current service to continue.

### Restart

Tickets, history, and current service assignments are stored in SQLite.

After a server restart, arrival timers wait for fresh display acknowledgement. Uncertain printing operations are not automatically reprinted.

## Printing Behavior

### Demo Mode

The kiosk displays a receipt and saves a text copy locally.

The browser print button opens a normal print dialog. It does not provide unattended thermal printing.

### Network Printer Adapter

The adapter sends ESC/POS bytes to the configured printer.

A successful network send does **not** confirm that paper physically emerged. Printer-specific feedback for paper-out, cover-open, and delivery confirmation is not implemented.

Verify the printer model and add suitable status handling before unattended deployment.

## Project Structure

| File or folder | Responsibility |
|---|---|
| `app.py` | HTTP server, API routes, scheduler, authentication, and receipt adapter |
| `queue_core.py` | Queue allocation, transactions, desk state, history, and recovery |
| `one_desk.py` | Optional single-desk launcher |
| `camera_worker.py` | Webcam detection and arrival/departure timing |
| `camera.example.json` | Example camera configuration |
| `requirements-camera.txt` | Optional camera dependencies |
| `web/` | Kiosk, displays, support interface, and styling |
| `tests/test_queue.py` | Automated queue and integration tests |
| `start-windows.bat` | Starts the default five-desk demo on Windows |

## Tests

Run from the project root:

```bash
python -m unittest discover -s tests -v
```

The initial core package passed 25 automated tests covering:

- Ticket allocation and concurrent requests.
- Duplicate request and event handling.
- Arrival deadlines and no-show behavior.
- Batch rollover.
- Restart recovery.
- Support actions.
- Presence timing logic.
- HTTP authentication.
- Printer bytes sent to a local test TCP receiver.

These tests do not establish real camera accuracy or physical printing reliability. They also do not validate every later launcher change.

## Troubleshooting

| Problem | What to check |
|---|---|
| `python` is not recognized | Install Python or try `py` on Windows |
| `No module named ultralytics` | Install camera requirements with the same Python interpreter |
| Model file not found | Check that `model` points to an existing `.pt` file |
| Camera index out of range | Test Windows Camera, permissions, device availability, and camera selection |
| Could not enumerate video devices | Check the camera switch, Windows camera access, and driver/device detection |
| Camera is already in use | Close other applications using it before starting the worker |
| Next ticket does not appear | Check waiting tickets, desk state, Hold/Pause, and whether arrival was registered |
| Arrival timer does not start | Keep the desk page visible; in pilot mode, check pairing and camera health |
| Connection error | Confirm the server is running at the configured address |
| Port 8080 is already in use | Stop the previous queue server before starting another |
| Camera works but events do not trigger | Check the monitored area, lighting, person count, and continuous detection |

## Current Limitations

- The interface primarily uses Bengali.
- Person detection does not verify a student's identity or ticket ownership.
- Presence is determined from person detections inside a configured area.
- The camera cannot determine whether an accounts transaction is actually complete.
- Temporary departures may require Hold.
- Crowding, occlusion, poor lighting, and camera delays can affect detection.
- Camera disconnects must not be interpreted as departures.
- Physical camera and printer integration require supervised testing.
- Direct GPIO and proprietary ticket-dispenser drivers are not included.
- Pairing keys are shared by role, not individually assigned to each device.
- The standard-library HTTP server is intended for local prototyping.

Before institutional deployment, review the production server, TLS, authentication, monitoring, device health, backups, and hardware recovery behavior.

## Data and Git Hygiene

Keep runtime data, credentials, downloaded weights, and generated files out of Git:

```gitignore
data/
pilot-data/
single-desk/
local-config.json
camera-local.json
__pycache__/
*.pyc
*.pt
.venv/
```

Commit the source code, `one_desk.py`, example configurations, tests, and documentation.

Use one server process per database and keep SQLite on a local disk.

For a simple backup, stop the server before copying its data folder. For live backups, use SQLite's online backup API rather than copying only the database file.

## References

- [SQLite transactions](https://www.sqlite.org/lang_transaction.html)
- [Ultralytics YOLO11](https://docs.ultralytics.com/models/yolo11/)
- [Python HTTP server documentation](https://docs.python.org/3/library/http.server.html)

Third-party libraries and model weights have their own license terms. Review those terms before redistribution or deployment.