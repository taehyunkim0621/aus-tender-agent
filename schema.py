"""Allowed values and validation for what the LLM returns.

The LLM may only produce summary, category and tags. Everything else
(id, agency, supplier, value, dates) is copied from the source data.
"""
import re

TAGS = (
    # type of work
    "new-build", "refurbishment", "maintenance", "demolition",
    # services
    "design-engineering", "project-management", "facilities-management",
    # trades and systems
    "electrical", "plumbing-hvac", "fire-safety", "structural",
    "civil-works", "landscaping",
    # sector
    "defence", "residential", "health-education", "parks-environment",
    # fallback
    "general",
)

CATEGORIES = (
    "Building maintenance",
    "Construction works",
    "Professional services",
    "Civil and infrastructure",
    "Other",
)

# A sector tag on an open tender is kept only if one of these whole words is in
# its title, agency or category names. The model tends to guess sectors.
SECTOR_WORDS = {
    "defence": ("defence", "military", "army", "navy"),
    "residential": ("residential", "housing", "homes", "dwellings", "tenancies"),
    "health-education": ("health", "hospital", "medical", "school", "schools",
                         "education", "university", "tafe"),
    "parks-environment": ("parks", "parkland", "environment", "environmental",
                          "conservation", "forest"),
}

MAX_TAGS = 4
MAX_SUMMARY_CHARS = 600

# The same rules written as a JSON schema (useful for documenting the contract
# and for asking an API for structured output). validate_llm_output below is
# what actually enforces them, so no extra library is needed.
LLM_OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string", "minLength": 1, "maxLength": MAX_SUMMARY_CHARS},
        "category": {"enum": list(CATEGORIES)},
        # Either ["general"] alone, or 1-4 different tags from the other 17.
        "tags": {
            "anyOf": [
                {
                    "type": "array",
                    "items": {"enum": ["general"]},
                    "minItems": 1,
                    "maxItems": 1,
                },
                {
                    "type": "array",
                    "items": {"enum": [tag for tag in TAGS if tag != "general"]},
                    "minItems": 1,
                    "maxItems": MAX_TAGS,
                    "uniqueItems": True,
                },
            ]
        },
    },
    "required": ["summary", "category", "tags"],
    "additionalProperties": False,
}


def validate_llm_output(llm_output: object) -> dict:
    """Input:  llm_output - the model's reply after JSON parsing (could be anything)
    Output: clean dict with summary (str), category (str) and tags (list of str)
    Raises ValueError if the reply breaks any rule.
    """
    if not isinstance(llm_output, dict):
        raise ValueError("output is not an object")

    unexpected_keys = set(llm_output) - set(LLM_OUTPUT_SCHEMA["properties"])
    if unexpected_keys:
        raise ValueError(f"unexpected keys: {sorted(unexpected_keys)}")

    summary = llm_output.get("summary")
    if not isinstance(summary, str) or not summary.strip():
        raise ValueError("summary must be a non-empty string")
    if len(summary) > MAX_SUMMARY_CHARS:
        raise ValueError(f"summary longer than {MAX_SUMMARY_CHARS} characters")

    category = llm_output.get("category")
    if category not in CATEGORIES:
        raise ValueError(f"category not allowed: {category!r}")

    tags = llm_output.get("tags")
    # The model sometimes repeats a tag. A repeat adds nothing, so drop it
    # (keeping the order) before checking the rules.
    if isinstance(tags, list) and all(isinstance(tag, str) for tag in tags):
        tags = list(dict.fromkeys(tags))
    if not isinstance(tags, list) or not 1 <= len(tags) <= MAX_TAGS:
        raise ValueError(f"tags must be a list of 1 to {MAX_TAGS} items")
    for tag in tags:
        if tag not in TAGS:
            raise ValueError(f"tag not allowed: {tag!r}")
    if "general" in tags and len(tags) > 1:
        raise ValueError('"general" is a fallback and must be the only tag')

    return {"summary": summary.strip(), "category": category, "tags": tags}


def drop_unsupported_sector_tags(tags: list[str], source_text: str) -> list[str]:
    """Input:  tags - validated tags from the model
            source_text - the notice's title, agency and category names
    Output: the tags without sectors the text never mentions, or ["general"]
            if none are left
    """
    words_in_text = set(re.findall(r"[a-z]+", source_text.lower()))
    kept_tags = [tag for tag in tags
                 if tag not in SECTOR_WORDS or words_in_text & set(SECTOR_WORDS[tag])]
    return kept_tags or ["general"]
