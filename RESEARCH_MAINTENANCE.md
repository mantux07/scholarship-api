# Research catalog maintenance

Research search uses the reviewed entries in `add_reviewed_programs`, not the
older catalog methods. Entries need an explicit cycle deadline, a review date
within 180 days, and a recent link status. Unknown or unavailable links are
excluded. A restricted response means the automated checker could not confirm
reachability; the result directs the student to the official page instead.

Run from the repository root:

```bash
python3 scripts/check_research_links.py
python3 scripts/check_research_links.py --write
```

The weekly GitHub Actions check reports unavailable pages. It does not change
production or verify application eligibility. Review each official page for
the current cycle, deadline, restrictions and compensation before updating the
catalog and its review date. The second command updates the link snapshot;
review the diff and commit it through the dev-to-main workflow. Link checks
expire after 60 days and editorial reviews after 180 days, so an unattended
catalog will eventually stop showing results. A successful HTTP response does
not establish that applications are open.
