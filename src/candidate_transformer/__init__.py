"""Multi-Source Candidate Data Transformer.

A medallion-architecture pipeline that ingests candidate data from
heterogeneous sources (Recruiter CSV, GitHub profile, Resume files),
normalizes it, merges it into one canonical profile per candidate with
provenance + confidence, and projects it through a runtime config.
"""

__version__ = "1.0.0"
