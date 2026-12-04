"""Third, independent blind review of the S1 FINAL labels (qqq-x-10y-s1-blind3-v1), stratified by the MODEL's class so
that bearish posts the model missed (labelled bullish, neutral, irrelevant or failure) can be counted.

Design, fixed before any sheet is filled:
  population  every S1 FINAL labelled post (s1_labels.jsonl) with non-empty author text on the fetched S1 pages, minus
              the exclusion set: every post already shown to a person or used to tune a rule (first blind pack, holdout2,
              dev125 pairs, the bare-probe blind key, case examples, ML review samples, the whole week 2026-11-16 that was
              hand-checked while the noise filter was set), and every post whose noise-filter-v1 template skeleton (4+ words)
              equals the skeleton of an excluded post.
  strata      the model's label class h in {bullish, bearish, neutral, irrelevant, failure} (failure = both
              EVIDENCE_NOT_IN_TEXT and JSON_INVALID).
  draw        simple random sampling without replacement inside each stratum: the n_h posts first in sha256(SEED + post_id)
              order. Inclusion probability pi_h = n_h / N_h exactly; weight N_h / n_h.
  estimators  (estimate) with the adjudicated human label y (bearish or not; cannot_tell is not bearish):
                bearish prevalence     sum_h N_h p_h / N
                recall                 N_b p_b / sum_h N_h p_h            (p_h = share of human-bearish in stratum h)
                precision              p_b                                 (model-bearish stratum only)
              intervals: stratified bootstrap (resample inside each stratum, 4000 draws, seed fixed), percentile 95 %.
              Raw counts per stratum are always reported next to the weighted figures.
Reviewer sheets carry only a blind id and the text; model class, stratum, author, date and counts stay in the key."""
from __future__ import annotations

import hashlib
import math
import random
import re

SEED = "qqq-x-10y-s1-blind3-v1|"
STRATA = ("bullish", "bearish", "neutral", "irrelevant", "failure")
_CASH = re.compile(r"(?<![\w$])\$[A-Za-z]{1,6}(?:\.[A-Za-z]{1,2})?\b")
_TAG = re.compile(r"(?<!\w)#\w+")
_URL = re.compile(r"https?://\S+")
_MENTION = re.compile(r"(?<!\w)@\w+")


def _h(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def skeleton(text: str) -> str:
    """noise-filter-v1 template skeleton (same definition as scripts/x_stance_v1/post_filter.py and holdout2.py)."""
    t = _URL.sub(" ", text or ""); t = _CASH.sub(" ", t); t = _TAG.sub(" ", t); t = _MENTION.sub(" ", t)
    t = re.sub(r"[\d.,:%+\-$]+", " ", t)
    t = re.sub(r"[^\w\s]", " ", t.lower())
    return " ".join(t.split())


def template(text: str) -> str | None:
    sk = skeleton(text)
    return sk if len(sk.split()) >= 4 else None


def population(posts: dict, excluded_ids: set, excluded_texts: list) -> tuple[dict, dict]:
    """posts: {post_id: dict(text, model_class)}. Returns ({stratum: [post_id]}, exclusion counts)."""
    bad_tpl = {t for t in (template(x) for x in excluded_texts) if t}
    pool = {h: [] for h in STRATA}
    why = {"excluded_id": 0, "template_of_excluded": 0, "empty_text": 0, "class_outside_strata": 0}
    for pid, p in posts.items():
        if pid in excluded_ids:
            why["excluded_id"] += 1; continue
        if not (p["text"] or "").strip():
            why["empty_text"] += 1; continue
        tp = template(p["text"])
        if tp and tp in bad_tpl:
            why["template_of_excluded"] += 1; continue
        if p["model_class"] not in pool:
            why["class_outside_strata"] += 1; continue
        pool[p["model_class"]].append(pid)
    return pool, why


def draw(pool: dict, n: dict) -> tuple[list[dict], list[dict]]:
    """SRSWOR by hash order inside each stratum. Returns (drawn rows with blind ids, design rows)."""
    drawn, design = [], []
    for h in STRATA:
        c = sorted(pool[h], key=lambda pid: _h(SEED + pid))
        take = c[:n[h]]
        N = len(c)
        design.append(dict(stratum=h, N=N, n_planned=n[h], n=len(take), shortfall=n[h] - len(take),
                           inclusion_probability=len(take) / N if N else None, weight=N / len(take) if take else None))
        drawn += [dict(post_id=pid, stratum=h, inclusion_probability=len(take) / N) for pid in take]
    drawn.sort(key=lambda r: _h(SEED + "sheet|" + r["post_id"]))
    for i, r in enumerate(drawn, 1):
        r["blind_id"] = f"C{i:04d}"
    return drawn, design


def estimate(design: list[dict], y: dict, draws: int = 4000, seed: int = 20261205) -> dict:
    """design: rows with stratum and N; y: {stratum: [0/1 human-bearish for each reviewed post]}. Weighted prevalence,
    recall and precision with stratified-bootstrap 95 % intervals, plus raw counts per stratum."""
    N = {d["stratum"]: d["N"] for d in design}

    def point(ys):
        p = {h: (sum(ys[h]) / len(ys[h]) if ys.get(h) else None) for h in STRATA}
        if any(p[h] is None for h in STRATA):
            return None
        tot = sum(N[h] * p[h] for h in STRATA)
        return dict(prevalence=tot / sum(N.values()), recall=(N["bearish"] * p["bearish"] / tot) if tot else None,
                    precision=p["bearish"], missed_bearish_posts=tot - N["bearish"] * p["bearish"])

    est = point(y)
    rng = random.Random(seed); boots = []
    for _ in range(draws):
        b = {h: [rng.choice(y[h]) for _ in y[h]] for h in STRATA if y.get(h)}
        r = point(b)
        if r:
            boots.append(r)
    ci = {}
    for k in ("prevalence", "recall", "precision", "missed_bearish_posts"):
        v = sorted(x[k] for x in boots if x[k] is not None)
        ci[k] = [v[int(0.025 * len(v))], v[int(0.975 * len(v)) - 1]] if len(v) > 100 else None
    raw = [dict(stratum=h, N=N[h], reviewed=len(y.get(h, [])), human_bearish=sum(y.get(h, []))) for h in STRATA]
    return dict(estimate=est, ci95=ci, raw=raw, draws=draws, seed=seed)


def planned_halfwidths(N: dict, n: dict, prior: dict, usable: float = 1.0) -> dict:
    """Normal-approximation 95 % half-widths of recall and precision for allocation n under prior p_h (delta method,
    finite-population correction). usable = share of drawn rows expected to come back with a human label."""
    var = {}
    for h in STRATA:
        m = max(1.0, n[h] * usable)
        fpc = max(0.0, 1 - m / N[h]) if N[h] else 0.0
        var[h] = prior[h] * (1 - prior[h]) / m * fpc
    A = N["bearish"] * prior["bearish"]
    B = sum(N[h] * prior[h] for h in STRATA if h != "bearish")
    vA = N["bearish"] ** 2 * var["bearish"]
    vB = sum(N[h] ** 2 * var[h] for h in STRATA if h != "bearish")
    rec = A / (A + B)
    v_rec = (B ** 2 * vA + A ** 2 * vB) / (A + B) ** 4
    return dict(recall=rec, recall_halfwidth=1.96 * math.sqrt(v_rec), precision=prior["bearish"],
                precision_halfwidth=1.96 * math.sqrt(var["bearish"]), total=sum(n.values()))
