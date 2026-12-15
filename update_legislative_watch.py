import hashlib
import json
import re
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.parse import urljoin
from datetime import datetime, timezone
from html.parser import HTMLParser

BASE = "https://www.leg.state.nv.us/App/NELIS/REL/84th2027"

SOURCES = {
    "Nevada Prefiled Bills": BASE + "/Bills/Prefiled",
    "Nevada Bill Draft Requests": BASE + "/Bdrs/List",
    "Nevada Legislative Reports": BASE + "/Reports",
    "NRED CIC Task Force":
        "https://www.red.nv.gov/Ombudsman/CIC-Task-Force/",
    "NRED CIC Commission":
        "https://www.red.nv.gov/administration/commission-meetings/CICCH/"
}

KEYWORDS = re.compile(
    r"common[\s-]+interest communit|"
    r"homeowners?['’]?\s+association|"
    r"community association|"
    r"condominium|"
    r"\bHOAs?\b|"
    r"\bNRS\s+116A?\b|"
    r"\bNAC\s+116A?\b|"
    r"reserve stud(?:y|ies)|"
    r"community manager",
    re.I
)

IDENTIFIER = re.compile(
    r"\bBDR\s+[\w-]+|"
    r"\b(?:AB|SB)\s*\d+\b|"
    r"\bR\d{3}-\d{2}\b",
    re.I
)

DOCUMENT = re.compile(
    r"regulation|legislation|recommendation|"
    r"proposed|workshop|hearing|report|"
    r"agenda|minutes|adopted",
    re.I
)


class PageParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.links = []
        self.skip = 0
        self.href = None
        self.anchor = []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript"):
            self.skip += 1
        if self.skip:
            return
        if tag in ("tr", "p", "li", "div", "br"):
            self.parts.append("\n")
        if tag == "a":
            self.href = dict(attrs).get("href")
            self.anchor = []

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript"):
            self.skip = max(0, self.skip - 1)
            return
        if self.skip:
            return
        if tag == "a":
            if self.href:
                self.links.append((
                    self.href,
                    " ".join(self.anchor)
                ))
            self.href = None
            self.anchor = []
        if tag in ("tr", "p", "li", "div"):
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)
            if self.href is not None:
                self.anchor.append(data)


def normalize(text):
    return " ".join(text.split())


def fingerprint(text):
    return hashlib.sha256(
        text.encode("utf-8")
    ).hexdigest()


def check_source(name, url):
    result = {
        "name": name,
        "url": url,
        "status": "unverified",
        "fingerprint": None,
        "matches": [],
        "documents": []
    }

    try:
        request = Request(
            url,
            headers={
                "User-Agent":
                    "CAMwise Legislative Watch/2.0"
            }
        )

        with urlopen(request, timeout=30) as response:
            html = response.read().decode(
                "utf-8", errors="replace"
            )
            final_url = response.geturl()

        parser = PageParser()
        parser.feed(html)

        lines = [
            normalize(line)
            for line in "".join(parser.parts).splitlines()
            if normalize(line)
        ]

        text = "\n".join(lines)

        if len(text.strip()) < 100:
            result["status"] = "retrieval_incomplete"
            result["warning"] = (
                "Insufficient extracted content. "
                "JavaScript rendering or manual review "
                "may be required."
            )
            return result

        result["status"] = "retrieved"
        result["fingerprint"] = fingerprint(text)

        seen = set()

        if name.startswith("Nevada"):
            for index, line in enumerate(lines):
                if not KEYWORDS.search(line):
                    continue

                candidate = line

                if not IDENTIFIER.search(candidate):
                    candidate = " ".join(
                        lines[max(0, index - 1):index + 2]
                    )

                if not IDENTIFIER.search(candidate):
                    continue

                if len(candidate) > 1200:
                    continue

                key = candidate.casefold()

                if key not in seen:
                    seen.add(key)
                    result["matches"].append(candidate)

            if not IDENTIFIER.search(text):
                result["status"] = "coverage_unverified"
                result["warning"] = (
                    "No legislative identifiers extracted. "
                    "Do not interpret as no developments."
                )

        else:
            for href, label in parser.links:
                label = normalize(label)
                absolute = urljoin(final_url, href)

                if not absolute.startswith("https://"):
                    continue

                if not (
                    DOCUMENT.search(label)
                    or IDENTIFIER.search(label)
                    or ".pdf" in absolute.lower()
                ):
                    continue

                if absolute in seen:
                    continue

                seen.add(absolute)

                result["documents"].append({
                    "title": label or absolute,
                    "url": absolute,
                    "status": "requires_review"
                })

        return result

    except Exception as error:
        result["status"] = "retrieval_failed"
        result["error"] = str(error)
        return result


def main():
    report = {
        "checkedAt": datetime.now(
            timezone.utc
        ).isoformat(),
        "mode": "monitoring_only",
        "sources": []
    }

    for name, url in SOURCES.items():
        result = check_source(name, url)
        report["sources"].append(result)

        print(
            f"{name}: {result['status']} | "
            f"{len(result['matches'])} legislative candidates | "
            f"{len(result['documents'])} document links"
        )

        if result.get("warning"):
            print(result["warning"])

        if result.get("error"):
            print(result["error"])

    Path("monitoring-report.json").write_text(
        json.dumps(
            report,
            indent=2,
            ensure_ascii=False
        ),
        encoding="utf-8"
    )

    print("Monitoring report generated.")
    print("Public legislative feed left unchanged.")


if __name__ == "__main__":
    main()
