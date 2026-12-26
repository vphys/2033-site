#!/usr/bin/env python3
"""Lightweight local review gallery for generated 4K world textures.

Usage:
    python3 world/page.py [--host 127.0.0.1] [--port 8035]
"""
import argparse
import html
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import sys

WORLD_DIR = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.environ.get("METRO_WORLD_OUT", os.path.join(WORLD_DIR, "out"))
if WORLD_DIR not in sys.path:
    sys.path.insert(0, WORLD_DIR)

import recipes


class GalleryHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, body, content_type):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache" if content_type.startswith("text") else "max-age=86400")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parts = self.path.split("?")[0].strip("/").split("/")
        names = list(recipes.T)
        if parts == [""]:
            rows = []
            finished = 0
            for n in names:
                d = os.path.join(OUT_DIR, n)
                info_p = os.path.join(d, "info.json")
                info = json.load(open(info_p, "r", encoding="utf-8")) if os.path.isfile(info_p) else None
                finished += info is not None
                prev_p = os.path.join(d, "preview.jpg")
                if os.path.isfile(prev_p):
                    t = int(os.path.getmtime(prev_p))
                    links = (
                        " ".join(f'<a href="/{n}/{f}.png">{f}</a>' for f in ("BaseColor", "Normal", "ORM", "Height"))
                        if info
                        else "preview only, 4K files not written yet"
                    )
                    scans = html.escape(", ".join(dict.fromkeys(l["scan"] for l in recipes.T[n]["layers"])))
                    rows.append(
                        f'<p><b>{html.escape(n)}</b> {recipes.T[n]["m"]} m wide, scans: {scans} {links}</p>'
                        f'<a href="/{n}/preview.jpg?{t}"><img loading="lazy" style="max-width:100%" '
                        f'width="1520" height="2280" src="/{n}/preview.jpg?{t}"></a>'
                    )
            page = (
                "<!doctype html><meta charset=utf-8><title>World Textures Review</title>"
                "<meta name=viewport content='width=device-width'>"
                "<style>body{background:#111418;color:#e4e7ec;font-family:system-ui,sans-serif;max-width:1560px;margin:0 auto;padding:1rem}"
                "a{color:#e69f42;margin-right:.5rem}</style>"
                f"<p>{finished} of {len(names)} finished at 4K. Left: original, right: remaster (same lamp; whole tile, 1.2 m, 0.35 m).</p>"
                + "".join(rows)
            )
            return self._send(page.encode("utf-8"), "text/html; charset=utf-8")

        if (
            len(parts) == 2
            and parts[0] in recipes.T
            and parts[1] in ("preview.jpg", "BaseColor.png", "Normal.png", "ORM.png", "Height.png")
        ):
            fp = os.path.join(OUT_DIR, parts[0], parts[1])
            if os.path.isfile(fp):
                ct = "image/jpeg" if parts[1].endswith(".jpg") else "image/png"
                return self._send(open(fp, "rb").read(), ct)

        self.send_error(404)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8035)
    args = p.parse_args()
    print(f"World texture gallery serving {OUT_DIR} at http://{args.host}:{args.port}/", flush=True)
    ThreadingHTTPServer((args.host, args.port), GalleryHandler).serve_forever()


if __name__ == "__main__":
    main()
