"""Noise filter for the QQQ bearish panel (noise-filter-v1, 2026-11-30), from the reviewer's notes on the S1 blind pack:
promotional templates repeated across days or accounts, one short line followed by a pile of tickers, a few words and a
link, and promotional wording. Long analysis (40+ words once links, tickers, tags, mentions and numbers are dropped) is
counted apart. A filtered post is kept in the data and its label is kept; it is only left out of the author votes.
How the rules were checked against the S1 data and the reviewer's labels is recorded privately, not in this tree."""
import re
from collections import defaultdict

VERSION = "noise-filter-v1"
LONG_WORDS = 40

CASH = re.compile(r"(?<![\w$])\$[A-Za-z]{1,6}(?:\.[A-Za-z]{1,2})?\b")
TAG = re.compile(r"(?<!\w)#\w+")
URL = re.compile(r"https?://\S+")
MENTION = re.compile(r"(?<!\w)@\w+")
PROMO = re.compile(r"free trial|start your .{0,20}trial|claim (your|now)|airdrop|giveaway|join (us|our|now|my|the)\b|discord|telegram|whatsapp|"
                   r"sign ?up|subscribe|link in bio|\bdm (me|us)\b|member(s)? (earned|made|banked)|% off|promo code|use code|"
                   r"free (stock|stocks|app|signals?|alerts?|access|chatroom)|signals? group|vip|premium (alerts|signals|group)|newsletter|"
                   r"download (the|our) app|limited (time|spots)|don'?t miss|act now|click (here|the link)|👉|⏬", re.I)


def skeleton(text: str) -> str:
    """The words left when links, tickers, tags, mentions, numbers and punctuation are dropped: a post's template."""
    t = URL.sub(" ", text or ""); t = CASH.sub(" ", t); t = TAG.sub(" ", t); t = MENTION.sub(" ", t)
    t = re.sub(r"[\d.,:%+\-$]+", " ", t)
    t = re.sub(r"[^\w\s]", " ", t.lower())
    return " ".join(t.split())


def features(text: str) -> dict:
    sk = skeleton(text)
    return dict(skeleton=sk, words=len(sk.split()), cashtags=len(CASH.findall(text or "")), links=len(URL.findall(text or "")),
                promo=bool(PROMO.search(text or "")))


def flag(posts: dict) -> dict:
    """posts: {post_id: (text, author, day)} -> {post_id: dict(reasons=[...], long=bool, words=int)}.
    A template (4+ skeleton words) seen on 3+ days or from 3+ accounts in this set is a repeated template."""
    feat = {pid: features(text) for pid, (text, _, _) in posts.items()}
    days, authors = defaultdict(set), defaultdict(set)
    for pid, (_, author, day) in posts.items():
        f = feat[pid]
        if f["words"] >= 4:
            days[f["skeleton"]].add(day); authors[f["skeleton"]].add(author)
    out = {}
    for pid, f in feat.items():
        why = []
        if f["words"] >= 4 and (len(days[f["skeleton"]]) >= 3 or len(authors[f["skeleton"]]) >= 3):
            why.append("REPEATED_TEMPLATE")
        if f["cashtags"] >= 4 and f["words"] <= 12:
            why.append("TICKER_PILE")
        if f["links"] >= 1 and f["words"] <= 8:
            why.append("LINK_LINE")
        if f["promo"]:
            why.append("PROMO_WORDING")
        out[pid] = dict(reasons=why, long=f["words"] >= LONG_WORDS and not why, words=f["words"])
    return out
