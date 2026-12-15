#!/usr/bin/env python3
"""Atomize revision cards under src/data while preserving exact source snapshots.

Run from the repository root:
    python scripts/atomicize_json.py          # write transformed JSON
    python scripts/atomicize_json.py --dry-run # report without writing
    python scripts/atomicize_json.py --check   # verify existing output

The transform is deterministic and idempotent. Once transformed, sourceCards is
the sole input used on later runs, so an already-expanded cards array is never
expanded again.
"""

from __future__ import annotations

import argparse
import copy
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "src" / "data"
TEXT_FIELDS = ("content", "question", "answer", "highlights", "explanation")
ABBREVIATIONS = {
    "dr.", "mr.", "mrs.", "ms.", "prof.", "sr.", "jr.", "st.", "vs.",
    "etc.", "e.g.", "i.e.", "no.", "vol.", "fig.", "dept.", "gov.",
    "hon.", "gen.", "col.", "lt.", "capt.", "approx.", "inc.", "ltd.",
    "u.s.", "u.k.", "u.a.e.", "u.n.", "u.s.a.", "a.m.", "p.m.",
}
OPTION_PATTERN = re.compile(r"(?m)^\s*\[[A-Ea-e]\]\s+")
QUESTION_MARKER_PATTERN = re.compile(r"(?=\bQ\s*\.\s*\))", re.IGNORECASE)
ANSWER_MARKER_PATTERN = re.compile(r"\b(?:Solution|Correct\s+answer|Answer)\s*:\s*", re.IGNORECASE)
DATE_LINE_PATTERN = re.compile(
    r"^(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|"
    r"Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+\d{1,2}(?:\s*(?:[–—-]|to)\s*\d{1,2})?,?(?:\s+\d{4})?$",
    re.IGNORECASE,
)
DATE_PREFIX_PATTERN = re.compile(
    r"^(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|"
    r"Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+\d{1,2}(?:\s*(?:[–—-]|to)\s*\d{1,2})?,?$",
    re.IGNORECASE,
)
ENTITY_RECORD_PATTERN = re.compile(
    r"(?<!\w)(?P<entity>[A-Z][A-Za-z0-9&'’()/-]*(?:\s+[A-Z][A-Za-z0-9&'’()/-]*){0,5})"
    r"\s+[-–]\s+(?=(?i:established\b|founded\b|formed\b|created\b|launched\b|[12]\d{3}\b))",
)
MARKER_PATTERN = re.compile(r"^\s*(?:[-*•▪◦‣]|\d+[.)]|[A-Za-z][.)])\s+")
TABLE_RULE_CELL = re.compile(r"^:?-{3,}:?$")
WORD_PATTERN = re.compile(r"[^\W_]+(?:['’][^\W_]+)*", re.UNICODE)


def flatten(text: str) -> str:
    """Remove line breaks and collapse visual wrapping without changing words."""
    return re.sub(r"\s+", " ", text.replace("\r\n", "\n").replace("\r", "\n")).strip()


def _is_table_separator(line: str) -> bool:
    cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
    return bool(cells) and all(TABLE_RULE_CELL.fullmatch(cell.replace(" ", "")) for cell in cells)


def _split_pipe_row(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def markdown_table_atoms(text: str) -> list[str] | None:
    """Turn a Markdown table into one self-labelled row per atom."""
    lines = [line.strip() for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n") if line.strip()]
    pipe_lines = [line for line in lines if "|" in line]
    if len(pipe_lines) < 2 or len(pipe_lines) != len(lines):
        return None

    rows = [_split_pipe_row(line) for line in pipe_lines]
    header_index = next((i for i, line in enumerate(pipe_lines) if _is_table_separator(line)), None)
    if header_index == 1 and rows:
        headers = rows[0]
        atoms: list[str] = []
        for row in rows[2:]:
            if len(row) != len(headers):
                atoms.append(" | ".join(cell for cell in row if cell))
                continue
            labelled = [f"{header}: {value}" for header, value in zip(headers, row) if header or value]
            if labelled:
                atoms.append(" | ".join(labelled))
        return atoms or [" | ".join(headers)]

    # Tables without an alignment separator still retain every row as written.
    return [flatten(line) for line in pipe_lines]


def _sentence_boundary(text: str, index: int) -> bool:
    mark = text[index]
    if mark not in ".!?":
        return False
    if mark == "." and index > 0 and index + 1 < len(text) and text[index - 1].isdigit() and text[index + 1].isdigit():
        return False  # decimal
    if index + 1 < len(text) and not text[index + 1].isspace():
        return False
    if mark == ".":
        start = index - 1
        while start >= 0 and not text[start].isspace() and text[start] not in "([{":
            start -= 1
        token = text[start + 1 : index + 1].lower()
        if token in ABBREVIATIONS:
            return False
        if re.fullmatch(r"(?:[a-z]\.){2,6}", token):
            return False  # initials and compact initialisms such as U.S.
        if re.fullmatch(r"\d+\.", token) and not text[: start + 1].strip():
            return False  # leading numbered-list marker
    return True


def split_sentences(text: str) -> list[str]:
    """Split at explicit sentence punctuation, keeping punctuation with its sentence."""
    result: list[str] = []
    start = 0
    for index, char in enumerate(text):
        if not _sentence_boundary(text, index):
            continue
        fragment = text[start : index + 1].strip()
        if fragment:
            result.append(fragment)
        start = index + 1
        while start < len(text) and text[start].isspace():
            start += 1
    tail = text[start:].strip()
    if tail:
        result.append(tail)
    return result


def split_semicolons(text: str) -> list[str]:
    """Split explicit semicolon-separated facts while retaining the semicolon."""
    parts: list[str] = []
    start = 0
    depth = 0
    quote: str | None = None
    escaped = False
    for index, char in enumerate(text):
        if escaped:
            escaped = False
            continue
        if char == "\\":
            escaped = True
            continue
        if quote:
            if char == quote:
                quote = None
            continue
        if char in "\"“‘":
            quote = {"“": "”", "‘": "’"}.get(char, char)
            continue
        if char in "([{":
            depth += 1
        elif char in ")]}":
            depth = max(0, depth - 1)
        elif char == ";" and depth == 0:
            part = text[start:index].strip()
            if part:
                parts.append(part + ";")
            start = index + 1
    tail = text[start:].strip()
    if tail:
        parts.append(tail)
    return parts or ([text.strip()] if text.strip() else [])


def split_semicolon_cells(text: str) -> list[str]:
    """Split PDF-exported table cells without splitting quoted themes or bracketed text."""
    cells: list[str] = []
    start = 0
    depth = 0
    quote: str | None = None
    escaped = False
    for index, char in enumerate(text):
        if escaped:
            escaped = False
            continue
        if char == "\\":
            escaped = True
            continue
        if quote:
            if char == quote:
                quote = None
            continue
        if char in "\"“‘":
            quote = {"“": "”", "‘": "’"}.get(char, char)
            continue
        if char in "([{":
            depth += 1
        elif char in ")]}":
            depth = max(0, depth - 1)
        elif char == ";" and depth == 0:
            cell = flatten(text[start:index])
            if cell:
                cells.append(cell)
            start = index + 1
    tail = flatten(text[start:])
    if tail:
        cells.append(tail)
    return cells


def _date_row(date: str, special_day: str, theme: str) -> str:
    return f"Date: {flatten(date)} | Special Day: {flatten(special_day)} | Theme: {flatten(theme) or '—'}"


def parse_semicolon_date_table(text: str) -> tuple[list[str], str] | None:
    cells = split_semicolon_cells(text)
    header_start = next(
        (i for i in range(max(0, len(cells) - 2)) if [cell.casefold() for cell in cells[i : i + 3]] == ["date", "special day", "theme"]),
        None,
    )
    if header_start is None:
        return None
    rows: list[str] = []
    index = header_start + 3
    while index + 2 < len(cells) and DATE_LINE_PATTERN.fullmatch(cells[index]):
        rows.append(_date_row(cells[index], cells[index + 1], cells[index + 2]))
        index += 3
    if not rows:
        return None
    tail = "; ".join(cells[index:])
    return rows, tail


def parse_multiline_date_table(text: str) -> tuple[list[str], str] | None:
    lines = [line.strip() for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    nonempty_indices = [index for index, line in enumerate(lines) if line]
    if len(nonempty_indices) < 4:
        return None
    header_indices = nonempty_indices[:3]
    if [lines[index].casefold() for index in header_indices] != ["date", "special day", "theme"]:
        return None

    body = lines[header_indices[-1] + 1 :]
    parsed_rows: list[tuple[str, list[str]]] = []
    current_date: str | None = None
    current_cells: list[str] = []
    index = 0
    while index < len(body):
        line = body[index]
        if DATE_PREFIX_PATTERN.fullmatch(line) and index + 1 < len(body) and re.fullmatch(r"20\d{2}", body[index + 1]):
            line = f"{line} {body[index + 1]}"
            index += 1
        if DATE_LINE_PATTERN.fullmatch(line):
            if current_date is not None:
                parsed_rows.append((current_date, current_cells))
            current_date = line
            current_cells = []
        elif current_date is not None and line:
            current_cells.append(line)
        index += 1
    if current_date is not None:
        parsed_rows.append((current_date, current_cells))

    if len(parsed_rows) < 2:
        return None
    atoms: list[str] = []
    for date, cells in parsed_rows:
        theme_start = next(
            (
                i
                for i, cell in enumerate(cells)
                if cell.strip() in {"-", "–", "—"}
                or cell.lstrip().startswith(("“", "‘", '"', "- ", "– ", "— "))
            ),
            None,
        )
        if theme_start is None:
            special, theme = " ".join(cells), "—"
        else:
            special, theme = " ".join(cells[:theme_start]), " ".join(cells[theme_start:])
        atoms.append(_date_row(date, special, theme))
    return atoms, ""


def split_entity_records(text: str, title: str | None) -> list[str] | None:
    title_key = (title or "").casefold()
    if not any(keyword in title_key for keyword in ("organization", "headquarter", "membership", "establishment")):
        return None
    matches = list(ENTITY_RECORD_PATTERN.finditer(text))
    if len(matches) < 2:
        return None
    prefix = flatten(text[: matches[0].start()])
    records = [prefix] if prefix else []
    records.extend(flatten(text[matches[i].start() : matches[i + 1].start()]) for i in range(len(matches) - 1))
    records.append(flatten(text[matches[-1].start() :]))
    return [record for record in records if record]


def normalize_table_label(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", value.casefold()).strip()


PERSON_NAME_STOP = {
    "the", "died", "born", "former", "founder", "received", "served", "influential",
    "known", "renowned", "veteran", "legendary", "famed", "regarded", "appointed",
    "established", "awarded", "recognized", "recognised", "worked", "held", "became",
}
PERSON_NAME_PREFIXES = {"dr", "maharaja", "maharani", "king", "queen", "acharya", "pandit", "sowcar", "sri", "mp"}
NATIONALITIES = {
    "indian", "american", "united states", "ugandan", "british", "french", "german", "italian",
    "canadian", "australian", "japanese", "chinese", "russian", "nigerian", "kenyan", "pakistani",
    "bangladeshi", "nepalese", "south african", "egyptian", "spanish", "swiss", "irish", "ghanaian",
}
PROFESSION_HINTS = (
    "fighter", "scientist", "educator", "industrialist", "politician", "educationist", "social worker",
    "worker", "justice", "chief justice", "basketball", "player", "coach", "nuclear", "activist",
    "lawyer", "actor", "singer", "songwriter", "monarch", "king of", "executive", "professor", "writer",
    "author", "poet", "entrepreneur", "businessman", "businesswoman", "judge", "minister", "cricketer",
)


def looks_like_person_name(value: str) -> bool:
    value = value.strip().strip(";,:—–-\"“”‘’")
    tokens = re.findall(r"[A-Za-zÀ-ÖØ-öø-ÿ]+(?:\.[A-Za-zÀ-ÖØ-öø-ÿ]*)?", value)
    if not 2 <= len(tokens) <= 5:
        return False
    if tokens[0].casefold().rstrip(".") in PERSON_NAME_STOP:
        return False
    if not (tokens[0].casefold().rstrip(".") in PERSON_NAME_PREFIXES or all(token[0].isupper() for token in tokens)):
        return False
    # Narrative phrases commonly begin with capitals after a sentence boundary.
    if any(token.casefold().rstrip(".") in {"of", "and", "for", "from", "with", "in", "to", "as", "who"} for token in tokens[1:]):
        return False
    return True


def parse_person_reference_table(cells: list[str]) -> tuple[list[str], str] | None:
    labels = [normalize_table_label(cell) for cell in cells]
    header = next(
        (
            i
            for i in range(len(labels) - 4)
            if labels[i : i + 5] == ["name of deceased", "person", "profession", "nationality", "achievements and other details"]
        ),
        None,
    )
    if header is None:
        return None
    data_start = header + 5
    author_header = next(
        (i for i in range(data_start, len(labels) - 2) if labels[i : i + 3] == ["author", "name of the book work", "additional details about the book or author"]),
        len(cells),
    )
    data = cells[data_start:author_header]
    starts = [i for i, cell in enumerate(data) if looks_like_person_name(cell) and (i == 0 or data[i - 1].rstrip().endswith((".", "!", "?")))]
    if not starts:
        return None
    header_atom = "Table fields: Name of deceased person | Profession | Nationality | Achievements and other details"
    rows = [header_atom]
    if starts[0] > 0:
        rows.append("Reference entry: " + " ".join(data[: starts[0]]))
    for position, start in enumerate(starts):
        end = starts[position + 1] if position + 1 < len(starts) else len(data)
        row_cells = data[start:end]
        nationality_index = next((i for i, cell in enumerate(row_cells[1:], start=1) if normalize_table_label(cell) in NATIONALITIES), None)
        if nationality_index is None:
            rows.append("Person and reference details: " + " ".join(row_cells))
            continue
        before_nationality = row_cells[:nationality_index]
        profession_start = next(
            (i for i, cell in enumerate(before_nationality[1:], start=1) if any(hint in cell.casefold() for hint in PROFESSION_HINTS)),
            max(1, len(before_nationality) - 1),
        )
        name = " ".join(before_nationality[:profession_start])
        profession = " ".join(before_nationality[profession_start:])
        nationality = row_cells[nationality_index]
        details = " ".join(row_cells[nationality_index + 1 :])
        rows.append(f"Name: {name} | Profession: {profession} | Nationality: {nationality} | Achievements and other details: {details}")
    tail = "; ".join(cells[author_header:]) if author_header < len(cells) else ""
    return rows, tail


def parse_author_reference_table(cells: list[str]) -> list[str] | None:
    labels = [normalize_table_label(cell) for cell in cells]
    header = next(
        (i for i in range(len(labels) - 2) if labels[i : i + 3] == ["author", "name of the book work", "additional details about the book or author"]),
        None,
    )
    if header is None:
        return None
    values = cells[header + 3 :]
    if not values:
        return ["Table fields: Author | Name of the Book / Work | Additional details about the book or author"]

    def author_candidate(index: int) -> bool:
        value = values[index].strip().strip(";,:—–-\"“”‘’")
        tokens = re.findall(r"[A-Za-zÀ-ÖØ-öø-ÿ]+(?:\.[A-Za-zÀ-ÖØ-öø-ÿ]*)?", value)
        excluded = {"india", "the", "book", "hindi", "published", "new", "union", "affairs", "ministry"}
        if not 1 <= len(tokens) <= 3 or tokens[0].casefold().rstrip(".") in excluded:
            return False
        if not all(token[0].isupper() for token in tokens):
            return False
        if len(tokens) == 1:
            if index + 1 >= len(values):
                return False
            next_tokens = re.findall(r"[A-Za-zÀ-ÖØ-öø-ÿ]+", values[index + 1])
            return len(next_tokens) == 1 and next_tokens[0][0].isupper()
        return True

    starts = [0]
    for index in range(1, len(values)):
        if values[index - 1].rstrip().endswith((".", "!", "?")) and author_candidate(index):
            starts.append(index)

    rows = ["Table fields: Author | Name of the Book / Work | Additional details about the book or author"]
    for position, start in enumerate(starts):
        end = starts[position + 1] if position + 1 < len(starts) else len(values)
        cells_for_author = values[start:end]
        author_cells = 1
        if author_candidate(start) and len(re.findall(r"[A-Za-zÀ-ÖØ-öø-ÿ]+", cells_for_author[0])) == 1 and len(cells_for_author) > 1:
            author_cells = 2
        author = flatten(" ".join(cells_for_author[:author_cells]))
        work_and_details = flatten(" ".join(cells_for_author[author_cells:]))
        rows.append(f"Author: {author} | Work and details: {work_and_details}")
    return rows


APPOINTMENT_NAME_MARKERS = (
    "Air Marshal Ashutosh Dixit", "Smriti Mandhana", "Sudhakar Malli", "Katie Zacharia",
    "Prakash Rajpurohit", "Rajneesh Kumar Tomar", "Nishtha Tiwari", "Rajendra Vishwanath Arlekar",
    "Om Prakash Mathur", "Dushyant Gautam", "Braj Mohan Ram", "Sudha Yadav",
    "Dr Dhal Singh Bisen", "Prof. Achyuta Samanta",
    "T.M. Balakrishnan Nair", "Subhas Chandra Lal Das", "Sudhakar Dalela", "Deepak Parekh",
    "Paresh Sukthankar", "N S Kannan", "Sunil Kumar", "Anca-Maria Verma", "Luiz Inácio Lula da Silva",
    "Sanjay Singhal", "Vijay Sankar",
)


def parse_appointments_table(text: str) -> tuple[list[str], str] | None:
    if not re.search(r"Name of Person\s+Appointed\s+Appointing\s+Organization\s+Designation", text, re.IGNORECASE):
        return None
    flat = flatten(text)
    name_patterns = [re.compile(r"\b" + r"\s+".join(map(re.escape, name.split())) + r"\b", re.IGNORECASE) for name in APPOINTMENT_NAME_MARKERS]
    matches = sorted((match for pattern in name_patterns if (match := pattern.search(flat))), key=lambda item: item.start())
    if not matches:
        return None
    header_end = re.search(r"Facts about the Organization\b", flat, re.IGNORECASE)
    if header_end is None:
        return None
    context = "Appointment table columns: Name of Person Appointed | Appointing Organization | Designation | Facts about the Organization"
    if re.match(r"\s*S\.", flat):
        context = "S. | " + context
    prefix = flat[header_end.end():matches[0].start()].strip(" .;:-")
    atoms = [context]
    if prefix:
        atoms.append("Table note: " + prefix)
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(flat)
        person = APPOINTMENT_NAME_MARKERS[next(i for i, pattern in enumerate(name_patterns) if pattern.fullmatch(match.group(0)))]
        tail = flat[match.end():end].strip(" .;:-")
        atoms.append(f"Person: {person} | Appointment details: {tail}")
    return atoms, ""


def parse_pmis_awards(text: str) -> tuple[list[str], str] | None:
    marker = re.search(r"Winners:\s*Award Category Winner\(s\)", text, re.IGNORECASE)
    if marker is None:
        return None
    prefix = text[:marker.start()]
    body = text[marker.end():]
    sector_marker = re.search(r"Sector Champion Organization\(s\)", body, re.IGNORECASE)
    if sector_marker is None:
        return None
    award_text = body[:sector_marker.start()]
    atoms = split_explicit_boundaries([flatten(prefix)]) if flatten(prefix) else []
    category_labels = (
        "Overall Industry Champion", "Top PSU Partners", "Top Private Partners",
        "Pre-Internship Excellence Award", "Internship Management Excellence Award",
        "Innovation in Program Implementation Award", "Innovation in Exit Pathways Award",
    )
    label_regex = re.compile("|".join(re.escape(label) for label in sorted(category_labels, key=len, reverse=True)), re.IGNORECASE)
    labels = list(label_regex.finditer(award_text))
    if not labels:
        return None
    atoms.append("Winners: PMIS Industry Awards table columns: Award Category | Winner(s)")
    for index, label in enumerate(labels):
        end = labels[index + 1].start() if index + 1 < len(labels) else len(award_text)
        winners = flatten(award_text[label.end():end]).strip(" •▪◦;,:-—")
        names = [flatten(part).strip(" •▪◦;,:-—") for part in re.split(r"[•▪◦]", winners) if flatten(part).strip(" •▪◦;,:-—")]
        if len(names) == 1:
            atoms.append(f"Award category: {label.group(0)} | Winner: {names[0]}")
        else:
            atoms.extend(f"Award category: {label.group(0)} | Winner: {name}" for name in names)

    sector_labels = (
        "Banking & Financial Services", "Oil, Gas & Energy", "IT & Software Development",
        "Infrastructure & Construction", "Diversified Conglomerates", "Retail & Consumer Durables",
        "Metals & Mining", "Agriculture & Allied", "Pharmaceutical", "Healthcare", "Automotive", "FMCG",
    )
    second_header = re.search(r"Sector Champion Organization\(s\)", body[sector_marker.end():], re.IGNORECASE)
    sector_start = sector_marker.end()
    sector_body = body[sector_start:]
    sector_regex = re.compile(
        r"(?<!\w)(?:" + "|".join(re.escape(label) for label in sorted(sector_labels, key=len, reverse=True)) + r")(?!\w)",
        re.IGNORECASE,
    )
    sector_matches = list(sector_regex.finditer(sector_body))
    if not sector_matches:
        return atoms, ""
    atoms.append("Sector Champion Awards table columns: Sector | Champion Organization(s)")
    for index, match in enumerate(sector_matches):
        end = sector_matches[index + 1].start() if index + 1 < len(sector_matches) else len(sector_body)
        organizations = flatten(sector_body[match.end():end]).strip(" •▪◦;,:-—")
        organizations = re.sub(r"Sector Champion Organization\(s\)", "", organizations, flags=re.IGNORECASE).strip(" •▪◦;,:-—")
        organizations = re.sub(r"^(?:Winners:\s*)?", "", organizations)
        if organizations:
            atoms.append(f"Sector: {match.group(0)} | Champion Organization(s): {organizations}")
    return atoms, ""


def parse_sansad_awards(text: str) -> tuple[list[str], str] | None:
    lines = text.splitlines()
    header = next(
        (i for i in range(len(lines) - 2) if [flatten(value).casefold() for value in lines[i : i + 3]] == ["category", "winner", "special fact about winner"]),
        None,
    )
    if header is None:
        return None
    table_end = next((i for i in range(header + 3, len(lines)) if flatten(lines[i]).startswith("Llaureates of UNESCO")), len(lines))
    table = lines[header + 3 : table_end]
    starts: list[tuple[int, int, str]] = []
    i = 0
    while i < len(table):
        line = flatten(table[i])
        if line == "Individual – Lok Sabha MP":
            starts.append((i, i + 1, line))
            i += 1
            continue
        if line == "Individual – Rajya Sabha" and i + 1 < len(table) and flatten(table[i + 1]) == "MP":
            starts.append((i, i + 2, "Individual – Rajya Sabha MP"))
            i += 2
            continue
        if line == "Parliamentary Standing" and i + 1 < len(table) and flatten(table[i + 1]) == "Committee":
            starts.append((i, i + 2, "Parliamentary Standing Committee"))
            i += 2
            continue
        i += 1
    if not starts:
        return None

    prefix = flatten(" ".join(lines[:header]))
    atoms = split_explicit_boundaries([prefix]) if prefix else []
    atoms.append("Sansad Ratna Awards table columns: Category | Winner | Special Fact About Winner")
    for position, (_, after_category, category) in enumerate(starts):
        end = starts[position + 1][0] if position + 1 < len(starts) else len(table)
        values = [flatten(value) for value in table[after_category:end] if flatten(value)]
        if not values:
            continue
        if category == "Parliamentary Standing Committee":
            fact_start = next((j for j, value in enumerate(values) if value.startswith("Chaired by")), len(values))
        else:
            fact_start = 1
        winner = flatten(" ".join(values[:fact_start]))
        facts = flatten(" ".join(values[fact_start:]))
        row = f"Category: {category} | Winner: {winner}"
        if facts:
            row += f" | Special fact: {facts}"
        atoms.append(row)
    suffix = "\n".join(lines[table_end:])
    return atoms, suffix


def parse_earthshot_table(text: str) -> tuple[list[str], str] | None:
    lines = text.splitlines()
    header = next(
        (
            i
            for i in range(len(lines) - 4)
            if [flatten(value).casefold() for value in lines[i : i + 5]]
            == ["year", "category", "indian", "winner/finalist", "solution"]
        ),
        None,
    )
    if header is None:
        return None
    table_end = next((i for i in range(header + 5, len(lines)) if flatten(lines[i]).startswith("Principal sponsor of 2026 Summit")), len(lines))
    table = lines[header + 5 : table_end]
    starts = [i for i, value in enumerate(table) if re.fullmatch(r"20\d{2}", flatten(value))]
    if not starts:
        return None
    atoms = split_explicit_boundaries([flatten(" ".join(lines[:header]))]) if flatten(" ".join(lines[:header])) else []
    atoms.append("Earthshot Prize table columns: Year | Category | Indian winner/finalist | Solution")
    for position, start in enumerate(starts):
        end = starts[position + 1] if position + 1 < len(starts) else len(table)
        row = flatten(" ".join(table[start + 1 : end]))
        atoms.append(f"Earthshot Prize year: {flatten(table[start])} | Category, Indian winner/finalist and solution: {row}")
    suffix = "\n".join(lines[table_end:])
    return atoms, suffix


def parse_wildlife_photographers(text: str) -> tuple[list[str], str] | None:
    lines = text.splitlines()
    header = next(
        (
            i
            for i in range(len(lines) - 3)
            if [flatten(value).casefold() for value in lines[i : i + 4]]
            == ["photographer", "country", "award/category", "photograph details"]
        ),
        None,
    )
    if header is None:
        return None
    table_end = next((i for i in range(header + 4, len(lines)) if flatten(lines[i]).startswith("Nagaland Wins SKOCH")), len(lines))
    table = lines[header + 4 : table_end]
    photographer_names = {"Federico Veronesi", "Oscar Whitfield", "Amelie Davis", "James Lewin", "Konrad Gräeter", "Sitaram Raul"}
    starts = [i for i, value in enumerate(table) if flatten(value) in photographer_names]
    if not starts:
        return None
    prefix = flatten(" ".join(lines[:header]))
    atoms = split_explicit_boundaries([prefix]) if prefix else []
    atoms.append("Wildlife Photographer of the Year table columns: Photographer | Country | Award/Category | Photograph Details")
    for position, start in enumerate(starts):
        end = starts[position + 1] if position + 1 < len(starts) else len(table)
        record_lines = [flatten(value) for value in table[start:end] if flatten(value)]
        name = record_lines[0]
        country = record_lines[1] if len(record_lines) > 1 else ""
        details = flatten(" ".join(record_lines[2:]))
        atoms.append(f"Photographer: {name} | Country: {country} | Award/category and photograph details: {details}")
    suffix = "\n".join(lines[table_end:])
    return atoms, suffix


def parse_country_practices_table(text: str) -> tuple[list[str], str] | None:
    lines = text.splitlines()
    header = next(
        (
            i
            for i in range(len(lines) - 1)
            if flatten(lines[i]).casefold() == "country"
            and flatten(lines[i + 1]).casefold() == "indigenous sports and cultural practices"
        ),
        None,
    )
    if header is None:
        return None
    table_end = next((i for i in range(header + 2, len(lines)) if flatten(lines[i]).startswith("India Hosts 12th BRICS")), len(lines))
    countries = {
        "Bolivia", "Brazil", "China", "Ethiopia", "India", "Iran", "Kazakhstan", "Russia",
        "South Africa", "United Arab Emirates",
    }
    table = lines[header + 2 : table_end]
    starts = [i for i, value in enumerate(table) if flatten(value) in countries]
    if not starts:
        return None
    prefix = flatten(" ".join(lines[:header]))
    atoms = split_explicit_boundaries([prefix]) if prefix else []
    atoms.append("Country table columns: Country | Indigenous Sports and Cultural Practices")
    for position, start in enumerate(starts):
        end = starts[position + 1] if position + 1 < len(starts) else len(table)
        country = flatten(table[start])
        practices = flatten(" ".join(table[start + 1 : end]))
        atoms.append(f"Country: {country} | Indigenous sports and cultural practices: {practices}")
    suffix = "\n".join(lines[table_end:])
    return atoms, suffix


def parse_urban_mobility_awards(text: str) -> tuple[list[str], str] | None:
    marker = re.search(r"Awards for excellence in urban transport\s*:", text, re.IGNORECASE)
    if marker is None:
        return None
    end = re.search(r"2nd National Urban Conclave 2026 Held in Bhubaneswar", text[marker.end():], re.IGNORECASE)
    table_end = marker.end() + end.start() if end else len(text)
    block = text[marker.end():table_end]
    labels = (
        "Best green transport initiative", "Best non-motorised transport system",
        "Innovation in smart mobility solutions and public transport", "Multi-modal integration",
        "Passenger services and satisfaction", "Special award for optimising civil structural design",
        "Best Exhibitor (first prize for second consecutive year)",
    )
    label_pattern = re.compile("|".join(re.escape(label) for label in sorted(labels, key=len, reverse=True)), re.IGNORECASE)
    matches = list(label_pattern.finditer(block))
    if not matches:
        return None
    prefix = flatten(text[:marker.start()])
    atoms = split_explicit_boundaries([prefix]) if prefix else []
    atoms.append("Awards for excellence in urban transport | Table columns: Award | Winner")
    for index, match in enumerate(matches):
        row_end = matches[index + 1].start() if index + 1 < len(matches) else len(block)
        winner = flatten(block[match.end():row_end]).strip(" :;,-–—")
        if winner:
            atoms.append(f"Award: {match.group(0)} | Winner: {winner}")
    suffix = text[table_end:]
    return atoms, suffix


def parse_services_trade_tables(text: str) -> tuple[list[str], str] | None:
    lines = text.splitlines()
    service_header = next((i for i, line in enumerate(lines) if flatten(line).casefold() == "services trade indicator"), None)
    export_header = next((i for i, line in enumerate(lines) if flatten(line).startswith("Top export destinations with growth")), None)
    import_header = next((i for i, line in enumerate(lines) if flatten(line).startswith("Top import sources with growth")), None)
    if service_header is None or export_header is None or import_header is None:
        return None
    table_end = next((i for i in range(import_header + 1, len(lines)) if flatten(lines[i]).startswith("BHEL, Titagarh Rail Signed JV Pact")), len(lines))

    prefix = flatten(" ".join(lines[:service_header]))
    atoms = split_explicit_boundaries([prefix]) if prefix else []
    atoms.append("Services Trade Indicator | Period columns: April-August 2025-26 | April-August 2026-27")
    metrics = [i for i in range(service_header + 3, export_header) if flatten(lines[i]) in {"Services Imports", "Services Trade Surplus"}]
    for index, metric in enumerate(metrics):
        end = metrics[index + 1] if index + 1 < len(metrics) else export_header
        values = [flatten(value) for value in lines[metric + 1 : end] if flatten(value)]
        if len(values) >= 2:
            atoms.append(f"Indicator: {flatten(lines[metric])} | April-August 2025-26: {values[0]} | April-August 2026-27: {values[1]}")

    def parse_ranked_section(start: int, end: int, label: str) -> None:
        section = [flatten(value) for value in lines[start:end] if flatten(value)]
        header_index = next((i for i, value in enumerate(section) if value == "Rank"), None)
        if header_index is None:
            return
        atoms.append(f"{label} | Columns: Rank | {section[header_index + 1]} | {section[header_index + 2]}")
        values = section[header_index + 3 :]
        i = 0
        while i + 2 < len(values) and values[i].isdigit():
            atoms.append(f"Rank: {values[i]} | {section[header_index + 1]}: {values[i + 1]} | {section[header_index + 2]}: {values[i + 2]}")
            i += 3

    parse_ranked_section(
        export_header, import_header,
        "Top export destinations with growth during April-August 2026-27",
    )
    parse_ranked_section(
        import_header, table_end,
        "Top import sources with growth during April-August 2026-27",
    )
    suffix = "\n".join(lines[table_end:])
    return atoms, suffix


EMMY_CATEGORIES = (
    "Limited or Anthology Series", "Lead Actor in a Limited or Anthology Series or Movie",
    "Lead Actress in a Limited or Anthology Series or Movie", "Supporting Actor in a Drama Series",
    "Supporting Actress in a Drama Series", "Supporting Actor in a Comedy Series",
    "Supporting Actress in a Comedy Series", "Lead Actor in a Drama Series", "Lead Actress in a Drama Series",
    "Lead Actor in a Comedy Series", "Lead Actress in a Comedy Series", "Outstanding Writing for a Drama Series",
    "Outstanding Writing for a Comedy Series", "Outstanding Directing for a Drama Series",
    "Outstanding Directing for a Comedy Series", "Reality Competition Programme", "Variety Series",
    "Drama Series", "Comedy Series",
)


def parse_emmy_table(text: str) -> tuple[list[str], str] | None:
    lines = text.splitlines()
    header = next(
        (i for i in range(len(lines) - 1) if flatten(lines[i]).casefold() == "category" and flatten(lines[i + 1]).casefold() == "winner"),
        None,
    )
    if header is None:
        return None
    table_start = header + 2
    table_end = next(
        (i for i in range(table_start, len(lines)) if flatten(lines[i]).startswith(("Indian Olympic Association Announces", "7", "8"))),
        len(lines),
    )
    table = lines[table_start:table_end]
    category_set = set(EMMY_CATEGORIES)
    starts = [i for i, line in enumerate(table) if flatten(line) in category_set]
    if not starts:
        return None
    prefix = flatten(" ".join(lines[:header]))
    atoms = split_explicit_boundaries([prefix]) if prefix else []
    atoms.append("Emmy Awards table columns: Category | Winner")
    for position, start in enumerate(starts):
        end = starts[position + 1] if position + 1 < len(starts) else len(table)
        winner = flatten(" ".join(table[start + 1 : end]))
        atoms.append(f"Category: {flatten(table[start])} | Winner: {winner}")
    suffix = "\n".join(lines[table_end:])
    return atoms, suffix


def parse_qs_asia_mba_table(text: str) -> tuple[list[str], str] | None:
    lines = text.splitlines()
    heading = next((i for i, line in enumerate(lines) if flatten(line).startswith("India in QS Asia MBA Rankings 2027:")), None)
    if heading is None:
        return None
    end = next((i for i in range(heading + 1, len(lines)) if flatten(lines[i]).startswith("2027 QS Business Master's Rankings")), len(lines))
    table = lines[heading + 1 : end]
    header = next((i for i in range(len(table) - 1) if flatten(table[i]).casefold() == "asia rank" and flatten(table[i + 1]).casefold() == "indian institution"), None)
    if header is None:
        return None
    values = table[header + 2 :]
    ranks = [i for i, line in enumerate(values) if re.fullmatch(r"\d+", flatten(line))]
    if not ranks:
        return None
    prefix = flatten(" ".join(lines[:heading]))
    atoms = split_explicit_boundaries([prefix]) if prefix else []
    atoms.append("India in QS Asia MBA Rankings 2027 | Columns: Asia rank | Indian institution")
    for position, start in enumerate(ranks):
        stop = ranks[position + 1] if position + 1 < len(ranks) else len(values)
        institution = flatten(" ".join(values[start + 1 : stop]))
        atoms.append(f"Asia rank: {flatten(values[start])} | Indian institution: {institution}")
    suffix = "\n".join(lines[end:])
    return atoms, suffix


def parse_bhashini_facts(text: str) -> tuple[list[str], str] | None:
    if not text.lstrip().startswith("BHASHINI Konkani Large Language Model"):
        return None
    lines = [flatten(line) for line in text.splitlines() if flatten(line)]
    if not lines:
        return None
    title = lines[0]
    atoms: list[str] = []
    section = title
    current: list[str] = []

    def flush() -> None:
        nonlocal current, section
        body = flatten(" ".join(current))
        if body:
            fragments = split_sentences(body)
            if not fragments:
                fragments = [body]
            atoms.extend(f"{section} | {fragment}" for fragment in fragments)
        elif section:
            atoms.append(section)
        current = []

    for line in lines[1:]:
        is_section = (
            line == "Gujarat"
            or line.endswith(":")
            or bool(re.match(r"^\d+\.\s+.+:\s*$", line))
        )
        is_labeled_fact = bool(re.match(r"^[^:]{1,90}:\s*\S", line))
        if is_section:
            flush()
            section = line
            continue
        if is_labeled_fact:
            flush()
            current = [line]
            continue
        if current:
            current.append(line)
        else:
            current = [line]
    flush()
    return atoms, ""


def parse_asian_games_tables(text: str) -> tuple[list[str], str] | None:
    lines = text.splitlines()
    first_table = next((i for i, line in enumerate(lines) if flatten(line) == "Particulars"), None)
    if first_table is None or not any("Asian Games (Asiad)" in flatten(line) for line in lines[:first_table]):
        return None
    lines = [flatten(line) for line in lines]
    atoms = split_explicit_boundaries([flatten(" ".join(lines[:first_table]))])

    def find_line(value: str, start: int = 0) -> int | None:
        return next((i for i in range(start, len(lines)) if lines[i].casefold() == value.casefold()), None)

    # First edition and originator facts form a two-column particulars table.
    details_header = first_table + 1
    if details_header < len(lines) and lines[details_header].casefold() == "details":
        atoms.append("Asian Games particulars table columns: Particulars | Details")
        row_lines = lines[details_header + 1 :]
        stop = next((i for i, value in enumerate(row_lines) if value == "Tell me more:"), len(row_lines))
        pairs = row_lines[:stop]
        for i in range(0, len(pairs) - 1, 2):
            atoms.append(f"Particular: {pairs[i]} | Details: {pairs[i + 1]}")

    tell_more = find_line("Tell me more:", details_header)
    japan_section = find_line("Japan’s hosting of the Asian Games:", details_header)
    if tell_more is not None and japan_section is not None:
        atoms.append("Tell me more: Asian Games information")
        for fact in lines[tell_more + 1 : japan_section]:
            if fact:
                atoms.extend(split_explicit_boundaries([fact]))

    def paired_table(section_title: str, column_header_a: str, column_header_b: str, next_section: str) -> None:
        start = find_line(section_title)
        end = find_line(next_section, start + 1) if start is not None else None
        if start is None or end is None:
            return
        atoms.append(f"{section_title} | Columns: {column_header_a} | {column_header_b}")
        data = lines[start + 1 : end]
        if len(data) >= 2 and data[0].casefold() == column_header_a.casefold() and data[1].casefold() == column_header_b.casefold():
            data = data[2:]
        for i in range(0, len(data) - 1, 2):
            if data[i] and data[i + 1]:
                atoms.append(f"{column_header_a}: {data[i]} | {column_header_b}: {data[i + 1]}")

    paired_table("Japan’s hosting of the Asian Games:", "Edition", "Host city", "Future hosts:")
    paired_table("Future hosts:", "Year", "Host", "India at the Games:")

    india_section = find_line("India at the Games:")
    ceremony_header = find_line("Ceremony", india_section + 1) if india_section is not None else None
    standings_header = find_line("Overall Medal Standings:", india_section + 1) if india_section is not None else None
    if india_section is not None and ceremony_header is not None:
        for fact in lines[india_section + 1 : ceremony_header]:
            if fact:
                atoms.extend(split_explicit_boundaries([fact]))
    if ceremony_header is not None and standings_header is not None:
        atoms.append("India at the Games flagbearers table columns: Ceremony | India’s flagbearer(s)")
        after_ceremony = next((i for i in range(ceremony_header + 1, standings_header) if lines[i].startswith("India has hosted Asian Games")), standings_header)
        end = after_ceremony
        data = lines[ceremony_header + 1 : end]
        if data and data[0].casefold() == "india’s flagbearer(s)":
            data = data[1:]
        i = 0
        while i < len(data):
            ceremony = data[i]
            person = data[i + 1] if i + 1 < len(data) else ""
            atoms.append(f"Ceremony: {ceremony} | India’s flagbearer(s): {person}")
            i += 2
        # Prose between the ceremony table and medal standings.
        if after_ceremony < standings_header:
            atoms.extend(split_explicit_boundaries([flatten(" ".join(lines[after_ceremony:standings_header]))]))

    if standings_header is not None:
        atoms.append("Overall Medal Standings | Columns: Country & Rank | Gold | Silver | Bronze | Total")
        countries = lines[standings_header + 1 :]
        countries = [value for value in countries if value and re.match(r"^\d+\.\s+", value)]
        for country_line in countries:
            match = re.match(r"^(\d+)\.\s+(.*)$", country_line)
            if match:
                atoms.append(f"Rank: {match.group(1)} | Country: {match.group(2)} | Gold: — | Silver: — | Bronze: — | Total: —")
    return atoms, ""


def parse_aiicaine_facts(text: str) -> tuple[list[str], str] | None:
    lines = [flatten(line) for line in text.splitlines()]
    start = next((i for i, line in enumerate(lines) if line.startswith("AIIA-iCAINE Full Form:")), None)
    if start is None:
        return None
    prefix = flatten(" ".join(lines[:start]))
    atoms = split_explicit_boundaries([prefix]) if prefix else []
    atoms.append("Tell me more: AIIA-iCAINE initiatives and MoUs")
    labels = (
        "AIIA-iCAINE Full Form:", "AIIA-iCAINE Establishment:", "AyushTech Innovate:",
        "Organised by:", "Based on:", "Purpose:",
    )
    label_re = re.compile(r"^(?:" + "|".join(re.escape(label) for label in labels) + r")")
    mou_index = next((i for i in range(start, len(lines)) if lines[i].startswith("MoUs signed by AIIA-iCAINE:")), len(lines))
    fact_starts = [i for i in range(start, mou_index) if label_re.match(lines[i])]
    for position, fact_start in enumerate(fact_starts):
        end = fact_starts[position + 1] if position + 1 < len(fact_starts) else mou_index
        atoms.append("AIIA-iCAINE | " + flatten(" ".join(lines[fact_start:end])))
    if mou_index < len(lines):
        atoms.append("MoUs signed by AIIA-iCAINE | Table columns: Partner | Purpose")
        partners = (
            "World Ayurveda Foundation (WAF)",
            "Reliance Retail Limited (Pahadi Local)",
        )
        for index, partner in enumerate(partners):
            partner_index = next((i for i in range(mou_index + 1, len(lines)) if lines[i] == partner), None)
            if partner_index is None:
                continue
            next_partner = next((i for i in range(partner_index + 1, len(lines)) if lines[i] in partners[index + 1 :]), len(lines))
            row = flatten(" ".join(lines[partner_index:next_partner]))
            atoms.append("Partner and purpose: " + row)
    suffix = "\n".join(lines[len(lines):])
    return atoms, suffix


def parse_hurun_women_leaders(text: str) -> tuple[list[str], str] | None:
    marker = re.search(r"Top-ranked women leaders across categories:\s*Sr\s*N\.", text, re.IGNORECASE)
    if marker is None:
        return None
    names = (
        "Meena Bindra (83)", "Tushara Shankar (46)", "Rajni Bector (86)", "Vaishali Nigam Sinha (56)",
        "Suneeta Reddy (67) & Preetha Reddy (68)", "Avani Lekhara (24)", "Sudha Murty (75)",
        "Ananya Birla (32)", "Faye D’Souza (44)", "Kanika Gupta Shori (41)",
        "Roshni Nadar Malhotra (44)", "Priya Nair (54)",
    )
    body = text[marker.end():]
    patterns = [re.compile(re.escape(name)) for name in names]
    starts = sorted(((match.start(), name, match.end()) for name, pattern in zip(names, patterns) if (match := pattern.search(body))), key=lambda row: row[0])
    if not starts:
        return None
    prefix = flatten(text[:marker.start()])
    atoms = split_explicit_boundaries([prefix]) if prefix else []
    atoms.append("Top-ranked women leaders across categories | Sr N. | Top-Ranked Woman (Age) | Category | Company / Entity")
    for position, (start, name, end) in enumerate(starts):
        stop = starts[position + 1][0] if position + 1 < len(starts) else len(body)
        details = flatten(body[end:stop]).strip(" ;:-")
        atoms.append(f"Top-ranked woman: {name} | Category and company/entity: {details}")
    return atoms, ""


def parse_aguf_award_table(text: str) -> tuple[list[str], str] | None:
    lines = [flatten(line) for line in text.splitlines()]
    header = next((i for i in range(len(lines) - 2) if lines[i : i + 3] == ["Scientist", "AGU Award", "Key Recognition"]), None)
    if header is None:
        return None
    table_end = next((i for i in range(header + 3, len(lines)) if lines[i].isdigit()), len(lines))
    table = lines[header + 3 : table_end]
    names = ("Koll", "Satyam", "Abdul Qadir", "Faisal Hossain")
    starts = [i for i, line in enumerate(table) if line in names]
    if not starts:
        return None
    prefix = flatten(" ".join(lines[:header]))
    atoms = split_explicit_boundaries([prefix]) if prefix else []
    atoms.append("AGU award table columns: Scientist | AGU Award | Key Recognition")
    for position, start in enumerate(starts):
        end = starts[position + 1] if position + 1 < len(starts) else len(table)
        atoms.append("Scientist award record: " + flatten(" ".join(table[start:end])))
    suffix = "\n".join(lines[table_end:])
    return atoms, suffix


def parse_forbes_bank_table(text: str) -> tuple[list[str], str] | None:
    lines = [flatten(line) for line in text.splitlines()]
    header = next(
        (i for i in range(len(lines) - 4) if lines[i : i + 5] == ["Rank", "Bank", "CEO", "Assets ($B)", "Headquarters"]),
        None,
    )
    if header is None:
        return None
    page_markers = [i for i in range(header + 5, len(lines)) if lines[i].isdigit() and int(lines[i]) == 1]
    table_end = page_markers[-1] if len(page_markers) > 1 else len(lines)
    table = lines[header + 5 : table_end]
    starts = [i for i, value in enumerate(table) if re.fullmatch(r"\d+", value)]
    if not starts:
        return None
    prefix = flatten(" ".join(lines[:header]))
    atoms = split_explicit_boundaries([prefix]) if prefix else []
    atoms.append("Forbes Top Performing Banks table columns: Rank | Bank | CEO | Assets ($B) | Headquarters")
    for position, start in enumerate(starts):
        end = starts[position + 1] if position + 1 < len(starts) else len(table)
        atoms.append(f"Bank ranking record | Rank: {table[start]} | Bank, CEO, assets and headquarters: {flatten(' '.join(table[start + 1:end]))}")
    suffix = "\n".join(lines[table_end:])
    return atoms, suffix


def parse_natgeo_destinations(text: str) -> tuple[list[str], str] | None:
    lines = [flatten(line) for line in text.splitlines()]
    marker = next((i for i, line in enumerate(lines) if line.startswith("Other destinations on the Nat Geo list:")), None)
    if marker is not None:
        header = next((i for i in range(marker + 1, len(lines) - 1) if lines[i] == "Region" and lines[i + 1] == "Destinations"), None)
    else:
        header = 0 if len(lines) > 1 and lines[0] == "Region" and lines[1] == "Destinations" else None
    if header is None:
        return None
    table_end = next((i for i in range(header + 2, len(lines)) if lines[i] == "Tamil Nadu"), len(lines))
    table = lines[header + 2 : table_end]
    region_labels = ("North America", "South America", "Reader’s Choice", "Asia", "Europe", "Africa", "Caribbean", "Oceania")
    starts = [i for i, line in enumerate(table) if line in region_labels]
    if not starts:
        return None
    prefix_end = marker if marker is not None else header
    prefix = flatten(" ".join(lines[:prefix_end]))
    atoms = split_explicit_boundaries([prefix]) if prefix else []
    context = "Other destinations on the Nat Geo list | Table columns: Region | Destinations" if marker is not None else "Destination table | Columns: Region | Destinations"
    atoms.append(context)
    for position, start in enumerate(starts):
        end = starts[position + 1] if position + 1 < len(starts) else len(table)
        atoms.append(f"Region: {table[start]} | Destinations: {flatten(' '.join(table[start + 1:end]))}")
    suffix = "\n".join(lines[table_end:])
    return atoms, suffix


def parse_nobel_prizes_table(text: str) -> tuple[list[str], str] | None:
    lines = [flatten(line) for line in text.splitlines()]
    heading = next((i for i, line in enumerate(lines) if line == "Nobel Prizes 2026"), None)
    if heading is None:
        return None
    end = next((i for i in range(heading + 1, len(lines)) if lines[i].startswith("Pandharpur Wari Documentary Wins")), len(lines))
    table = lines[heading + 1 : end]
    categories = {"Physiology or", "Physics", "Chemistry", "Literature", "Peace", "Economic"}
    starts: list[tuple[int, str, int]] = []
    i = 0
    while i < len(table):
        if table[i] == "Physiology or" and i + 1 < len(table) and table[i + 1] == "Medicine":
            starts.append((i, "Physiology or Medicine", i + 2)); i += 2; continue
        if table[i] == "Economic" and i + 1 < len(table) and table[i + 1] == "Sciences":
            skip = i + 2
            while skip < len(table) and table[skip].startswith("("):
                skip += 1
            category = "Economic Sciences " + flatten(" ".join(table[i + 2 : skip]))
            starts.append((i, category, skip)); i = skip; continue
        if table[i] in categories - {"Physiology or", "Economic"}:
            starts.append((i, table[i], i + 1)); i += 1; continue
        i += 1
    if not starts:
        return None
    prefix = flatten(" ".join(lines[:heading]))
    atoms = split_explicit_boundaries([prefix]) if prefix else []
    atoms.append("Nobel Prizes 2026 table columns: Category | Laureate(s) | Institution / Country of Winners | Contribution")
    for position, (start, category, after) in enumerate(starts):
        stop = starts[position + 1][0] if position + 1 < len(starts) else len(table)
        atoms.append(f"Nobel category: {category} | Laureates, institutions and contribution: {flatten(' '.join(table[after:stop]))}")
    suffix = "\n".join(lines[end:])
    return atoms, suffix


def parse_classical_language_centres(text: str) -> tuple[list[str], str] | None:
    lines = [flatten(line) for line in text.splitlines()]
    header = next((i for i in range(len(lines) - 2) if lines[i : i + 3] == ["Classical language", "Centre of Excellence at", "State"]), None)
    if header is None:
        return None
    end = next((i for i in range(header + 3, len(lines)) if lines[i].startswith("5th Kautilya Economic Conclave")), len(lines))
    data = lines[header + 3 : end]
    languages = {"Assamese", "Bengali", "Marathi", "Pali", "Prakrit"}
    starts = [i for i, line in enumerate(data) if line in languages]
    if not starts:
        return None
    prefix = flatten(" ".join(lines[:header]))
    atoms = split_explicit_boundaries([prefix]) if prefix else []
    atoms.append("Classical language Centres of Excellence table columns: Classical language | Centre of Excellence at | State")
    for position, start in enumerate(starts):
        stop = starts[position + 1] if position + 1 < len(starts) else len(data)
        row = [value for value in data[start + 1 : stop] if value]
        if len(row) >= 2:
            atoms.append(f"Language: {data[start]} | Centre of Excellence: {row[0]} | State: {row[1]}")
    return atoms, "\n".join(lines[end:])


def parse_gdp_growth_table(text: str) -> tuple[list[str], str] | None:
    lines = [flatten(line) for line in text.splitlines()]
    heading = next((i for i, line in enumerate(lines) if line.startswith("Real GDP growth at constant market prices")), None)
    if heading is None:
        return None
    calendar = next((i for i in range(heading + 1, len(lines)) if lines[i] == "Calendar year basis"), None)
    fiscal = next((i for i in range(heading + 1, len(lines)) if lines[i] == "Fiscal year basis"), None)
    if calendar is None or fiscal is None:
        return None
    narrative = next((i for i in range(fiscal + 1, len(lines)) if lines[i].startswith("World Bank expects industry and services growth")), len(lines))
    prefix = flatten(" ".join(lines[:heading]))
    atoms = split_explicit_boundaries([prefix]) if prefix else []

    def rows_for_basis(start: int, end: int, basis: str, years: tuple[str, ...]) -> None:
        year_start = start + 1
        labels = lines[year_start : year_start + len(years)]
        atoms.append(f"Real GDP growth at constant market prices (percent) | {basis} columns: " + " | ".join(labels))
        region_lines = lines[year_start + len(years) : end]
        i = 0
        while i < len(region_lines):
            country = region_lines[i]
            values = region_lines[i + 1 : i + 1 + len(years)]
            if len(values) != len(years):
                break
            atoms.append(f"{basis} GDP growth | Region/country: {country} | " + " | ".join(f"{year}: {value}" for year, value in zip(years, values)))
            i += 1 + len(years)

    rows_for_basis(calendar, fiscal, "Calendar year basis", ("2025", "2026 (f)", "2027 (f)", "2028 (f)"))
    rows_for_basis(fiscal, narrative, "Fiscal year basis", ("24/25", "25/26 (f)", "26/27 (f)", "27/28 (f)"))
    return atoms, "\n".join(lines[narrative:])


def parse_shabari_gmark_facts(text: str) -> tuple[list[str], str] | None:
    lines = [flatten(line) for line in text.splitlines()]
    start = next((i for i, line in enumerate(lines) if line.startswith("13. Shabari Naturals Wins Japan’s G-Mark")), None)
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("14. Two New Wildlife Sanctuaries")), len(lines)) if start is not None else None
    if start is None or end is None:
        return None
    prefix = flatten(" ".join(lines[:start]))
    atoms = split_explicit_boundaries([prefix]) if prefix else []
    facts = lines[start + 1 : end]
    fact_start = [i for i, line in enumerate(facts) if re.match(r"^(?:Shabari Naturals|Awarded by|Packaging art forms on Shabari Naturals|Managed by|STFDC Managing Director|Impact):", line)]
    atoms.append(lines[start])
    for position, fact in enumerate(fact_start):
        stop = fact_start[position + 1] if position + 1 < len(fact_start) else len(facts)
        atoms.append("Shabari Naturals G-Mark award | " + flatten(" ".join(facts[fact:stop])))
    return atoms, "\n".join(lines[end:])


def parse_magsaysay_awards(text: str) -> tuple[list[str], str] | None:
    lines = [flatten(line) for line in text.splitlines()]
    title = next((i for i, line in enumerate(lines) if line.startswith("The Ramon Magsaysay Award (Asian Nobel Prize) 2026")), None)
    if title is None:
        return None
    header = next((i for i in range(title + 1, len(lines) - 3) if lines[i : i + 4] == ["Name", "Country", "Year", "Category"]), None)
    if header is None:
        return None
    end = next((i for i in range(header + 4, len(lines)) if lines[i] == "Tell me more:"), len(lines))
    rows = lines[header + 4 : end]
    names = {"Bo Kyi", "Runa Khan", "Tommy Koh"}
    starts = [i for i, line in enumerate(rows) if line in names]
    if not starts:
        return None
    prefix = flatten(" ".join(lines[:title]))
    atoms = split_explicit_boundaries([prefix]) if prefix else []
    intro = flatten(" ".join(lines[title:header]))
    atoms.append(intro + " | Table columns: Name | Country | Year | Category")
    for position, start in enumerate(starts):
        stop = starts[position + 1] if position + 1 < len(starts) else len(rows)
        atoms.append("Ramon Magsaysay Award recipient: " + flatten(" ".join(rows[start:stop])))
    suffix = "\n".join(lines[end:])
    return atoms, suffix


def parse_messi_achievements(text: str) -> tuple[list[str], str] | None:
    lines = [flatten(line) for line in text.splitlines()]
    heading = next((i for i, line in enumerate(lines) if line == "Messi’s key achievements:"), None)
    if heading is None:
        return None
    header = next((i for i in range(heading + 1, len(lines) - 1) if lines[i] == "Category" and lines[i + 1] == "Achievements"), None)
    if header is None:
        return None
    end = next((i for i in range(header + 2, len(lines)) if lines[i] == "Knowledge Nuggets:"), len(lines))
    rows = lines[header + 2 : end]
    categories = {"Argentina", "Barcelona", "Inter Miami", "Individual"}
    starts = [i for i, line in enumerate(rows) if line in categories]
    if not starts:
        return None
    prefix = flatten(" ".join(lines[:heading]))
    atoms = split_explicit_boundaries([prefix]) if prefix else []
    atoms.append("Messi’s key achievements table columns: Category | Achievements")
    for position, start in enumerate(starts):
        stop = starts[position + 1] if position + 1 < len(starts) else len(rows)
        atoms.append(f"Messi category: {rows[start]} | Achievements: {flatten(' '.join(rows[start + 1:stop]))}")
    return atoms, "\n".join(lines[end:])


def parse_national_sports_awards(text: str) -> tuple[list[str], str] | None:
    marker = re.search(r"Winners:\s*S\.No\.\s*Category\s+Winner\s+Sport", text, re.IGNORECASE)
    if marker is None:
        return None
    body = text[marker.end():]
    labels = (
        "Major Dhyan Chand Khel Ratna Award", "Arjuna Award (Lifetime)", "Arjuna Award",
        "Dronacharya Award (Regular)", "Dronacharya Award (Lifetime)", "Rashtriya Khel Protsahan Puraskar",
    )
    pattern = re.compile("|".join(re.escape(label) for label in sorted(labels, key=len, reverse=True)), re.IGNORECASE)
    starts = list(pattern.finditer(body))
    if not starts:
        return None
    prefix = flatten(text[:marker.start()])
    atoms = split_explicit_boundaries([prefix]) if prefix else []
    atoms.append("Winners: National Sports Awards table columns: S.No. | Category | Winner | Sport")
    atoms.append("National Sports Awards table columns: S.No. | Category | Winner | Sport")
    for position, match in enumerate(starts):
        end = starts[position + 1].start() if position + 1 < len(starts) else len(body)
        value = flatten(body[match.end():end]).strip(" ;:-–—")
        atoms.append(f"Award category: {match.group(0)} | Winner and sport: {value}")
    return atoms, ""


def parse_publication_awards(text: str) -> tuple[list[str], str] | None:
    marker = re.search(r"Winners:\s*Publication Title Category Prize\s*/\s*Award", text, re.IGNORECASE)
    if marker is None:
        return None
    body = text[marker.end():]
    titles = (
        "Bharat 2026 (Hindi)", "Wings to Our Hopes – Volume 2", "Yojana – July 2026 (Hindi)",
        "Kurukshetra", "Dharti Ki Sehat", "Rangoli Roop Sur Lay Ki", "Ajkal Urdu – July 2026",
    )
    pattern = re.compile("|".join(re.escape(title) for title in sorted(titles, key=len, reverse=True)), re.IGNORECASE)
    matches = list(pattern.finditer(body))
    if not matches:
        return None
    prefix = flatten(text[:marker.start()])
    atoms = split_explicit_boundaries([prefix]) if prefix else []
    atoms.append("Winners: FIP Book Production Awards table columns: Publication Title | Category | Prize / Award")
    for position, match in enumerate(matches):
        end = matches[position + 1].start() if position + 1 < len(matches) else len(body)
        details = flatten(body[match.end():end]).strip(" ;:-–—")
        atoms.append(f"Publication: {match.group(0)} | Category and prize/award: {details}")
    return atoms, ""


def parse_ig_nobel_table(text: str) -> tuple[list[str], str] | None:
    lines = [flatten(line) for line in text.splitlines()]
    header = next((i for i in range(len(lines) - 2) if lines[i] == "Prize Category" and lines[i + 1] == "Winner(s)" and lines[i + 2] == "Achievement"), None)
    if header is None:
        return None
    end = next((i for i in range(header + 3, len(lines)) if lines[i].startswith("Giorgia Meloni Becomes Longest Serving Italian")), len(lines))
    table = lines[header + 3 : end]
    categories = {"Biology", "Biomechanics", "Chemistry", "Economics", "Medicine", "Olfaction", "Peace", "Physics", "Soil Science", "Technology"}
    starts = [i for i, line in enumerate(table) if line in categories]
    if not starts:
        return None
    prefix = flatten(" ".join(lines[:header]))
    atoms = split_explicit_boundaries([prefix]) if prefix else []
    atoms.append("Ig Nobel Prizes table columns: Prize Category | Winner(s) | Achievement")
    for position, start in enumerate(starts):
        stop = starts[position + 1] if position + 1 < len(starts) else len(table)
        atoms.append(f"Prize category: {table[start]} | Winner(s) and achievement: {flatten(' '.join(table[start + 1:stop]))}")
    return atoms, "\n".join(lines[end:])


def parse_hockey_world_cup_results(text: str) -> tuple[list[str], str] | None:
    lines = [flatten(line) for line in text.splitlines()]
    headings = ("Men's Hockey World Cup 2026", "Women's Hockey World Cup 2026")
    starts = [i for i, line in enumerate(lines) if line in headings]
    if not starts:
        return None
    end = next((i for i in range(starts[-1] + 1, len(lines)) if lines[i].startswith("6th World Nomad Games")), len(lines))
    atoms = split_explicit_boundaries([flatten(" ".join(lines[:starts[0]]))]) if flatten(" ".join(lines[:starts[0]])) else []
    for position, start in enumerate(starts):
        stop = starts[position + 1] if position + 1 < len(starts) else end
        values = [line for line in lines[start + 1 : stop] if line]
        atoms.append(f"{lines[start]} | Medal table columns: Country | Gold | Silver | Bronze")
        medals = ("Gold", "Silver", "Bronze")
        countries = []
        i = 0
        while i + 1 < len(values):
            if values[i] in medals:
                countries.append((values[i], values[i + 1])); i += 2
            else:
                i += 1
        for medal, country in countries:
            atoms.append(f"{lines[start]} | {medal}: {country}")
    return atoms, "\n".join(lines[end:])


def parse_top_rankings(text: str) -> tuple[list[str], str] | None:
    lines = [flatten(line) for line in text.splitlines()]
    header = next((i for i in range(len(lines) - 1) if lines[i] == "Rank" and lines[i + 1] == "Person/Family"), None)
    if header is None:
        return None
    end = next((i for i in range(header + 2, len(lines)) if lines[i].startswith("2026 OAG Ranking:")), len(lines))
    rows = lines[header + 2 : end]
    starts = [i for i, line in enumerate(rows) if re.fullmatch(r"\d+(?:st|nd|rd|th)", line)]
    if not starts:
        return None
    prefix = flatten(" ".join(lines[:header]))
    atoms = split_explicit_boundaries([prefix]) if prefix else []
    atoms.append("Ranked people/families table columns: Rank | Person/Family")
    for position, start in enumerate(starts):
        stop = starts[position + 1] if position + 1 < len(starts) else len(rows)
        atoms.append(f"Rank: {rows[start]} | Person/family: {flatten(' '.join(rows[start + 1:stop]))}")
    return atoms, "\n".join(lines[end:])


def parse_savings_rates(text: str) -> tuple[list[str], str] | None:
    lines = [flatten(line) for line in text.splitlines()]
    header = next((i for i in range(len(lines) - 1) if lines[i] == "Scheme" and lines[i + 1] == "Interest Rate in Q3 FY27"), None)
    if header is None:
        return None
    end = next((i for i in range(header + 2, len(lines)) if lines[i].startswith("ICICI Lombard Launches VIBE")), len(lines))
    data = [line for line in lines[header + 2 : end] if line]
    if len(data) < 2:
        return None
    prefix = flatten(" ".join(lines[:header]))
    atoms = split_explicit_boundaries([prefix]) if prefix else []
    atoms.append("Small savings schemes table columns: Scheme | Interest Rate in Q3 FY27")
    for i in range(0, len(data) - 1, 2):
        atoms.append(f"Scheme: {data[i]} | Interest rate in Q3 FY27: {data[i + 1]}")
    return atoms, "\n".join(lines[end:])


def parse_family_business_ranking(text: str) -> tuple[list[str], str] | None:
    marker = re.search(r"Hurun India Most Valuable Family Businesses Ranking 2026:\s*Rank\s+Family\s+Company\s+Value", text)
    if marker is None:
        return None
    families = (
        "Ambani Family", "Birla Family", "Jindal Family", "Bajaj Family", "Mahindra Family",
        "Anil Agarwal Family", "Murugappa Family", "Nadar Family", "Premji Family",
        "Dani Family, Choksi Family & Vakil Family",
    )
    body = text[marker.end():]
    starts = sorted(((match.start(), name, match.end()) for name in families if (match := re.search(re.escape(name), body))), key=lambda row: row[0])
    if not starts:
        return None
    prefix = flatten(text[:marker.start()])
    atoms = split_explicit_boundaries([prefix]) if prefix else []
    atoms.append("Hurun India Most Valuable Family Businesses Ranking 2026 | Columns: Rank | Family | Company | Value")
    for position, (start, family, end) in enumerate(starts):
        stop = starts[position + 1][0] if position + 1 < len(starts) else len(body)
        atoms.append(f"Family: {family} | Company and value: {flatten(body[end:stop]).strip(' ;:-')}")
    return atoms, ""


def parse_cyris_pillars(text: str) -> tuple[list[str], str] | None:
    lines = [flatten(line) for line in text.splitlines()]
    heading = next((i for i, line in enumerate(lines) if line == "Pillars of CyRIS (3):"), None)
    if heading is None:
        return None
    header = next((i for i in range(heading + 1, len(lines) - 1) if lines[i] == "Pillar" and lines[i + 1] == "Focus"), None)
    if header is None:
        return None
    end = next((i for i in range(header + 2, len(lines)) if lines[i].startswith("CyRIS: Cyber Resilience")), len(lines))
    data = lines[header + 2 : end]
    pillars = {"THINK", "INNOVATE", "DEFEND"}
    starts = [i for i, line in enumerate(data) if line in pillars]
    prefix = flatten(" ".join(lines[:heading]))
    atoms = split_explicit_boundaries([prefix]) if prefix else []
    atoms.append("Pillars of CyRIS (3) | Table columns: Pillar | Focus")
    for position, start in enumerate(starts):
        stop = starts[position + 1] if position + 1 < len(starts) else len(data)
        atoms.append(f"CyRIS pillar: {data[start]} | Focus: {flatten(' '.join(data[start + 1:stop]))}")
    return atoms, "\n".join(lines[end:])


def parse_wjp_rule_of_law(text: str) -> tuple[list[str], str] | None:
    lines = [flatten(line) for line in text.splitlines()]
    start = next((i for i, line in enumerate(lines) if line.startswith("India’s score:")), None)
    if start is None:
        return None
    top = next((i for i in range(start + 1, len(lines)) if lines[i] == "Top 10 countries:"), None)
    if top is None:
        return None
    nuggets = next((i for i in range(top + 1, len(lines)) if lines[i] == "Knowledge Nuggets:"), len(lines))
    prefix = flatten(" ".join(lines[:start]))
    atoms = split_explicit_boundaries([prefix]) if prefix else []
    atoms.append(lines[start])
    factors = next((i for i in range(start + 1, top) if lines[i].startswith("Factors (8):")), None)
    others = next((i for i in range(start + 1, top) if lines[i].startswith("Other countries’ ranks:")), None)
    if factors is not None:
        atoms.append(flatten(" ".join(lines[factors: (others if others is not None else top)])))
    if others is not None:
        atoms.append(lines[others])
    atoms.append("Top 10 countries in the World Justice Project Rule of Law Index | Columns: Rank | Country")
    country_start = next((i for i in range(top + 1, nuggets) if lines[i] == "Rank"), None)
    if country_start is not None:
        for country in [line for line in lines[country_start + 2 : nuggets] if line]:
            atoms.append(f"World Justice Project Rule of Law Index top-ten country: {country}")
    atoms.append("Knowledge Nuggets:")
    i = nuggets + 1
    while i < len(lines):
        if lines[i].startswith("WMO Released Greenhouse Gas Bulletin"):
            break
        if lines[i]:
            atoms.extend(split_explicit_boundaries([lines[i]]))
        i += 1
    return atoms, "\n".join(lines[i:])


def parse_wmo_gas_table(text: str) -> tuple[list[str], str] | None:
    lines = [flatten(line) for line in text.splitlines()]
    heading = next((i for i, line in enumerate(lines) if line.startswith("Record levels in 2025")), None)
    if heading is None:
        return None
    header = next((i for i in range(heading + 1, len(lines) - 2) if lines[i] == "Gas" and lines[i + 1] == "Concentration in 2025"), None)
    if header is None:
        return None
    rows = lines[header + 3 :]
    gases = {"Carbon dioxide (CO₂)", "Methane (CH₄)", "Nitrous oxide (N₂O)"}
    starts = [i for i, line in enumerate(rows) if line in gases]
    prefix = flatten(" ".join(lines[:heading]))
    atoms = split_explicit_boundaries([prefix]) if prefix else []
    atoms.append("Record levels in 2025 compared with pre-industrial levels in 1750 | Columns: Gas | Concentration in 2025 | Compared with 1750")
    for position, start in enumerate(starts):
        stop = starts[position + 1] if position + 1 < len(starts) else len(rows)
        values = [line for line in rows[start + 1 : stop] if line]
        if len(values) >= 2:
            atoms.append(f"Gas: {rows[start]} | Concentration in 2025: {values[0]} | Compared with 1750: {values[1]}")
    return atoms, ""


def parse_bwf_ranking_tables(text: str) -> tuple[list[str], str] | None:
    lines = [flatten(line) for line in text.splitlines()]
    top = next((i for i, line in enumerate(lines) if line == "Top ranks:"), None)
    players = next((i for i, line in enumerate(lines) if line == "Indian players:"), None)
    if top is None or players is None:
        return None
    final = next((i for i in range(players + 1, len(lines)) if lines[i].startswith("French Open Super 750 (Paris) winners:")), len(lines))
    prefix = flatten(" ".join(lines[:top]))
    atoms = split_explicit_boundaries([prefix]) if prefix else []
    top_header = next((i for i in range(top + 1, players) if lines[i] == "Category"), None)
    atoms.append("BWF top ranks table columns: Category | Rank 1")
    if top_header is not None:
        data = lines[top_header + 2 : players]
        for i in range(0, len(data) - 1, 2):
            atoms.append(f"Top rank category: {data[i]} | Rank 1: {data[i + 1]}")
    player_header = next((i for i in range(players + 1, final) if lines[i] == "Category"), None)
    atoms.append("BWF Indian players table columns: Category | Player | Rank")
    if player_header is not None:
        data = [line for line in lines[player_header + 1 : final] if line]
        categories = {"Women’s singles", "Men’s singles"}
        starts = [i for i, line in enumerate(data) if line in categories]
        for position, start in enumerate(starts):
            stop = starts[position + 1] if position + 1 < len(starts) else len(data)
            row = data[start:stop]
            player = row[1] if len(row) > 1 else ""
            rank = flatten(" ".join(row[2:]))
            atoms.append(f"Category: {row[0]} | Player: {player} | Rank: {rank}")
    suffix = "\n".join(lines[final:])
    return atoms, suffix


def parse_estics_details(text: str) -> tuple[list[str], str] | None:
    lines = [flatten(line) for line in text.splitlines()]
    heading = next((i for i, line in enumerate(lines) if line == "ESTIC 2026"), None)
    if heading is None or heading + 1 >= len(lines) or lines[heading + 1] != "Details":
        return None
    end = next((i for i in range(heading + 2, len(lines)) if lines[i].startswith("India, Canada Hold First Migration")), len(lines))
    table = lines[heading + 2 : end]
    prefix = flatten(" ".join(lines[:heading]))
    atoms = split_explicit_boundaries([prefix]) if prefix else []
    atoms.append("ESTIC 2026 details table columns: Details | Focus")
    labels = ("Venue", "Focus", "Organiser", "Organising partner")
    starts = [i for i, line in enumerate(table) if line in labels]
    for position, start in enumerate(starts):
        stop = starts[position + 1] if position + 1 < len(starts) else len(table)
        atoms.append(f"ESTIC 2026 {table[start]}: {flatten(' '.join(table[start + 1:stop]))}")
    event_start = next((i for i, line in enumerate(table) if line == "Global Connect Networking Event"), None)
    if event_start is not None:
        atoms.append("ESTIC 2026 initiative: " + flatten(" ".join(table[event_start:])))
    return atoms, "\n".join(lines[end:])


def parse_lahdc_seats(text: str) -> tuple[list[str], str] | None:
    lines = [flatten(line) for line in text.splitlines()]
    heading = next((i for i, line in enumerate(lines) if line == "Seats per council:"), None)
    if heading is None:
        return None
    page_end = next((i for i in range(heading + 1, len(lines)) if lines[i].startswith("8.")), len(lines))
    rows = [line for line in lines[heading + 1 : page_end] if line]
    prefix = flatten(" ".join(lines[:heading]))
    atoms = split_explicit_boundaries([prefix]) if prefix else []
    atoms.append("LAHDC seats per council")
    for row in rows:
        if ":" in row:
            council, seats = row.split(":", 1)
            atoms.append(f"Council: {council} | Seats: {seats.strip()}")
        elif re.match(r"^(Leh|Kargil|Sankoo|Changthang|Nubra|Sham|Zanskar|Drass):?\s+\d+", row):
            match = re.match(r"^(.*?)\s+(\d+)$", row)
            if match:
                atoms.append(f"Council: {match.group(1)} | Seats: {match.group(2)}")
            else:
                atoms.append("LAHDC seats per council: " + row)
        else:
            atoms.append("LAHDC seats per council: " + row)
    return atoms, "\n".join(lines[page_end:])


def parse_asian_para_games(text: str) -> tuple[list[str], str] | None:
    lines = [flatten(line) for line in text.splitlines()]
    heading = next((i for i, line in enumerate(lines) if line.startswith("5th Asian Para Games 2026 Held in Aichi-Nagoya")), None)
    if heading is None:
        return None
    host_header = next((i for i in range(heading + 1, len(lines) - 2) if lines[i] == "Edition" and lines[i + 1] == "Year" and lines[i + 2] == "Host"), None)
    if host_header is None:
        return None
    overall = next((i for i in range(host_header + 3, len(lines)) if lines[i] == "Overall Medal Standing:"), len(lines))
    prefix = flatten(" ".join(lines[:heading]))
    atoms = split_explicit_boundaries([prefix]) if prefix else []
    about = next((i for i in range(heading + 1, host_header) if lines[i] == "About:"), None)
    if about is not None:
        atoms.append("5th Asian Para Games 2026 | " + flatten(" ".join(lines[heading:host_header])))
    atoms.append("Past hosts of the Asian Para Games | Columns: Edition | Year | Host")
    values = lines[host_header + 3 : next((i for i in range(host_header + 3, overall) if lines[i] == "2026 Edition:"), overall)]
    i = 0
    while i + 2 < len(values):
        atoms.append(f"Asian Para Games edition: {values[i]} | Year: {values[i + 1]} | Host: {values[i + 2]}")
        i += 3
    edition = next((i for i in range(host_header + 3, overall) if lines[i] == "2026 Edition:"), None)
    if edition is not None:
        atoms.append("2026 Asian Para Games edition:")
        facts = lines[edition + 1 : overall]
        for line in facts:
            if line:
                atoms.extend(split_explicit_boundaries([line]))
    return atoms, "\n".join(lines[overall:])


def parse_para_medal_standings(text: str) -> tuple[list[str], str] | None:
    lines = [flatten(line) for line in text.splitlines()]
    heading = next((i for i, line in enumerate(lines) if line in {"Overall Medal Standing:", "Overall Medal Standings:"}), None)
    if heading is None:
        return None
    prefix = flatten(" ".join(lines[:heading]))
    atoms = split_explicit_boundaries([prefix]) if prefix else []
    rest = [line for line in lines[heading + 1 :] if line]
    # The source contains no numeric medal totals in this extracted fragment.
    atoms.append("Overall Medal Standing | Country and rank information")
    for country in rest:
        atoms.append(f"Medal standing country: {country}")
    return atoms, ""


def parse_sis_directorate_duties(text: str) -> tuple[list[str], str] | None:
    entity = "Steel Industry Safety Directorate (SISD)"
    if entity not in text or "Recommended Practices" not in text:
        return None
    start = text.find(entity)
    end = text.find("Union Minister Pralhad Joshi", start)
    if end < 0:
        end = len(text)
    duties = (
        f"{entity} will provide technical and professional support.",
        f"{entity} will oversee implementation of Council's decisions.",
        f"{entity} will undertake periodic safety audits.",
        f"{entity} will develop Steel Industry Safety Standards, Recommended Practices and Guidelines suited to Indian conditions etc.",
    )
    prefix = flatten(text[:start])
    atoms = split_explicit_boundaries([prefix]) if prefix else []
    atoms.extend(duties)
    return atoms, text[end:]


def parse_india_medal_standings_by_sport(text: str) -> tuple[list[str], str] | None:
    lines = [flatten(line) for line in text.splitlines()]
    heading = next((i for i, line in enumerate(lines) if line == "India’s Medal Standings in Each Sports:"), None)
    if heading is None:
        return None
    sport_header = next((i for i in range(heading + 1, len(lines) - 4) if lines[i : i + 5] == ["Sport", "Gold", "Silver", "Bronze", "Total"]), None)
    if sport_header is None:
        return None
    end = next((i for i in range(sport_header + 5, len(lines)) if lines[i].startswith("India’s High Achieving Sportspersons:")), len(lines))
    # The preceding overall table has only one extracted row and no medal values.
    overall_heading = next((i for i in range(heading) if lines[i] == "Country & Rank"), None)
    prefix = flatten(" ".join(lines[:overall_heading])) if overall_heading is not None else flatten(" ".join(lines[:heading]))
    atoms = split_explicit_boundaries([prefix]) if prefix else []
    if overall_heading is not None:
        overall_end = next((i for i in range(overall_heading + 1, heading) if re.match(r"^\d+\.\s+", lines[i])), None)
        if overall_end is not None:
            country = re.sub(r"^\d+\.\s+", "", lines[overall_end])
            atoms.append("Country & Rank medal table | Columns: Gold | Silver | Bronze | Total")
            atoms.append(f"Rank and country: {lines[overall_end]} | Gold: — | Silver: — | Bronze: — | Total: —")
    atoms.append("India’s Medal Standings in Each Sports | Columns: Sport | Gold | Silver | Bronze | Total")
    for sport in [line for line in lines[sport_header + 5 : end] if line]:
        atoms.append(f"Sport: {sport} | Gold: — | Silver: — | Bronze: — | Total: —")
    suffix = "\n".join(lines[end:])
    return atoms, suffix


def parse_dadasaheb_awards_table(text: str) -> tuple[list[str], str] | None:
    lines = [flatten(line) for line in text.splitlines()]
    header = next((i for i in range(len(lines) - 2) if lines[i] == "No." and lines[i + 1] == "Award Category" and lines[i + 2] == "Recipients"), None)
    if header is None:
        return None
    end = next((i for i in range(header + 3, len(lines)) if lines[i] == "Knowledge Nuggets:"), len(lines))
    data = lines[header + 3 : end]
    starts = [i for i, line in enumerate(data) if re.fullmatch(r"\d+", line)]
    if not starts:
        return None
    prefix = flatten(" ".join(lines[:header]))
    atoms = split_explicit_boundaries([prefix]) if prefix else []
    atoms.append("Dadasaheb Phalke Award table columns: No. | Award Category | Recipients")
    for position, start in enumerate(starts):
        stop = starts[position + 1] if position + 1 < len(starts) else len(data)
        atoms.append(f"Award record No. {data[start]}: {flatten(' '.join(data[start + 1:stop]))}")
    return atoms, "\n".join(lines[end:])


def parse_dubai_ai_festival(text: str) -> tuple[list[str], str] | None:
    lines = [flatten(line) for line in text.splitlines()]
    start = next((i for i, line in enumerate(lines) if line.startswith("India Showcases AI Capabilities at Dubai AI Festival")), None)
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("India–UAE–US Trilateral Talks")), None) if start is not None else None
    if start is None or end is None:
        return None
    section = lines[start:end]
    prefix = flatten(" ".join(lines[:start]))
    atoms = split_explicit_boundaries([prefix]) if prefix else []
    title = section[0]
    atoms.append(title)
    fields = ("What:", "Theme:", "Organisers:", "Pavilion facilitated by:", "TEPC:")
    starts = [i for i, line in enumerate(section[1:], start=1) if line.startswith(fields)]
    for position, field_start in enumerate(starts):
        stop = starts[position + 1] if position + 1 < len(starts) else len(section)
        atoms.append(title + " | " + flatten(" ".join(section[field_start:stop])))
    return atoms, "\n".join(lines[end:])


def parse_india_chem_facts(text: str) -> tuple[list[str], str] | None:
    lines = [flatten(line) for line in text.splitlines()]
    start = next((i for i, line in enumerate(lines) if line.startswith("What: The 14th edition of India Chem 2026")), None)
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("NAAS Represents India at 2026 Borlaug Dialogue")), None) if start is not None else None
    if start is None or end is None:
        return None
    section = lines[start:end]
    prefix = flatten(" ".join(lines[:start]))
    atoms = split_explicit_boundaries([prefix]) if prefix else []
    heading = "India Chem 2026"
    atoms.append(heading + " | " + section[0])
    labels = ("Organisers:", "Theme:", "Partner country:", "Partner states:", "Indian chemical industry projections:", "By 2030:", "By 2040:", "About BHAVYA Rasayan Scheme:")
    starts = [i for i, line in enumerate(section[1:], start=1) if line.startswith(labels)]
    for position, fact in enumerate(starts):
        stop = starts[position + 1] if position + 1 < len(starts) else len(section)
        atoms.append(heading + " | " + flatten(" ".join(section[fact:stop])))
    return atoms, "\n".join(lines[end:])


def parse_sangat_facts(text: str) -> tuple[list[str], str] | None:
    lines = [flatten(line) for line in text.splitlines()]
    start = next((i for i, line in enumerate(lines) if line == "1. SANGAT Mental Health Clubs:"), None)
    end = next((i for i in range(start + 1, len(lines)) if lines[i] == "Rajasthan"), None) if start is not None else None
    if start is None or end is None:
        return None
    prefix = flatten(" ".join(lines[:start]))
    atoms = split_explicit_boundaries([prefix]) if prefix else []
    heading = lines[start]
    facts = lines[start + 1 : end]
    label_pattern = re.compile(r"^(Coverage|Purpose|Launched under|Launch venue|Led by|Implemented by|Training):")
    starts = [i for i, line in enumerate(facts) if label_pattern.match(line)]
    atoms.append("Punjab | " + heading)
    for position, fact_start in enumerate(starts):
        stop = starts[position + 1] if position + 1 < len(starts) else len(facts)
        atoms.append("Punjab | SANGAT Mental Health Clubs | " + flatten(" ".join(facts[fact_start:stop])))
    suffix = "\n".join(lines[end:])
    return atoms, suffix


def parse_assam_civilian_awards(text: str) -> tuple[list[str], str] | None:
    lines = [flatten(line) for line in text.splitlines()]
    heading = next((i for i, line in enumerate(lines) if line == "2025 Assam State civilian award recipients:"), None)
    if heading is None:
        return None
    header = next((i for i in range(heading + 1, len(lines) - 1) if lines[i] == "Award" and lines[i + 1] == "Recipients"), None)
    if header is None:
        return None
    table_end = next((i for i in range(header + 2, len(lines)) if lines[i].startswith("Mahapurush Srimanta Sankardev Award:")), len(lines))
    table = lines[header + 2 : table_end]
    starts: list[tuple[int, int, str]] = []
    i = 0
    while i < len(table):
        if table[i].startswith("Assam Baibhav (highest civilian") and i + 1 < len(table) and table[i + 1] == "award)":
            starts.append((i, i + 2, "Assam Baibhav (highest civilian award)"))
            i += 2
        elif table[i] in {"Assam Saurav", "Assam Gaurav"}:
            starts.append((i, i + 1, table[i]))
            i += 1
        else:
            i += 1
    if not starts:
        return None
    prefix = flatten(" ".join(lines[:heading]))
    atoms = split_explicit_boundaries([prefix]) if prefix else []
    atoms.append("2025 Assam State civilian award recipients | Columns: Award | Recipients")
    for position, (start, after_category, category) in enumerate(starts):
        end = starts[position + 1][0] if position + 1 < len(starts) else len(table)
        recipient_text = flatten(" ".join(table[after_category:end]))
        recipients = [value.strip() for value in re.split(r",\s+(?=[A-Z])", recipient_text) if value.strip()]
        for recipient in recipients:
            if recipient.casefold() == "and others":
                atoms.append(f"Assam award: {category} | Additional recipients: {recipient}")
            else:
                atoms.append(f"Assam award: {category} | Recipient and role: {recipient}")
    suffix = "\n".join(lines[table_end:])
    return atoms, suffix


def parse_ashoke_honours(text: str) -> tuple[list[str], str] | None:
    lines = [flatten(line) for line in text.splitlines()]
    header = next((i for i in range(len(lines) - 1) if lines[i] == "Honour" and lines[i + 1] == "Year"), None)
    if header is None or not any("Ashoke Sen" in line for line in lines[:header]):
        return None
    table_end = next((i for i in range(header + 2, len(lines)) if lines[i].startswith("About the Oskar Klein Medal:")), len(lines))
    values = [line for line in lines[header + 2 : table_end] if line]
    prefix = flatten(" ".join(lines[:header]))
    atoms = split_explicit_boundaries([prefix]) if prefix else []
    atoms.append("Other honours received by Ashoke Sen | Columns: Honour | Year")
    for i in range(0, len(values) - 1, 2):
        atoms.append(f"Ashoke Sen honour: {values[i]} | Year: {values[i + 1]}")
    suffix = "\n".join(lines[table_end:])
    return atoms, suffix


def parse_tamil_nadu_projects(text: str) -> tuple[list[str], str] | None:
    lines = [flatten(line) for line in text.splitlines()]
    start = next((i for i, line in enumerate(lines) if line.startswith("1. Development Projects Worth Over ₹13,000 Crore")), None)
    if start is None:
        return None
    telangana = next((i for i in range(start + 1, len(lines)) if lines[i] == "Telangana"), len(lines))
    end_projects = next((i for i in range(start + 1, telangana) if lines[i].startswith("2. Text-to-Speech (TTS) Models for Sourashtra:")), telangana)
    prefix = flatten(" ".join(lines[:start]))
    atoms = split_explicit_boundaries([prefix]) if prefix else []
    project_heading = lines[start]
    atoms.append(project_heading)
    project_lines = lines[start + 1 : end_projects]
    project_starts = [
        i for i, line in enumerate(project_lines)
        if re.match(r"^(?:Sudha Gopalakrishnan Brain Centre, IIT Madras|C-STROKE|V\.O\. Chidambaranar \(VOC\) Port, Thoothukudi):", line)
    ]
    for position, project_start in enumerate(project_starts):
        stop = project_starts[position + 1] if position + 1 < len(project_starts) else len(project_lines)
        atoms.append("Tamil Nadu major project | " + flatten(" ".join(project_lines[project_start:stop])))
    tts_start = end_projects
    if tts_start < telangana:
        atoms.append(lines[tts_start])
        tts_lines = lines[tts_start + 1 : telangana]
        starts = [i for i, line in enumerate(tts_lines) if re.match(r"^(?:Developed by|Sourashtra|TTS Models \(4\)|Trained on):", line)]
        for position, fact_start in enumerate(starts):
            stop = starts[position + 1] if position + 1 < len(starts) else len(tts_lines)
            atoms.append("Tamil Nadu TTS models | " + flatten(" ".join(tts_lines[fact_start:stop])))
    suffix = "\n".join(lines[telangana:])
    return atoms, suffix


def parse_para_sport_standings(text: str) -> tuple[list[str], str] | None:
    lines = [flatten(line) for line in text.splitlines()]
    if not lines or lines[0] != "Rank" or "India’s Multiple Gold Medallists:" not in lines:
        return None
    countries_header = next((i for i, line in enumerate(lines) if line == "Country"), None)
    performance = next((i for i, line in enumerate(lines) if line == "India’s Performance:"), None)
    flagbearer_header = next((i for i, line in enumerate(lines) if line == "Indian Flagbearers:"), None)
    medals_heading = next((i for i, line in enumerate(lines) if line == "India’s Medals by Sport:"), None)
    multiple_heading = next((i for i, line in enumerate(lines) if line == "India’s Multiple Gold Medallists:"), None)
    article_tail = next((i for i, line in enumerate(lines) if line.startswith("Rohit Sharma Crosses 12,000 ODI Runs")), len(lines))
    if None in (countries_header, performance, flagbearer_header, medals_heading, multiple_heading):
        return None

    atoms = ["Asian Para Games medal standings | Columns: Rank | Country | Gold | Silver | Bronze | Total"]
    country_end = performance
    countries = [line for line in lines[countries_header + 1 : country_end] if line and line not in {"Gold", "Silver", "Bronze", "Total"}]
    for country in countries:
        atoms.append(f"Country: {country} | Rank and medal counts: —")

    ceremony = next((i for i in range(flagbearer_header + 1, len(lines)) if lines[i] == "Ceremony"), None)
    medals_end = next((i for i in range(medals_heading + 1, len(lines)) if lines[i] == "India’s Multiple Gold Medallists:"), None)
    if ceremony is not None:
        flagbearer_end = medals_heading
        atoms.append("India’s Performance: Indian Flagbearers | Columns: Ceremony | India’s flag bearer(s)")
        data = lines[ceremony + 1 : flagbearer_end]
        if data and data[0] == "India’s flag bearer(s)":
            data = data[1:]
        ceremony_starts = [i for i, line in enumerate(data) if line in {"Opening", "Closing"}]
        for position, start in enumerate(ceremony_starts):
            end = ceremony_starts[position + 1] if position + 1 < len(ceremony_starts) else len(data)
            atoms.append(f"Ceremony: {data[start]} | India’s flag bearer(s): {flatten(' '.join(data[start + 1:end]))}")

    if medals_end is not None:
        header = lines[medals_heading + 1 : medals_heading + 6]
        atoms.append("India’s Medals by Sport | Columns: " + " | ".join(header))
        sports = [line for line in lines[medals_heading + 6 : medals_end] if line]
        for sport in sports:
            atoms.append(f"Sport: {sport} | Gold: — | Silver: — | Bronze: — | Total: —")

    athlete_header = next((i for i in range(multiple_heading + 1, article_tail) if lines[i] == "Athlete"), None)
    if athlete_header is not None:
        atoms.append("India’s Multiple Gold Medallists | Columns: Athlete | Sport | Gold medal events")
        records = lines[athlete_header + 3 : article_tail]
        athlete_names = {"Sheetal Devi", "Mona Agarwal", "Nishad Kumar", "Pranav Soorma", "Simran", "Dilip Gavit"}
        starts = [i for i, line in enumerate(records) if line in athlete_names]
        for position, start in enumerate(starts):
            end = starts[position + 1] if position + 1 < len(starts) else len(records)
            row = records[start:end]
            if len(row) >= 2:
                atoms.append(f"Athlete: {row[0]} | Sport: {row[1]} | Gold medal events and achievements: {flatten(' '.join(row[2:]))}")

    suffix = "\n".join(lines[article_tail:])
    return atoms, suffix


def parse_semicolon_table(text: str, title: str | None, card_type: str | None) -> tuple[list[str], str] | None:
    title_key = (title or "").casefold()
    if card_type != "table" and not any(term in title_key for term in ("table", "medal data", "important days")):
        return None
    cells = split_semicolon_cells(text)
    labels = [normalize_table_label(cell) for cell in cells]

    person_table = parse_person_reference_table(cells)
    if person_table is not None:
        return person_table

    author_table = parse_author_reference_table(cells)
    if author_table is not None:
        return author_table, ""

    def find_header(header: tuple[str, ...]) -> int | None:
        width = len(header)
        return next((i for i in range(len(labels) - width + 1) if tuple(labels[i : i + width]) == header), None)

    header = find_header(("s no", "athlete", "event", "sport", "medal"))
    if header is not None:
        rows: list[str] = []
        index = header + 5
        while index + 3 < len(cells) and labels[index + 3] in {"gold", "silver", "bronze"}:
            athlete, event, sport, medal = cells[index : index + 4]
            rows.append(f"S.No.: — | Athlete: {athlete} | Event: {event} | Sport: {sport} | Medal: {medal}")
            index += 4
        if rows:
            return rows, "; ".join(cells[:header] + cells[index:])

    header = find_header(("athlete", "event", "sport", "medal"))
    if header is not None:
        rows = []
        index = header + 4
        while index + 3 < len(cells) and labels[index + 3] in {"gold", "silver", "bronze"}:
            athlete, event, sport, medal = cells[index : index + 4]
            rows.append(f"Athlete: {athlete} | Event: {event} | Sport: {sport} | Medal: {medal}")
            index += 4
        if rows:
            return rows, "; ".join(cells[:header] + cells[index:])

    header = find_header(("s no", "category", "winner", "sport"))
    if header is not None:
        categories = ("arjuna award", "dronacharya award", "rashtriya khel protsahan puraskar", "major dhyan chand khel ratna")
        rows = []
        index = header + 4
        while index + 2 < len(cells) and any(labels[index].startswith(category) for category in categories):
            category, winner, sport = cells[index : index + 3]
            rows.append(f"S.No.: — | Category: {category} | Winner: {winner} | Sport: {sport}")
            index += 3
        if rows:
            return rows, "; ".join(cells[:header] + cells[index:])

    header = find_header(("sector", "champion organization s"))
    if header is not None:
        sectors = {
            "banking financial services", "oil gas energy", "it software development",
            "infrastructure construction", "automotive", "diversified conglomerates",
            "retail consumer durables", "metals mining", "fmcg", "agriculture allied",
            "healthcare", "pharmaceutical",
        }
        rows = []
        index = header + 2
        while index + 1 < len(cells) and labels[index] in sectors:
            sector = cells[index]
            index += 1
            values = [cells[index]]
            index += 1
            while index < len(cells) and cells[index].lstrip().startswith(("•", "▪", "◦")):
                values.append(cells[index])
                index += 1
            rows.append(f"Sector: {sector} | Champion Organization(s): {'; '.join(values)}")
        if rows:
            return rows, "; ".join(cells[:header] + cells[index:])

    header = find_header(("rank", "country", "gold", "silver", "bronze", "total"))
    if header is not None:
        stop_terms = ("commonwealth games 2026", "sport", "india s medallists", "s no")
        rows = []
        index = header + 6
        while index < len(cells) and labels[index] not in {"rank", "country", "gold", "sport", "total"}:
            if any(labels[index].startswith(term) for term in stop_terms):
                break
            country = cells[index]
            rows.append(f"Rank: — | Country: {country} | Gold: — | Silver: — | Bronze: — | Total: —")
            index += 1
        if rows:
            return rows, "; ".join(cells[:header] + cells[index:])

    header = find_header(("sport", "gold", "silver", "bronze", "total"))
    if header is not None:
        stop_terms = ("india s medallists", "s no", "athlete", "commonwealth games 2026")
        rows = []
        index = header + 5
        while index < len(cells):
            value = cells[index]
            if labels[index] in {"sport", "gold", "silver", "bronze"} or any(labels[index].startswith(term) for term in stop_terms):
                break
            if normalize_table_label(value) == "total":
                rows.append("Sport: Total | Gold: — | Silver: — | Bronze: — | Total: —")
                index += 1
                continue
            rows.append(f"Sport: {value} | Gold: — | Silver: — | Bronze: — | Total: —")
            index += 1
        if rows:
            return rows, "; ".join(cells[:header] + cells[index:])
    return None


def parse_cwg_medallists(text: str) -> tuple[list[str], str] | None:
    """Turn a flattened Commonwealth Games athlete table into self-labelled rows."""
    marker = re.search(r"India's medallists from CWG 2026", text, re.IGNORECASE)
    if marker is None:
        return None
    header = re.search(r"S\.\s*No\.\s*Athlete\s+Event\s+Sport\s+Medal", text[marker.end():], re.IGNORECASE)
    if header is None:
        return None
    header_start = marker.end() + header.start()
    table_start = marker.end() + header.end()
    end_match = re.search(r"Star Performers of India\s*:", text[table_start:], re.IGNORECASE)
    table_end = table_start + end_match.start() if end_match else len(text)
    table_text = text[table_start:table_end]
    gender_starts = list(re.finditer(r"\b(?:Men's|Women's)\b", table_text, re.IGNORECASE))
    rows: list[str] = []
    previous_end = 0
    for position, gender in enumerate(gender_starts):
        next_start = gender_starts[position + 1].start() if position + 1 < len(gender_starts) else len(table_text)
        before = table_text[previous_end:gender.start()]
        before = re.sub(r"(?:S\.\s*No\.\s*)?Athlete\s+Event\s+Sport\s+Medal", " ", before, flags=re.IGNORECASE)
        before = re.sub(r"\bS\.\s*No\.\b", " ", before, flags=re.IGNORECASE)
        athlete = flatten(before).strip(" .;,:-")
        event_and_result = table_text[gender.start():next_start]
        result = re.match(
            r"(?:Men's|Women's)\s+(?P<event>.+?)\s+(?P<sport>Para\s+powerlifting|Para\s+athletics|Weightlifting|Athletics|Athetics|Judo|Boxing)\s+(?P<medal>Gold|Silver|Bronze)\b",
            flatten(event_and_result),
            re.IGNORECASE,
        )
        if not athlete or result is None:
            continue
        gender_text = gender.group(0)
        event = f"{gender_text} {result.group('event')}"
        sport = result.group("sport")
        medal = result.group("medal")
        rows.append(f"Athlete: {athlete} | Event: {event} | Sport: {sport} | Medal: {medal}")
        previous_end = gender.start() + result.end()
    if not rows:
        return None

    context = "India's medallists from CWG 2026 | Columns: S. No. | Athlete | Event | Sport | Medal"
    repeated_headers = max(1, len(re.findall(r"S\.\s*No\.", text[marker.end():table_end], re.IGNORECASE)))
    prefix = flatten(text[:header_start]).strip()
    prefix_atoms = split_explicit_boundaries([prefix]) if prefix else []
    suffix = text[table_end:]
    return prefix_atoms + [context] * repeated_headers + rows, suffix


def parse_cwg_medal_tally(text: str) -> tuple[list[str], str] | None:
    tally_match = re.search(r"Commonwealth Games 2026 Medal Tally", text, re.IGNORECASE)
    sports_match = re.search(r"Commonwealth Games 2026:\s*India's medal table by sport", text, re.IGNORECASE)
    athletes_match = re.search(r"India's medallists from CWG 2026", text, re.IGNORECASE)
    if tally_match is None or sports_match is None or athletes_match is None or not (tally_match.start() < sports_match.start() < athletes_match.start()):
        return None
    countries = (
        "Australia", "England", "Canada", "India", "Scotland", "New Zealand", "Nigeria", "Jamaica", "Wales", "Malaysia",
        "South Africa", "Northern Ireland", "Kenya", "Cyprus", "Mauritius", "Cameroon", "Jersey", "Samoa", "Sri Lanka",
        "Bahamas", "Fiji", "Isle of Man", "British Virgin Islands", "Dominica", "Grenada", "Trinidad and Tobago", "Uganda",
        "Singapore", "Namibia", "Ghana", "Barbados", "Guernsey", "Lesotho", "Nauru", "Zambia", "Bermuda", "Gabon",
        "Malta", "Norfolk Island", "Pakistan", "Papua New Guinea", "Rwanda", "The Gambia", "Tonga", "Tuvalu",
    )
    prefix = flatten(text[:tally_match.start()])
    atoms = split_explicit_boundaries([prefix]) if prefix else []
    atoms.append("Commonwealth Games 2026 Medal Tally | Columns: Rank | Country | Gold | Silver | Bronze | Total")
    atoms.append("Commonwealth Games 2026 Medal Tally | Columns: Rank | Country | Gold | Silver | Bronze | Total")
    atoms.extend(f"Commonwealth Games 2026 medal tally | Country: {country} | Rank and medal counts: —" for country in countries)
    atoms.append("Commonwealth Games 2026: India's medal table by sport | Columns: Sport | Gold | Silver | Bronze | Total")
    atoms.append("Commonwealth Games 2026: India's medal table by sport | Columns: Sport | Gold | Silver | Bronze | Total")
    sports = ("Boxing", "Para athletics", "Judo", "Weightlifting", "Athletics", "Para powerlifting", "Total")
    atoms.extend(f"Commonwealth Games 2026 medal table by sport | Sport: {sport} | Gold, silver, bronze and total: —" for sport in sports)
    suffix = text[athletes_match.start():]
    return atoms, suffix


def _split_marked_lines(lines: list[str]) -> list[str] | None:
    marked = [bool(MARKER_PATTERN.match(line)) for line in lines]
    if len(lines) >= 2 and sum(marked) >= 2 and sum(marked) / len(lines) >= 0.6:
        return [flatten(line) for line in lines if flatten(line)]
    return None


def split_explicit_boundaries(parts: list[str]) -> list[str]:
    result: list[str] = []
    for part in parts:
        for semicolon_part in split_semicolons(part):
            result.extend(split_sentences(semicolon_part))
    return [flatten(fragment) for fragment in result if flatten(fragment)]


def atomic_text_segments(text: str, card_type: str | None = None, title: str | None = None) -> list[str]:
    """Split text at explicit list, table, semicolon, and sentence boundaries."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    if not normalized.strip():
        return []

    appointments = parse_appointments_table(normalized)
    if appointments is not None:
        rows, tail = appointments
        return rows + (atomic_text_segments(tail, card_type, title) if tail else [])
    pmis_awards = parse_pmis_awards(flatten(normalized))
    if pmis_awards is not None:
        rows, tail = pmis_awards
        return rows + (atomic_text_segments(tail, card_type, title) if tail else [])

    for table_parser in (
        parse_sansad_awards, parse_earthshot_table, parse_wildlife_photographers,
        parse_country_practices_table, parse_urban_mobility_awards, parse_services_trade_tables,
        parse_emmy_table, parse_qs_asia_mba_table, parse_cwg_medal_tally,
        parse_bhashini_facts, parse_asian_games_tables, parse_aiicaine_facts, parse_hurun_women_leaders,
        parse_aguf_award_table, parse_forbes_bank_table, parse_sangat_facts, parse_assam_civilian_awards,
        parse_ashoke_honours, parse_tamil_nadu_projects, parse_para_sport_standings, parse_natgeo_destinations,
        parse_nobel_prizes_table, parse_classical_language_centres, parse_gdp_growth_table,
        parse_shabari_gmark_facts, parse_magsaysay_awards, parse_messi_achievements,
        parse_national_sports_awards, parse_publication_awards, parse_ig_nobel_table,
        parse_hockey_world_cup_results, parse_top_rankings, parse_savings_rates,
        parse_family_business_ranking, parse_cyris_pillars, parse_wjp_rule_of_law, parse_wmo_gas_table,
        parse_bwf_ranking_tables, parse_estics_details, parse_lahdc_seats, parse_asian_para_games,
        parse_para_medal_standings,
    ):
        parsed_table = table_parser(normalized)
        if parsed_table is not None:
            rows, tail = parsed_table
            return rows + (atomic_text_segments(tail, card_type, title) if tail else [])

    cwg_rows = parse_cwg_medallists(flatten(normalized))
    if cwg_rows is not None:
        rows, tail = cwg_rows
        return rows + (atomic_text_segments(tail, card_type, title) if tail else [])

    multiline_dates = parse_multiline_date_table(normalized)
    if multiline_dates is not None:
        rows, tail = multiline_dates
        return rows + (atomic_text_segments(tail, card_type, title) if tail else [])
    semicolon_dates = parse_semicolon_date_table(normalized)
    if semicolon_dates is not None:
        rows, tail = semicolon_dates
        return rows + (atomic_text_segments(tail, card_type, title) if tail else [])

    structured_table = parse_semicolon_table(normalized, title, card_type)
    if structured_table is not None:
        rows, tail = structured_table
        return rows + (atomic_text_segments(tail, card_type, title) if tail else [])

    entities = split_entity_records(flatten(normalized), title)
    if entities is not None:
        return entities

    table_rows = markdown_table_atoms(normalized)
    if table_rows is not None:
        return [flatten(row) for row in table_rows if flatten(row)]

    lines = normalized.split("\n")
    nonempty_lines = [line.strip() for line in lines if line.strip()]
    if len(nonempty_lines) > 1:
        marked = _split_marked_lines(nonempty_lines)
        if marked is not None:
            return split_explicit_boundaries(marked)
        if card_type == "table":
            return [flatten(line) for line in nonempty_lines if flatten(line)]
        if card_type == "list":
            return split_explicit_boundaries(nonempty_lines)

    # Blank lines mark paragraph boundaries; single newlines in prose are PDF wrapping.
    paragraphs = [flatten(group) for group in re.split(r"\n\s*\n+", normalized) if flatten(group)]
    if not paragraphs:
        paragraphs = [flatten(normalized)]

    return split_explicit_boundaries(paragraphs)


def is_qa_card(card: dict[str, Any]) -> bool:
    if card.get("type") == "question" or card.get("question") or card.get("answer"):
        return True
    content = card.get("content", "")
    return bool(re.search(r"\[[A-Ea-e]\]", content) and ANSWER_MARKER_PATTERN.search(content))


def split_multiple_qa_units(text: str) -> list[tuple[str, str | None, str | None]] | None:
    """Split page-extracted MCQ bundles while keeping each option set with its solution."""
    normalized = flatten(text)
    parts = QUESTION_MARKER_PATTERN.split(normalized)
    if len(parts) <= 1:
        return None
    if len(parts) == 2:
        # A number of PDF pages begin with the previous question's options,
        # then continue with one or more explicitly marked Q.) blocks.
        prefix = flatten(parts[0])
        if not prefix or not re.search(r"\[[A-Ea-e]\]", prefix):
            return None

    units: list[tuple[str, str | None, str | None]] = []
    for part in parts:
        part = flatten(part)
        if not part:
            continue
        answer_match = ANSWER_MARKER_PATTERN.search(part)
        if answer_match:
            prompt = flatten(part[: answer_match.start()])
            answer = flatten(part[answer_match.start() :])
            if prompt:
                units.append((prompt, prompt, answer))
            else:
                # Some PDFs begin with the previous question's options and solution.
                units.append((answer, None, None))
        else:
            units.append((part, part if "Q" in part[:5].upper() else None, None))
    return units or None


def metadata_for(card: dict[str, Any]) -> dict[str, Any]:
    allowed = ("category", "title", "type", "source", "tags", "difficulty", "date")
    return {key: copy.deepcopy(card[key]) for key in allowed if key in card}


def atom_payloads(card: dict[str, Any]) -> list[tuple[str, str, str | None, str | None]]:
    """Return (atomField, one-line content) payloads in stable source-field order."""
    card_type = card.get("type")
    if is_qa_card(card):
        # Prompt, choices, and answer are one indivisible recall unit.
        content = flatten(card.get("content", ""))
        if not content and card.get("question"):
            content = flatten(card["question"])
        if not content and card.get("answer"):
            content = flatten(card["answer"])
        multi_units = split_multiple_qa_units(content)
        if multi_units is None:
            question = flatten(card["question"]) if card.get("question") else None
            if question and question.casefold() in content.casefold():
                question = None
            answer = flatten(card["answer"]) if card.get("answer") else None
            payloads = [("question", content, question, answer)]
        else:
            payloads = [
                ("question", prompt, None if question and question.casefold() in prompt.casefold() else question, answer)
                for prompt, question, answer in multi_units
            ]
            source_answer = flatten(card["answer"]) if card.get("answer") else ""
            if source_answer:
                parsed_answers = " ".join(answer or "" for _, _, answer in multi_units)
                if word_counter(source_answer) - word_counter(parsed_answers):
                    last_field, last_prompt, last_question, _ = payloads[-1]
                    payloads[-1] = (last_field, last_prompt, last_question, source_answer)
    else:
        content_atoms = atomic_text_segments(card.get("content", ""), card_type, card.get("title"))
        payloads = [("content", value, None, None) for value in content_atoms]
        if not payloads:
            payloads = [("content", "", None, None)]
        if card.get("question"):
            payloads.extend(("question", value, None, None) for value in atomic_text_segments(card["question"], card_type))
        if card.get("answer"):
            payloads.extend(("answer", value, None, None) for value in atomic_text_segments(card["answer"], card_type))

    for highlight in card.get("highlights", []) or []:
        if isinstance(highlight, str):
            payloads.extend(("highlight", value, None, None) for value in atomic_text_segments(highlight, card_type))
    explanation = card.get("explanation")
    if isinstance(explanation, str) and explanation.strip():
        payloads.extend(("explanation", value, None, None) for value in atomic_text_segments(explanation, card_type))

    return payloads or [("content", "", None, None)]


def atomize_source_card(card: dict[str, Any]) -> list[dict[str, Any]]:
    if not isinstance(card, dict) or not isinstance(card.get("id"), str) or not card.get("id"):
        raise ValueError("Every source card must have a non-empty string id.")
    if not isinstance(card.get("category"), str) or not isinstance(card.get("content"), str):
        raise ValueError(f"Source card {card.get('id')!r} needs string category and content values.")

    payloads = atom_payloads(card)
    base = metadata_for(card)
    count = len(payloads)
    atoms: list[dict[str, Any]] = []
    for index, (atom_field, content, question_override, answer_override) in enumerate(payloads, start=1):
        atom_id = card["id"] if index == 1 else f"{card['id']}__atom_{index:03d}"
        atom = {"id": atom_id, **copy.deepcopy(base), "content": flatten(content)}
        if atom_field == "question" and is_qa_card(card):
            if question_override is not None:
                atom["question"] = question_override
            if answer_override is not None:
                atom["answer"] = answer_override
        atom["sourceCardId"] = card["id"]
        atom["atomField"] = atom_field
        atom["atomIndex"] = index
        atom["atomCount"] = count
        atoms.append(atom)
    return atoms


def word_counter(text: str) -> Counter[str]:
    return Counter(token.casefold() for token in WORD_PATTERN.findall(text))


def source_text_for_field(card: dict[str, Any], field: str) -> str:
    value = card.get(field)
    if isinstance(value, list):
        return " ".join(item for item in value if isinstance(item, str))
    return value if isinstance(value, str) else ""


def validate_transformation(
    document: dict[str, Any], originals: list[dict[str, Any]], expected_atoms: list[dict[str, Any]], filename: str
) -> None:
    if document.get("sourceCards") != originals:
        raise ValueError(f"{filename}: sourceCards differs from the original source-card snapshots.")
    if document.get("cards") != expected_atoms:
        raise ValueError(f"{filename}: cards do not match the deterministic atomic transformation.")

    categories = document.get("categories")
    if not isinstance(categories, list):
        raise ValueError(f"{filename}: categories must remain an array.")
    category_ids = {item.get("id") for item in categories if isinstance(item, dict)}
    ids = [atom.get("id") for atom in expected_atoms]
    if len(ids) != len(set(ids)):
        raise ValueError(f"{filename}: generated card IDs are not unique.")

    grouped: dict[str, list[dict[str, Any]]] = {}
    for atom in expected_atoms:
        grouped.setdefault(atom["sourceCardId"], []).append(atom)
        if atom.get("category") not in category_ids:
            raise ValueError(f"{filename}: atom {atom['id']} references a missing category.")
        for field in ("content", "question", "answer", "explanation"):
            value = atom.get(field)
            if isinstance(value, str) and ("\n" in value or "\r" in value):
                raise ValueError(f"{filename}: {field} on {atom['id']} contains a line break.")
        highlights = atom.get("highlights")
        if isinstance(highlights, list) and any("\n" in value or "\r" in value for value in highlights):
            raise ValueError(f"{filename}: highlight on {atom['id']} contains a line break.")

    source_ids: set[str] = set()
    for original in originals:
        source_id = original["id"]
        source_ids.add(source_id)
        linked = grouped.get(source_id, [])
        if not linked:
            raise ValueError(f"{filename}: no generated atom links to source card {source_id}.")
        count = len(linked)
        if [atom["atomIndex"] for atom in linked] != list(range(1, count + 1)):
            raise ValueError(f"{filename}: atom indices are not contiguous for {source_id}.")
        if any(atom["atomCount"] != count for atom in linked):
            raise ValueError(f"{filename}: atomCount mismatch for {source_id}.")
        if linked[0]["id"] != source_id:
            raise ValueError(f"{filename}: first atom does not preserve source ID {source_id}.")
        for index, atom in enumerate(linked[1:], start=2):
            if atom["id"] != f"{source_id}__atom_{index:03d}":
                raise ValueError(f"{filename}: unexpected atom ID for {source_id} at index {index}.")
        if any(atom.get("title") != original.get("title") for atom in linked):
            raise ValueError(f"{filename}: title context changed for source card {source_id}.")

        # Every user-facing word from every source text field must be present in
        # the linked atoms. Exact punctuation/spacing is guaranteed by sourceCards.
        generated_text = " ".join(
            [atom.get("content", "") for atom in linked]
            + [atom.get("question", "") for atom in linked]
            + [atom.get("answer", "") for atom in linked]
        )
        generated_words = word_counter(generated_text)
        for field in TEXT_FIELDS:
            source_value = source_text_for_field(original, field)
            if source_value:
                missing = word_counter(source_value) - generated_words
                if missing:
                    raise ValueError(f"{filename}: text coverage loss in {field} for {source_id}: {dict(missing)}")

    if source_ids != set(grouped):
        raise ValueError(f"{filename}: generated atoms include an unknown sourceCardId.")


def transform_document(document: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    if not isinstance(document, dict) or not isinstance(document.get("categories"), list):
        raise ValueError("Expected a document with a categories array.")
    originals_value = document.get("sourceCards", document.get("cards"))
    if not isinstance(originals_value, list):
        raise ValueError("Expected cards or sourceCards to be an array.")
    originals = copy.deepcopy(originals_value)
    atoms = [atom for card in originals for atom in atomize_source_card(card)]
    result = copy.deepcopy(document)
    result["cards"] = atoms
    result["sourceCards"] = originals
    validate_transformation(result, originals, atoms, "document")
    return result, originals


def run(mode: str) -> int:
    files = sorted(DATA_DIR.glob("*.json"))
    if not files:
        raise ValueError(f"No JSON files found in {DATA_DIR}.")

    rows: list[tuple[str, int, int]] = []
    errors: list[str] = []
    for path in files:
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(document, dict):
                raise ValueError("Top-level JSON value must be an object.")
            # sourceCards is authoritative after the first run; otherwise cards
            # are the current original source snapshot.
            originals = copy.deepcopy(document.get("sourceCards", document.get("cards")))
            expected = [atom for card in originals for atom in atomize_source_card(card)]
            output = copy.deepcopy(document)
            output["cards"] = expected
            output["sourceCards"] = originals
            validate_transformation(output, originals, expected, path.name)

            if mode == "check":
                if "sourceCards" not in document:
                    raise ValueError("not transformed: sourceCards is missing.")
                validate_transformation(document, originals, expected, path.name)
            elif mode == "write":
                path.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            rows.append((path.name, len(originals), len(expected)))
        except Exception as error:  # report all failing files in one run
            errors.append(f"{path.name}: {error}")

    for name, originals_count, atoms_count in rows:
        print(f"{name}: {originals_count} source cards -> {atoms_count} atomic cards")
    if errors:
        for error in errors:
            print(f"ERROR {error}", file=sys.stderr)
        return 1
    total_originals = sum(row[1] for row in rows)
    total_atoms = sum(row[2] for row in rows)
    action = {"write": "Transformed", "dry-run": "Would transform", "check": "Verified"}[mode]
    print(f"{action} {len(rows)} files: {total_originals} source cards, {total_atoms} atoms.")
    print("Checks passed: exact source snapshots, provenance coverage, stable IDs/counts, categories, and single-line text.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--dry-run", action="store_true", help="report planned atom counts without writing")
    modes.add_argument("--check", action="store_true", help="verify files already contain the reproducible transform")
    arguments = parser.parse_args()
    mode = "check" if arguments.check else "dry-run" if arguments.dry_run else "write"
    return run(mode)


if __name__ == "__main__":
    raise SystemExit(main())
