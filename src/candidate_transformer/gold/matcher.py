"""Candidate matcher.

Groups ``SourceRecord``s into clusters that refer to the same
real-world person. Matching is conservative — when in doubt, prefer
*not* merging (two profiles) over wrongly merging (one polluted
profile), because the assignment says "wrong-but-confident is worse
than honestly-empty".

Match keys, in priority order:
1. Shared email (after lowercasing).
2. Shared normalized phone (E.164).
3. GitHub login (if two sources both reference the same GitHub URL).
4. Exact full_name match *and* at least one shared link.

If none match, the record becomes its own singleton cluster.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from typing import Iterable

from ..silver import SourceRecord
from ..bronze.github_source import parse_github_login

log = logging.getLogger(__name__)


def _name_key(name: str | None) -> str | None:
    if not name:
        return None
    return "".join(c.lower() for c in name if c.isalnum())


def cluster_records(records: Iterable[SourceRecord]) -> list[list[SourceRecord]]:
    """Cluster ``SourceRecord``s into groups that refer to the same
    person. Uses union-find over (email, phone, github_login, name+link)
    match keys.

    Returns a list of clusters; each cluster has at least one record.
    """
    records = list(records)
    if not records:
        return []

    parent = list(range(len(records)))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    # Build inverted indices: key → list of record indices.
    by_email: dict[str, list[int]] = defaultdict(list)
    by_phone: dict[str, list[int]] = defaultdict(list)
    by_github_login: dict[str, list[int]] = defaultdict(list)
    by_name_link: dict[str, list[int]] = defaultdict(list)

    for i, rec in enumerate(records):
        for email in rec.emails:
            by_email[email].append(i)
        for phone in rec.phones:
            by_phone[phone].append(i)
        if rec.links.github:
            login = parse_github_login(rec.links.github)
            if login:
                by_github_login[login.lower()].append(i)
        if rec.full_name and (rec.links.linkedin or rec.links.github or rec.links.portfolio):
            key = (_name_key(rec.full_name) or "", rec.links.linkedin or rec.links.github or rec.links.portfolio or "")
            by_name_link[key].append(i)

    for indices in by_email.values():
        for j in indices[1:]:
            union(indices[0], j)
    for indices in by_phone.values():
        for j in indices[1:]:
            union(indices[0], j)
    for indices in by_github_login.values():
        for j in indices[1:]:
            union(indices[0], j)
    for indices in by_name_link.values():
        for j in indices[1:]:
            union(indices[0], j)

    clusters: dict[int, list[SourceRecord]] = defaultdict(list)
    for i, rec in enumerate(records):
        clusters[find(i)].append(rec)

    return list(clusters.values())
