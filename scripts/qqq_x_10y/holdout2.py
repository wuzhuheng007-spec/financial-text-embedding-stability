"""Second blind holdout for the S1 English posts (qqq-x-10y-s1-holdout2-v1), drawn before any model label or return
is read for it.

Why: the first pack's 67 rows without feedback were shown to reviewer 1 in the same workbook and have no independent
label, so they cannot be certified unseen. This pack is drawn fresh from the collected S1 posts with isolation:
  * no author of any post in the first pack (192 rows), and at most one post per author;
  * no post whose template (noise-filter-v1 skeleton: links, tickers, tags, mentions, numbers, punctuation dropped;
    4+ words) equals the template of a first-pack post, and at most one post per template;
  * the same strata as the first pack (era x market phase x engagement), a fixed number per stratum, picked by hash
    order with a new seed.
Inclusion probability is recorded per stratum: drawn / eligible units, where a unit is the hash-first post of each
author after template isolation. Only post ids, strata, text for the private sheets and probabilities are written."""
from __future__ import annotations

import hashlib
import re
from collections import defaultdict

SEED = "qqq-x-10y-s1-holdout2-v1|"
PER_STRATUM = 8
_CASH = re.compile(r"(?<![\w$])\$[A-Za-z]{1,6}(?:\.[A-Za-z]{1,2})?\b")
_TAG = re.compile(r"(?<!\w)#\w+")
_URL = re.compile(r"https?://\S+")
_MENTION = re.compile(r"(?<!\w)@\w+")


def skeleton(text: str) -> str:
    """noise-filter-v1 template skeleton (same definition as scripts/x_stance_v1/post_filter.py)."""
    t = _URL.sub(" ", text or ""); t = _CASH.sub(" ", t); t = _TAG.sub(" ", t); t = _MENTION.sub(" ", t)
    t = re.sub(r"[\d.,:%+\-$]+", " ", t)
    t = re.sub(r"[^\w\s]", " ", t.lower())
    return " ".join(t.split())


def _h(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def draw(pool: dict, first_pack: list[dict], per: int = PER_STRATUM) -> tuple[list[dict], list[dict]]:
    """pool: {(era, phase, engagement): [dict(post_id, author, text, signal_day)]}; first_pack: [dict(post_id, author, text)].
    Returns (drawn rows, per-stratum design rows)."""
    bad_authors = {p["author"] for p in first_pack if p["author"]}
    bad_ids = {p["post_id"] for p in first_pack}
    bad_tpl = {sk for sk in (skeleton(p["text"]) for p in first_pack) if len(sk.split()) >= 4}
    used_authors, used_tpl, drawn, design = set(), set(), [], []
    for stratum in sorted(pool):
        units, seen_a = [], set()
        for p in sorted(pool[stratum], key=lambda p: _h(SEED + p["post_id"])):
            sk = skeleton(p["text"]); tpl = sk if len(sk.split()) >= 4 else None
            if (p["post_id"] in bad_ids or not p["author"] or p["author"] in bad_authors
                    or (tpl and tpl in bad_tpl) or p["author"] in seen_a):
                continue
            seen_a.add(p["author"]); units.append((p, tpl))
        take = []
        for p, tpl in units:                          # global isolation across strata as well
            if len(take) == per:
                break
            if p["author"] in used_authors or (tpl and tpl in used_tpl):
                continue
            take.append(p); used_authors.add(p["author"])
            if tpl:
                used_tpl.add(tpl)
        prob = len(take) / len(units) if units else None
        design.append(dict(era=stratum[0], phase=stratum[1], engagement=stratum[2], pool_posts=len(pool[stratum]),
                           eligible_units=len(units), planned=per, drawn=len(take), shortfall=per - len(take),
                           inclusion_probability=prob))
        drawn += [dict(p, era=stratum[0], phase=stratum[1], engagement=stratum[2], inclusion_probability=prob) for p in take]
    drawn.sort(key=lambda r: _h(SEED + "sheet|" + r["post_id"]))
    for n, r in enumerate(drawn, 1):
        r["blind_id"] = f"H{n:04d}"
    return drawn, design
