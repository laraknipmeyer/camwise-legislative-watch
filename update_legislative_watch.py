import hashlib
import json
import re
from pathlib import Path
from urllib.request import Request, urlopen
from datetime import datetime, timezone
from html.parser import HTMLParser

SOURCES = {
    "Nevada Prefiled Bills":
        "https://www.leg.state.nv.us/App/NELIS/REL/84th2027/Bills/Prefiled",
    "Nevada Bill Draft Requests":
        "https://www.leg.state.nv.us/App/NELIS/REL/84th2027/Bdrs/List",
    "Nevada Legislative Reports":
        "https://www.leg.state.nv.us/App/NELIS/REL/84th2027/Reports",
    "NRED CIC Task Force":
        "https://www.red.nv.gov/Ombudsman/CIC-Task-Force/",
    "NRED CIC Commission":
        "https://www.red.nv.gov/administration/commission-meetings/CICCH/"
}

KEYWORDS = re.compile(
    r"common.interest communit|homeowners.association|"
    r"homeowner.association|community association|"
    r"condominium|NRS\s*116|NAC\s*116|"
    r"reserve stud|ombudsman|\bHOA\b",
    re.IGNORECASE
)

class PageParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.hidden += 1

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.hidden = max(0, self.hidden - 1)

    def handle_data(self, data):
        if not self.hidden and data.strip():
            self.parts.append(" ".join(data.split()))

def retrieve(url):
    request = Request(
        url,
        headers={"User-Agent": "CAMwise-Legislative-Watch/1.0"}
    )
    with urlopen(request, timeout=45) as response:
        html = response.read().decode("utf-8", errors="replace")

    parser = PageParser()
    parser.feed(html)
    return parser.parts

def main():
    feed = json.loads(
        Path("legislative-watch.json").read_text(encoding="utf-8")
    )
    if not isinstance(feed.get("items"), list):
        raise ValueError("Invalid CAMwise data feed")

    report = {
        "checkedAt": datetime.now(timezone.utc).isoformat(),
        "sources": []
    }

    failures = 0

    for name, url in SOURCES.items():
        try:
            parts = retrieve(url)
            if len(" ".join(parts)) < 500:
                raise ValueError("Insufficient source content")

            matches = sorted(set(
                part for part in parts
                if KEYWORDS.search(part)
            ))

            fingerprint = hashlib.sha256(
                "\n".join(matches).encode("utf-8")
            ).hexdigest()

            report["sources"].append({
                "name": name,
                "url": url,
                "status": "retrieved",
                "fingerprint": fingerprint,
                "matches": matches
            })

            print(f"{name}: {len(matches)} potential matches")

        except Exception as error:
            failures += 1
            report["sources"].append({
                "name": name,
                "url": url,
                "status": "error",
                "error": str(error)
            })
            print(f"{name}: ERROR - {error}")

    Path("monitoring-report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False),
        encoding="utf-8"
    )

    print("Monitoring report generated.")
    print("Public legislative feed left unchanged.")

    if failures:
        raise SystemExit(1)

if __name__ == "__main__":
    main()
