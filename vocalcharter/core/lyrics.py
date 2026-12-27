"""LRC parsing and LRCLIB candidate ranking."""
from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass
from difflib import SequenceMatcher

import requests

from .model import Line, Metadata

STAMP = r"(\d{1,4}):([0-5]?\d(?:[.:]\d{1,3})?)"
LINE_STAMP = re.compile(r"\[" + STAMP + r"\]")
WORD_STAMP = re.compile(r"<" + STAMP + r">")


def _seconds(match: re.Match) -> float:
    return int(match[1]) * 60 + float(match[2].replace(":", "."))


def parse_lrc(source: str) -> list[Line]:
    """Parse repeated timestamps, file offsets, enhanced chunks and plain text."""
    offset = re.search(r"(?im)^\s*\[offset:\s*([+-]?\d+)\s*\]", source)
    shift = -int(offset[1]) / 1000 if offset else 0
    lines = []
    for raw in source.lstrip("\ufeff").splitlines():
        raw = raw.strip()
        if not raw or re.fullmatch(r"\[[a-zA-Z][\w -]*:.*\]", raw):
            continue
        stamps = []
        while match := LINE_STAMP.match(raw):
            stamps.append(_seconds(match))
            raw = raw[match.end():].lstrip()
        marks = list(WORD_STAMP.finditer(raw))
        text = WORD_STAMP.sub("", raw).strip()
        if not stamps:
            lines.append(Line(text))
            continue
        for start in stamps:
            delta = start - stamps[0] + shift
            chunks = []
            if marks and raw[:marks[0].start()].strip():
                chunks.append((max(0., start + shift), raw[:marks[0].start()]))
            for i, mark in enumerate(marks):
                end = marks[i + 1].start() if i + 1 < len(marks) else len(raw)
                chunks.append((max(0., _seconds(mark) + delta), raw[mark.end():end]))
            if any(a[0] > b[0] for a, b in zip(chunks, chunks[1:])):
                raise ValueError("Enhanced timestamps run backwards within a lyric line.")
            lines.append(Line(text, max(0., start + shift), tuple(chunks)))
    if not any(line.text for line in lines):
        raise ValueError("Enter at least one line of lyrics.")
    if all(line.start is not None for line in lines):
        lines.sort(key=lambda line: line.start)
    elif any(line.start is not None for line in lines):
        raise ValueError("Use timestamps on every lyric line, or paste entirely plain lyrics.")
    return lines


@dataclass(frozen=True)
class Candidate:
    title: str
    artist: str
    album: str
    duration: float
    text: str
    synced: bool
    score: float


def lookup(meta: Metadata) -> list[Candidate]:
    """Try exact metadata, then artist/title search. Keep other album versions visible."""
    base = "https://lrclib.net/api/"
    params = {"track_name": meta.title}
    if meta.artist:
        params["artist_name"] = meta.artist
    exact = {**params, "duration": round(meta.duration)}
    if meta.album:
        exact["album_name"] = meta.album
    results = {}
    queries = ([("get", exact)] if meta.artist else []) + [("search", params)]
    with requests.Session() as session:
        session.headers["User-Agent"] = os.environ.get("VOCALCHARTER_USER_AGENT", "VocalCharter/0.1")
        for index, (endpoint, query) in enumerate(queries):
            if index:
                time.sleep(.3)
            try:
                response = session.get(base + endpoint, params=query, timeout=(5, 12))
                if response.status_code == 404:
                    continue
                response.raise_for_status()
                body = response.json()
                for item in body if isinstance(body, list) else [body]:
                    if item.get("syncedLyrics") or item.get("plainLyrics"):
                        results[item["id"]] = item
            except requests.RequestException as exc:
                if results:
                    break
                # Search may still succeed if exact lookup temporarily failed.
                if endpoint == "get" and getattr(exc.response, "status_code", None) != 429:
                    continue
                raise
    candidates = []
    for item in results.values():
        fields = [(meta.title, item["trackName"], 4), (meta.artist, item["artistName"], 3),
                  (meta.album, item.get("albumName") or "", 1)]
        total = sum(w for a, _, w in fields if a)
        score = sum(w * SequenceMatcher(None, a.casefold(), b.casefold()).ratio()
                    for a, b, w in fields if a)
        duration = float(item.get("duration") or 0)
        score = (score + 2 * max(0., 1 - abs(meta.duration - duration) / 15)) / (total + 2)
        synced = bool(item.get("syncedLyrics"))
        candidates.append(Candidate(item["trackName"], item["artistName"], item.get("albumName") or "",
                                    duration, item.get("syncedLyrics") or item["plainLyrics"],
                                    synced, round(score * 100, 1)))
    return sorted(candidates, key=lambda c: c.score + 4 * c.synced, reverse=True)
