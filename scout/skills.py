"""Finds and counts skills in the posting texts. The LLM names the skills; nothing here uses an LLM."""

import re
from collections import Counter
from itertools import chain

from scout.state import Posting

# Variants that differ by more than spaces, dashes or upper/lower case.
MERGE = {
    "PostgreSQL": ["postgres", "postgre", "psql"],
    "JavaScript": ["js"],
    "TypeScript": ["ts"],
    "Node.js": ["node", "nodejs"],
    "React": ["reactjs"],
    "Angular": ["angularjs"],
    "Vue": ["vuejs"],
    "Go": ["golang"],
    ".NET": ["dotnet", "netframework", "netcore"],
    "Kubernetes": ["k8s"],
    "AWS": ["amazonwebservices"],
    "BigQuery": ["googlebigquery"],
    "GCP": ["googlecloud", "googlecloudplatform"],
    "Azure": ["microsoftazure", "msazure"],
    "Excel": ["msexcel", "microsoftexcel", "advancedexcel", "advancedmsexcel", "excelskills"],
    "Power BI": ["mspowerbi", "microsoftpowerbi"],
    "SQL Server": ["mssql", "microsoftsqlserver", "mssqlserver"],
    "Machine Learning": ["ml"],
    "CI/CD": ["cicdpipelines", "cicdpipeline", "continuousintegration", "continuousdelivery", "continuousdeployment"],
    "REST API": ["rest", "restapis", "restfulapis", "restfulapi", "restful"],
}


def skill_key(skill: str) -> str:
    """'Power-BI', 'PowerBI' and 'power bi' -> 'powerbi'. Keeps + and # for C++ and C#."""
    return re.sub(r"[^a-z0-9+#]", "", skill.lower())


def merged_key(skill: str) -> str:
    """The same key for all variants: 'Postgres' and 'PostgreSQL' -> 'postgresql'."""
    return CANONICAL_KEY.get(skill_key(skill), skill_key(skill))


DISPLAY_NAME = {skill_key(name): name for name in MERGE}
CANONICAL_KEY = {variant: skill_key(name) for name, variants in MERGE.items() for variant in variants}


# Names of 1 or 2 letters are everywhere in normal text ("R&D"), so only these longer forms count.
SAFE_SHORT_FORMS = {
    "go": ["golang", "go programming", "go language"],
    "r": ["r programming", "r language", "rstudio"],
    "c": ["c programming", "c language"],
}  # fmt: skip
# Also ordinary English words: "Excel" is a skill, "grow and excel" is not. A capital letter decides.
ORDINARY_WORDS = {
    "access", "chef", "excel", "express", "flask", "oracle", "outlook", "react", "rest", "rust", "salt", "spark",
    "spring", "swift", "teams", "word",
}  # fmt: skip


def find_written(name: str, text: str) -> list[str]:
    """Every place where the text has this name as whole words, in any case: 'power bi' finds 'Power-BI'."""
    words = [re.escape(word) for word in re.split(r"[\s/-]+", name) if word]
    if not words:
        return []
    return re.findall(rf"(?<!\w){r'[\s/-]*'.join(words)}(?![\w+#])", text, re.IGNORECASE)


def full_text(posting: Posting) -> str:
    return f"{posting['title']}\n{posting['description']}"


def text_without_employer(posting: Posting) -> str:
    """'Employer: Amazon Web Services, Inc.' does not ask for AWS skills."""
    employer = posting["company"].split(",")[0].strip()  # without ", Inc."
    return re.sub(rf"(?<!\w){re.escape(employer)}(?!\w)", " ", full_text(posting), flags=re.IGNORECASE)


def is_mentioned(name: str, text: str) -> bool:
    """True if the text surely means this skill. Careful with short names and ordinary words."""
    if len(name) <= 2 and name.lower() != "c#":  # nothing else is written like C#
        return any(find_written(form, text) for form in SAFE_SHORT_FORMS.get(name.lower(), []))
    found = find_written(name, text)
    if name.lower() in ORDINARY_WORDS:
        return any(written[0].isupper() for written in found)
    return bool(found)


def names_to_find(listed: dict[str, list[str]], aliases: list[dict]) -> dict[str, Counter]:
    """For each skill the LLM listed: every way to write it. The key is the merged name."""
    names = {}
    for skill in chain.from_iterable(listed.values()):
        if key := merged_key(skill):
            names.setdefault(key, Counter())[skill.strip()] += 1

    claimed_by = {}  # alias -> the skills it was given for
    for item in aliases:
        if (key := merged_key(item["name"])) in names:
            for alias in item["aliases"]:
                claimed_by.setdefault(alias.strip().lower(), set()).add(key)
    own_names = set(names)
    for alias, keys in claimed_by.items():
        # An alias that fits two skills, or is a skill itself, would mix up the counts.
        if len(keys) == 1 and merged_key(alias) not in own_names - keys:
            names[keys.pop()][alias] += 0  # 0: look for it, but never use it as the display name
    return names


def find_skills(postings: list[Posting], listed: dict[str, list[str]], aliases: list[dict]) -> dict[str, list[str]]:
    """Posting id -> its skills. A skill counts if its name or an alias is in the text, OR the LLM listed it there."""
    names = names_to_find(listed, aliases)
    display = {key: DISPLAY_NAME.get(key) or spellings.most_common(1)[0][0] for key, spellings in names.items()}
    found = {}
    for posting in postings:
        text = text_without_employer(posting)
        listed_here = {merged_key(skill) for skill in listed.get(posting["id"], [])}
        found[posting["id"]] = [
            display[key]
            for key, spellings in names.items()
            if key in listed_here or any(is_mentioned(name, text) for name in [display[key], *spellings])
        ]
    return found


def count_skills(found: dict[str, list[str]], listed: dict[str, list[str]]) -> list[tuple[str, int]]:
    """(skill, number of postings), most requested first. In a tie, the one the LLM listed more often."""
    counts = Counter(chain.from_iterable(found.values()))
    times_listed = Counter(merged_key(skill) for skill in chain.from_iterable(listed.values()))
    return sorted(counts.items(), key=lambda item: (-item[1], -times_listed[merged_key(item[0])], item[0].lower()))
