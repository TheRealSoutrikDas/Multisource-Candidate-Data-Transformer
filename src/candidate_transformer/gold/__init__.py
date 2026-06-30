"""Gold layer: merge per-source ``SourceRecord``s into one
``CandidateProfile`` per real-world candidate.

Three concerns live here:

* :mod:`matcher` — decide which ``SourceRecord``s refer to the same
  person (match keys: email > phone > name).
* :mod:`merger`   — for each canonical field, pick a winner across
  sources and union the multi-valued ones, attaching provenance.
* :mod:`confidence` — score the resulting record.
"""

from __future__ import annotations
