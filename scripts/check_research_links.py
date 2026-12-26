"""Check the fixed, reviewed research program pages. Run from the project root."""

import argparse
import json
import sys
from datetime import date
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "api"))
from research_opportunity_agent import ResearchOpportunityAgent


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true", help="Update the checked-in link status snapshot")
    args = parser.parse_args()
    agent = ResearchOpportunityAgent({})
    agent.add_reviewed_programs()
    failed = False
    statuses = {}
    for opportunity in agent.opportunities:
        url = opportunity.application_url
        try:
            response = requests.get(url, timeout=15, stream=True)
            try:
                if response.status_code in (401, 403, 429):
                    status = "restricted"
                elif 200 <= response.status_code < 300:
                    status = "reachable"
                else:
                    status = "unavailable"
            finally:
                response.close()
        except requests.RequestException as exc:
            status = "unavailable"
            print(f"Request failed for {opportunity.name}: {exc}")
        statuses[url] = status
        failed |= status == "unavailable"
        print(f"{status.upper()} {opportunity.name}: {url}")
    if args.write:
        path = Path(__file__).resolve().parents[1] / "api" / "research_link_status.json"
        path.write_text(json.dumps({"checked_on": date.today().isoformat(), "links": statuses}, indent=2) + "\n")
    print("Reachability does not confirm an open application; review the official cycle manually.")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
