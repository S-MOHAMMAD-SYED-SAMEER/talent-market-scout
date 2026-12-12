"""Checks skills against the posting text and merges spelling variants. No LLM."""

import re
from collections import Counter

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
    "GCP": ["googlecloud", "googlecloudplatform"],
    "Azure": ["microsoftazure", "msazure"],
    "Excel": ["msexcel", "microsoftexcel", "advancedexcel", "advancedmsexcel", "excelskills"],
    "Power BI": ["mspowerbi", "microsoftpowerbi"],
    "SQL Server": ["mssql", "microsoftsqlserver", "mssqlserver"],
    "Machine Learning": ["ml"],
    "CI/CD": ["cicdpipelines"],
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


def is_in_posting(skill: str, posting: Posting) -> bool:
    """True if the skill is written in the posting as a whole word."""
    text = f"{posting['title']}\n{posting['description']}".lower()
    words = r"\s+".join(re.escape(word) for word in skill.lower().split())
    return bool(words) and re.search(rf"(?<!\w){words}(?!\w)", text) is not None


def count_skills(skills_per_posting: list[list[str]]) -> list[tuple[str, int]]:
    """(skill, number of postings), most requested first. Each posting counts once per skill."""
    postings_with, spellings = Counter(), {}
    for skills in skills_per_posting:
        keys = set()
        for skill in skills:
            key = merged_key(skill)
            if key:
                keys.add(key)
                spellings.setdefault(key, Counter())[skill.strip()] += 1
        postings_with.update(keys)
    ranked = sorted(postings_with.items(), key=lambda item: (-item[1], item[0]))
    return [(DISPLAY_NAME.get(key) or spellings[key].most_common(1)[0][0], count) for key, count in ranked]


def count_postings_with_any(skills_per_posting: list[list[str]], wanted: list[str]) -> int:
    """How many postings ask for at least one of the wanted skills."""
    keys = {merged_key(skill) for skill in wanted}
    return sum(any(merged_key(skill) in keys for skill in skills) for skills in skills_per_posting)
