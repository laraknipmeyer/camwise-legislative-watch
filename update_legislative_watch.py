import hashlib
import json
import re
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.parse import urljoin, urlparse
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
    r"\bBDR\s+\d+[A-Z]?\s*-\s*\d+\b|"
    r"\b(?:AB|SB)\s*\d+\b|"
    r"\b(?:Assembly|Senate)\s+Bill\s+(?:No\.?\s*)?\d+\b|"
    r"\bR\d{3}-\d{2}\b",
    re.I
)

DOCUMENT = re.compile(
    r"regulation|legislation|recommendation|"
    r"proposed|workshop|hearing|report|"
    r"agenda|minutes|adopted|amendment",
    re.I
)

EXCLUDE = re.compile(
    r"state holidays|privacy policy|"
    r"accessibility|contact us|"
    r"employment opportunities|"
    r"site map|website disclaimer|"
    r"commission meetings\s*&\s*agendas",
    re.I
)

OFFICIAL_HOSTS = {
    "leg.state.nv.us",
    "www.leg.state.nv.us",
    "red.nv.gov",
    "www.red.nv.gov"
}


class PageParser(HTMLParser):

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.links = []
        self.rows = []
        self.row = None
        self.skip = 0
        self.href = None
        self.anchor = []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript"):
            self.skip += 1

        if self.skip:
            return

        if tag == "tr":
            self.row = []

        if tag in ("tr", "p", "li", "div", "br"):
            self.parts.append("\n")

        if tag in ("td", "th"):
            self.parts.append(" ")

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

        if tag == "tr":
            if self.row:
                self.rows.append(" ".join(self.row))
            self.row = None

        if tag in ("tr", "p", "li", "div"):
            self.parts.append("\n")

    def handle_data(self, data):
        if self.skip:
            return

        self.parts.append(data)

        if self.row is not None:
            self.row.append(data)

        if self.href is not None:
            self.anchor.append(data)


def normalize(text):
    return " ".join(text.split())


def fingerprint(text):
    return hashlib.sha256(
        text.encode("utf-8")
    ).hexdigest()


def official_url(url):
    parsed = urlparse(url)

    return (
        parsed.scheme == "https"
        and parsed.hostname in OFFICIAL_HOSTS
    )


def fetch_page(url):
    request = Request(
        url,
        headers={
            "User-Agent":
                "CAMwise Legislative Watch/3.0"
        }
    )

    with urlopen(request, timeout=30) as response:
        final_url = response.geturl()

        if not official_url(final_url):
            raise ValueError(
                "Unexpected nonofficial redirect"
            )

        html = response.read().decode(
            "utf-8",
            errors="replace"
        )

    parser = PageParser()
    parser.feed(html)

    return parser, final_url


def classify_candidate(identifier):
    identifier = identifier.upper()

    if identifier.startswith("BDR"):
        return "Bill Draft Request"

    if identifier.startswith("R"):
        return "Regulation"

    return "Bill"


def check_source(name, url):
    result = {
        "name": name,
        "url": url,
        "status": "unverified",
        "fingerprint": None,
        "matches": [],
        "candidates": [],
        "documents": []
    }

    try:
        parser, final_url = fetch_page(url)

        lines = [
            normalize(line)
            for line in "".join(
                parser.parts
            ).splitlines()
            if normalize(line)
        ]

        text = "\n".join(lines)

        if len(text.strip()) < 100:
            result["status"] = "retrieval_incomplete"
            result["warning"] = (
                "Insufficient extracted content. "
                "Manual review may be required."
            )
            return result

        result["status"] = "retrieved"
        result["fingerprint"] = fingerprint(text)

        seen = set()

        if name.startswith("Nevada"):

            rows = [
                normalize(row)
                for row in parser.rows
                if normalize(row)
            ]

            blocks = rows + lines

            for candidate in blocks:

                if not KEYWORDS.search(candidate):
                    continue

                if EXCLUDE.search(candidate):
                    continue

                identifiers = IDENTIFIER.findall(
                    candidate
                )

                if not identifiers:
                    continue

                if len(candidate) > 1200:
                    continue

                for identifier in identifiers:

                    identifier = normalize(
                        identifier
                    ).upper()

                    key = re.sub(
                        r"\s+", "", identifier
                    )

                    if key in seen:
                        continue

                    seen.add(key)

                    result["matches"].append(
                        candidate
                    )

                    result["candidates"].append({
                        "identifier": identifier,
                        "category":
                            classify_candidate(
                                identifier
                            ),
                        "description": candidate,
                        "source": final_url,
                        "status":
                            "Detected - requires review"
                    })

            if not IDENTIFIER.search(text):
                result["status"] = (
                    "coverage_unverified"
                )

                result["warning"] = (
                    "No legislative identifiers "
                    "extracted. This does not establish "
                    "that no developments exist."
                )

        else:

            for href, label in parser.links:

                label = normalize(label)
                absolute = urljoin(final_url, href)

                if not official_url(absolute):
                    continue

                if EXCLUDE.search(label):
                    continue

                if EXCLUDE.search(absolute):
                    continue

                path = urlparse(
                    absolute
                ).path.lower()

                is_pdf = path.endswith(".pdf")

                has_identifier = bool(
                    IDENTIFIER.search(
                        label + " " + absolute
                    )
                )

                relevant_document = (
                    is_pdf
                    and (
                        DOCUMENT.search(label)
                        or KEYWORDS.search(label)
                        or DOCUMENT.search(path)
                    )
                )

                if not (
                    has_identifier
                    or relevant_document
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
        "version": "3.0",
        "sources": []
    }

    for name, url in SOURCES.items():

        result = check_source(name, url)

        report["sources"].append(result)

        print(
            f"{name}: {result['status']} | "
            f"{len(result['matches'])} "
            f"legislative candidates | "
            f"{len(result['documents'])} "
            f"document links"
        )

        for candidate in result["candidates"]:
            print(
                "CANDIDATE: "
                + candidate["identifier"]
                + " | "
                + candidate["description"]
            )

        for document in result["documents"]:
            print(
                "DOCUMENT: "
                + document["title"]
                + " | "
                + document["url"]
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

