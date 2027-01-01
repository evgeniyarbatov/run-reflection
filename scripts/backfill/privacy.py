from __future__ import annotations

import re

# Things a track cannot know. Local models add them anyway, and invented detail can read as private
# disclosure once published.
UNKNOWABLE = re.compile(
    r"\b(rain\w*|wind\w*|breez\w*|humid\w*|heat|hot|warm\w*|cold|cool\w*|chill\w*|fog\w*|mist\w*"
    r"|cloud\w*|storm\w*|sweat\w*|smell\w*|scent\w*|sound\w*|silen\w*|quiet\w*|nois\w*|music"
    r"|bird\w*|dog\w*|crowd\w*|traffic|people|stranger\w*|child\w*|friend\w*|family|wife|husband"
    r"|son|daughter|home|house|office|work|hotel|school|hospital|church|temple|pagoda"
    r"|heart\w*|pulse|breath\w*|lung\w*|leg|legs|muscle\w*|knee\w*|ankle\w*|injur\w*|pain\w*"
    r"|ach\w*|sick\w*|ill|illness|tired\w*|exhaust\w*|fatigue\w*|sleep\w*|medic\w*|weight"
    r"|star|stars|starlight|starlit|moon\w*|curv\w*|straight|wound|meander\w*|veer\w*|twist\w*"
    r"|smooth\w*|edge|edges|felt|feel\w*|comfort\w*|unique\w*"
    r"|struggl\w*|energy|conserv\w*|forc\w*|push\w*|effortless\w*|memor\w*|sensation\w*"
    r"|street\w*|road\w*|bridge\w*|building\w*|skyscraper\w*)\b",
    re.IGNORECASE,
)

# Allowed only when the facts given to the model mention one of the listed words.
NEEDS_SUPPORT = {
    r"river\w*|riverbank\w*": ("river",),
    r"canal\w*": ("canal",),
    r"lake\w*|pond\w*": ("lake",),
    r"sea|seaside|coast\w*|shore\w*|beach\w*|ocean\w*|wave\w*": ("sea",),
    r"water\w*": ("river", "canal", "lake", "sea"),
    r"park\w*|garden\w*": ("park",),
    r"wood|woods|woodland\w*|forest\w*|tree\w*": ("woodland",),
    r"hill\w*|climb\w*|ascen\w*|slope\w*": ("hilly", "mountainous", "rolling", "flat"),
    r"mountain\w*": ("mountainous",),
    r"dark\w*|night\w*": ("dark",),
    r"dawn|dusk|sunrise|sunset|twilight": ("twilight", "low sun"),
    r"sun|sunlight|sunlit": ("sun", "daylight"),
    r"daylight": ("daylight",),
    # Order words claim a sequence, which only an ordered fact can back up.
    r"then|finally": ("then",),
}
SENTENCE_START = re.compile(r"(?:^|[.!?:;—-]\s+|\n)[A-Z]")
CAPITALISED = re.compile(r"\b(?!I\b)[A-Z]\w*")


def problems(text: str, facts: str) -> list[str]:
    """Explain why generated text may not be published; empty when it is clean."""
    found = []
    if not text.isascii() and re.search(r"[^\x00-\x7f‘’“”—–…]", text):
        found.append("unexpected characters")
    if re.search(r"\d", text):
        found.append("contains a digit")
    if re.search(r"https?:|www\.|@", text):
        found.append("contains an address")
    starts = {match.end() - 1 for match in SENTENCE_START.finditer(text)}
    names = [m.group() for m in CAPITALISED.finditer(text) if m.start() not in starts]
    if names:
        found.append(f"contains a name: {', '.join(names)}")
    invented = [match.group() for match in UNKNOWABLE.finditer(text)]
    lowered = facts.lower()
    for words, support in NEEDS_SUPPORT.items():
        if not any(word in lowered for word in support):
            invented += re.findall(rf"\b(?:{words})\b", text, re.IGNORECASE)
    if invented:
        found.append(f"not in the facts: {', '.join(invented)}")
    return found
