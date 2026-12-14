from collections import Counter, defaultdict

from backend.brief import JobPosting, SkillCount
from backend.skills import dedupe_posting_skills


def merge_skill_counts(
    postings: list[JobPosting],
    posting_skills: dict[str, list[str]],
) -> tuple[list[SkillCount], dict[str, int], dict[str, list[str]]]:
    unique_ids: list[str] = []
    seen_ids: set[str] = set()
    for posting in postings:
        if posting.source_id not in seen_ids:
            seen_ids.add(posting.source_id)
            unique_ids.append(posting.source_id)

    posting_count = len(unique_ids)
    # First pass: determine canonical casing per lowercase key across batches.
    label_votes: dict[str, Counter[str]] = defaultdict(Counter)
    cleaned_per_posting: dict[str, list[str]] = {}
    for source_id in unique_ids:
        skills = dedupe_posting_skills(posting_skills.get(source_id, []))
        cleaned_per_posting[source_id] = skills
        for skill in skills:
            label_votes[skill.casefold()][skill] += 1

    canonical_labels = {
        key: sorted(votes.items(), key=lambda item: (-item[1], item[0]))[0][0]
        for key, votes in label_votes.items()
    }

    counts: Counter[str] = Counter()
    normalized_by_posting: dict[str, list[str]] = {}
    for source_id in unique_ids:
        unique_skills = sorted(
            {canonical_labels[skill.casefold()] for skill in cleaned_per_posting[source_id]},
            key=lambda item: (item.casefold(), item),
        )
        normalized_by_posting[source_id] = unique_skills
        counts.update(unique_skills)

    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0].casefold()))
    skill_counts = [
        SkillCount(
            skill=skill,
            count=count,
            share=round(count / posting_count, 4) if posting_count else 0.0,
        )
        for skill, count in ranked
    ]
    return skill_counts, dict(ranked), normalized_by_posting
