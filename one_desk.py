from pathlib import Path
import sys

import app as server
from queue_core import Queue


PROJECT = Path(__file__).resolve().parent
SINGLE_DESK = PROJECT / "single-desk"


class OneDeskQueue(Queue):
    def __init__(self, path, *args, **kwargs):
        super().__init__(path, *args, **kwargs)

        with self.tx() as db:
            busy = db.execute(
                """
                SELECT COUNT(*) FROM desks
                WHERE id > 1 AND ticket_id IS NOT NULL
                """
            ).fetchone()[0]

            if busy:
                raise RuntimeError(
                    "Other desks have active tickets. "
                    "Use the separate single-desk database."
                )

            db.execute("DELETE FROM desks WHERE id > 1")


def prepare_single_desk():
    web = SINGLE_DESK / "web"
    web.mkdir(parents=True, exist_ok=True)

    for filename in ("index.html", "app.js", "style.css"):
        content = (PROJECT / "web" / filename).read_text(
            encoding="utf-8"
        )

        if filename == "index.html":
            content = content.replace("5 desks", "1 desk")
            content = content.replace(
                "<title>Accounts Queue</title>",
                "<title>Accounts Queue — One Desk</title>",
            )

        elif filename == "app.js":
            content = content.replace(
                "[1,2,3,4,5]", "[1]"
            )
            content = content.replace(
                "deskId<=5", "deskId<=1"
            )
            content = content.replace(
                "ডেস্ক নম্বর 1–5 হতে হবে।",
                "শুধু ডেস্ক 1 ব্যবহার করুন।",
            )
            content = content.replace(
                "pair.hidden=!s.demo;",
                "pair.hidden=true;",
            )
            content = content.replace("পাঁচ", "এক")

        elif filename == "style.css":
            content += """
.desks {
    grid-template-columns: minmax(0, 1fr);
    max-width: 700px;
    margin: 26px auto;
}
"""

        (web / filename).write_text(
            content, encoding="utf-8"
        )


if __name__ == "__main__":
    if any(
        arg == "--data" or arg.startswith("--data=")
        for arg in sys.argv[1:]
    ):
        raise SystemExit(
            "This launcher uses single-desk/data automatically. "
            "Please omit --data."
        )

    prepare_single_desk()
    server.Queue = OneDeskQueue
    server.ROOT = SINGLE_DESK
    server.main()