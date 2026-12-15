"""Linguistic guardrails, discourse marker filtering, and character name validation."""

import re

# Comprehensive stopword list for closed-class words, discourse markers, connectives,
# pronouns, prepositions, and adverbs that must never be treated as candidate character names.
DISCOURSE_AND_GRAMMAR_STOPWORDS: frozenset[str] = frozenset(
    {
        # Demonstratives & Pronouns
        "that",
        "this",
        "these",
        "those",
        "it",
        "its",
        "itself",
        "he",
        "him",
        "his",
        "himself",
        "she",
        "her",
        "hers",
        "herself",
        "they",
        "them",
        "their",
        "theirs",
        "themselves",
        "we",
        "us",
        "our",
        "ours",
        "ourselves",
        "you",
        "your",
        "yours",
        "yourself",
        "yourselves",
        "i",
        "me",
        "my",
        "mine",
        "myself",
        "who",
        "whom",
        "whose",
        "which",
        "what",
        "whatever",
        "whoever",
        "whomever",
        "whichever",
        # Indefinite & Quantifiers
        "someone",
        "somebody",
        "something",
        "everyone",
        "everybody",
        "everything",
        "anyone",
        "anybody",
        "anything",
        "no one",
        "nobody",
        "nothing",
        "none",
        "all",
        "both",
        "neither",
        "either",
        "each",
        "every",
        "some",
        "any",
        "few",
        "many",
        "several",
        "much",
        "more",
        "most",
        "other",
        "others",
        "another",
        "one",
        "ones",
        # Discourse Connectives & Transitional Adverbs
        "having",
        "being",
        "so",
        "as",
        "then",
        "now",
        "thus",
        "still",
        "yet",
        "again",
        "instead",
        "meanwhile",
        "afterward",
        "afterwards",
        "finally",
        "suddenly",
        "later",
        "once",
        "never",
        "always",
        "often",
        "sometimes",
        "seldom",
        "rarely",
        "just",
        "only",
        "even",
        "already",
        "soon",
        "well",
        "indeed",
        "surely",
        "certainly",
        "perhaps",
        "maybe",
        "possibly",
        "probably",
        "actually",
        "honestly",
        "clearly",
        "obviously",
        "furthermore",
        "moreover",
        "nevertheless",
        "nonetheless",
        "however",
        "therefore",
        "consequently",
        "besides",
        "likewise",
        "similarly",
        "though",
        "although",
        "whereas",
        "while",
        "since",
        "because",
        "further",
        "hence",
        "forth",
        "anyway",
        "anyhow",
        # Prepositions, Locatives & Directionals
        "there",
        "here",
        "where",
        "wherever",
        "when",
        "whenever",
        "how",
        "why",
        "before",
        "after",
        "during",
        "through",
        "across",
        "along",
        "behind",
        "beyond",
        "inside",
        "outside",
        "above",
        "below",
        "under",
        "over",
        "between",
        "among",
        "against",
        "without",
        "within",
        "about",
        "around",
        "into",
        "onto",
        "upon",
        "towards",
        "toward",
        "from",
        "with",
        # Common English words/verbs/articles/conjunctions that can appear adjacent to speech verbs in non-speech contexts
        "the",
        "a",
        "an",
        "if",
        "and",
        "or",
        "but",
        "nor",
        "for",
        "such",
        "same",
        "true",
        "false",
        "yes",
        "no",
        "not",
        "like",
        "unlike",
        "said",
        "replied",
        "asked",
        "told",
        "saying",
        "speaking",
    }
)

# Multi-word discourse idioms that start with a capital letter in prose
DISCOURSE_IDIOMS: frozenset[str] = frozenset(
    {
        "that said",
        "having said that",
        "having said this",
        "with that said",
        "with this said",
        "as said",
        "so said",
        "all said and done",
        "in that case",
        "at that moment",
        "at this moment",
        "at the same time",
        "on the contrary",
        "in fact",
        "as a matter of fact",
        "for example",
        "for instance",
        "to be honest",
        "frankly speaking",
        "generally speaking",
        "all in all",
        "in addition",
        "as well",
        "once upon a time",
    }
)

# Bare vocatives, honorifics, titles of address, and generic descriptors that cannot stand alone
# as canonical character names unless attached to a proper noun (e.g. "Doctor Watson" is valid,
# but "Doctor" alone or "Young master" alone is an addressee or generic category).
GENERIC_TITLES_OF_ADDRESS: frozenset[str] = frozenset(
    {
        # Social / Noble / Feudal / Xianxia Honorifics
        "young master",
        "old master",
        "great master",
        "grandmaster",
        "young miss",
        "old miss",
        "young lady",
        "old lady",
        "senior brother",
        "senior sister",
        "junior brother",
        "junior sister",
        "martial brother",
        "martial sister",
        "sect master",
        "clan master",
        "patriarch",
        "matriarch",
        "daoist",
        "fellow daoist",
        "cultivator",
        "senior",
        "junior",
        # Feudal & Royal Address
        "my lord",
        "milord",
        "my lady",
        "milady",
        "your grace",
        "his grace",
        "her grace",
        "your majesty",
        "his majesty",
        "her majesty",
        "your highness",
        "his highness",
        "her highness",
        "your honor",
        "your excellency",
        "sire",
        # Kinship / Family terms used alone
        "father",
        "mother",
        "dad",
        "mom",
        "brother",
        "sister",
        "uncle",
        "aunt",
        "grandfather",
        "grandmother",
        "grandpa",
        "grandma",
        "son",
        "daughter",
        "cousin",
        "nephew",
        "niece",
        # Common Roles / Occupations used as bare titles
        "doctor",
        "doc",
        "physician",
        "nurse",
        "healer",
        "officer",
        "guard",
        "guardsman",
        "soldier",
        "knight",
        "captain",
        "commander",
        "lieutenant",
        "general",
        "chief",
        "leader",
        "butler",
        "servant",
        "maid",
        "attendant",
        "waiter",
        "waitress",
        "bartender",
        "innkeeper",
        "shopkeeper",
        "merchant",
        "driver",
        "coachman",
        "priest",
        "pastor",
        "monk",
        "abbot",
        "pope",
        "bishop",
        "teacher",
        "professor",
        "master",
        "mistress",
        # Generic Vocatives & Age/Sex Descriptors
        "sir",
        "madam",
        "ma'am",
        "mister",
        "miss",
        "boy",
        "girl",
        "kid",
        "child",
        "lad",
        "lass",
        "babe",
        "baby",
        "old man",
        "old woman",
        "stranger",
        "traveler",
        "wanderer",
        "villain",
        "bastard",
        "fool",
        "idiot",
        "monster",
    }
)

# Speech verbs for dialogue attribution in narrative context
SPEECH_VERBS = (
    r"said|replied|asked|answered|spoke|chanted|whispered|shouted|murmured|muttered|cried|warned|"
    r"sighed|laughed|chuckled|yelled|demanded|gasped|groaned|growled|snapped|breathed|"
    r"called|screamed|hissed|sneered|inquired|exclaimed|uttered|explained|added|continued|"
    r"blurted|mumbled|scoffed|responded|recounted|snorted|joked|grumbled|commented|"
    r"interrupted|stated|declared|proclaimed|told|remarked|retorted|teased|insisted|"
    r"admitted|agreed|confirmed|denied|suggested|urged|pleaded|begged|roared|barked|"
    r"bellowed|shrieked|sobbed|stammered|stuttered|quipped|reminded|greeted|mocked|"
    r"commanded|ordered|instructed|announced|reported|informed|revealed|confessed|"
    r"concluded|mused|pondered|wondered|recited|hummed"
)

# Speech and narrative action verbs that must NEVER appear as standalone words inside a character name or alias
ATTRIBUTION_CLAUSE_VERBS: frozenset[str] = frozenset(
    {
        "said",
        "replied",
        "asked",
        "answered",
        "spoke",
        "chanted",
        "whispered",
        "shouted",
        "murmured",
        "muttered",
        "muttering",
        "cried",
        "warned",
        "sighed",
        "laughed",
        "chuckled",
        "yelled",
        "demanded",
        "gasped",
        "groaned",
        "growled",
        "snapped",
        "breathed",
        "called",
        "screamed",
        "hissed",
        "sneered",
        "inquired",
        "exclaimed",
        "uttered",
        "explained",
        "added",
        "continued",
        "blurted",
        "mumbled",
        "scoffed",
        "responded",
        "recounted",
        "snorted",
        "joked",
        "grumbled",
        "commented",
        "interrupted",
        "stated",
        "declared",
        "proclaimed",
        "told",
        "remarked",
        "retorted",
        "teased",
        "insisted",
        "admitted",
        "agreed",
        "confirmed",
        "denied",
        "suggested",
        "urged",
        "pleaded",
        "begged",
        "roared",
        "barked",
        "bellowed",
        "shrieked",
        "sobbed",
        "stammered",
        "stuttered",
        "quipped",
        "reminded",
        "greeted",
        "mocked",
        "commanded",
        "ordered",
        "instructed",
        "announced",
        "reported",
        "informed",
        "revealed",
        "confessed",
        "concluded",
        "mused",
        "pondered",
        "wondered",
        "recited",
        "hummed",
        "saying",
        "speaking",
        "asking",
        "replying",
        "nodded",
        "smiled",
        "frowned",
        "smirked",
        "shrugged",
        "trembled",
        "paused",
        "glanced",
        "stared",
        "coughed",
        "panted",
        "became",
        "turned",
        "looked",
        "walked",
        "stood",
        "pointed",
        "waved",
    }
)

# Pronouns and possessive determiners that cannot begin a valid canonical character name
PRONOUN_STARTERS: frozenset[str] = frozenset(
    {
        "he",
        "she",
        "they",
        "it",
        "i",
        "we",
        "you",
        "his",
        "her",
        "their",
        "my",
        "our",
        "your",
        "him",
        "them",
    }
)

# Generic indefinite/demonstrative openings that indicate an unnamed description rather than a proper name
GENERIC_DESCRIPTOR_PREFIXES: tuple[str, ...] = (
    "the same ",
    "the few ",
    "the other ",
    "the elderly ",
    "the middle-aged ",
    "the man",
    "the woman",
    "the boy",
    "the girl",
    "the tall ",
    "the short ",
    "the stout ",
    "a man",
    "a woman",
    "a boy",
    "a girl",
    "a young ",
    "an old ",
)


def is_invalid_character_name(name: str | None) -> bool:
    """
    Determine if a candidate name is linguistically invalid as a canonical character or alias.

    Catches discourse markers ('That', 'Having'), pronouns ('He', 'She'),
    bare vocatives/honorifics ('Young master', 'Sir', 'My Lord'),
    raw attribution clauses ('she spoke', 'Klein asked.', 'After a few seconds, he said'),
    generic unnamed descriptors ('the bartender', 'The elderly voice', 'stout man'),
    grammatical connectives, punctuation debris, or leaked dialogue fragments.
    """
    if not name:
        return True

    raw_stripped = name.strip()
    if not raw_stripped:
        return True

    # Reject strings containing commas, ellipses, clause terminators, or formatting control chars
    # Check BEFORE stripping trailing punctuation so clauses like "while muttering," or "Klein asked." are caught
    if (
        any(char in raw_stripped for char in (",", "!", "?", ";", ":", "\n", "\t", "…"))
        or "..." in raw_stripped
    ):
        return True

    cleaned = raw_stripped.strip("\"'“”‘’[](){}:;,.-")
    if not cleaned or len(cleaned) <= 1:
        return True

    # Must contain at least one alphabetic character
    if not re.search(r"[a-zA-Z]", cleaned):
        return True

    # Reject all-lowercase strings (real proper names, titles, and codenames always have capitalization)
    if not any(ch.isupper() for ch in cleaned):
        return True

    # Reject strings starting with a lowercase article (e.g. "the Apothecary", "the Elf Queen", "a gathering member")
    if re.match(r"^(?:the|a|an)\s+", cleaned):
        return True

    # If period exists, verify that every period belongs to an approved abbreviation or initial
    if "." in raw_stripped:
        # Strip legitimate title abbreviations and single-letter initials (e.g., "Dr.", "Mr.", "St.", "D.", "V.")
        stripped_dots = re.sub(r"\b(?:Dr|Mr|Mrs|Ms|Prof|St)\.", "", raw_stripped)
        stripped_dots = re.sub(r"\b[A-Za-z]\.", "", stripped_dots)
        if "." in stripped_dots:
            # Remaining periods indicate sentence fragments, ellipses, or prose sentences (e.g. "Klein asked.")
            return True

    # Reject overly long phrases (character names shouldn't exceed 4 words)
    words = cleaned.split()
    if len(words) > 4:
        return True

    cleaned_lower = cleaned.lower()

    # Reject generic voice descriptors (e.g. "The elderly voice", "A gentle female voice")
    if words[-1].lower().strip(".,'’") == "voice":
        return True

    # Reject generic unnamed descriptor openings (e.g. "The same Mandated Punisher", "The few Mandated Punishers")
    if any(cleaned_lower.startswith(pref) for pref in GENERIC_DESCRIPTOR_PREFIXES):
        return True

    # 1. Exact match on discourse/grammar stopwords or closed-class words
    if cleaned_lower in DISCOURSE_AND_GRAMMAR_STOPWORDS:
        return True

    # 2. Check multi-word discourse idioms (e.g. "that said", "having said", "as such")
    if cleaned_lower in DISCOURSE_IDIOMS:
        return True

    # 3. Check bare vocatives, generic honorifics, and social titles without a proper noun
    if cleaned_lower in GENERIC_TITLES_OF_ADDRESS:
        return True

    # 4. Reject if starts with a pronoun/possessive (e.g. "she spoke", "he sincerely chanted", "his adjutant")
    if words[0].lower() in PRONOUN_STARTERS:
        return True

    # 5. Reject if any word is a speech/narrative attribution verb (e.g. "Klein asked", "slowly said", "Dunn nodded")
    if any(w.lower().strip(".,'’") in ATTRIBUTION_CLAUSE_VERBS for w in words):
        return True

    # 6. Check if all words in the candidate are stopwords or common speech verbs
    if all(w.lower() in DISCOURSE_AND_GRAMMAR_STOPWORDS for w in words):
        return True

    return False


COMMON_FEMALE_TITLES: frozenset[str] = frozenset(
    {
        "mrs.",
        "ms.",
        "miss",
        "lady",
        "madam",
        "madame",
        "duchess",
        "princess",
        "queen",
        "empress",
        "baroness",
        "countess",
        "sister",
        "mother",
        "aunt",
        "grandmother",
        "dame",
        "maiden",
        "goddess",
        "priestess",
    }
)

COMMON_MALE_TITLES: frozenset[str] = frozenset(
    {
        "mr.",
        "lord",
        "sir",
        "duke",
        "prince",
        "king",
        "emperor",
        "baron",
        "count",
        "brother",
        "father",
        "uncle",
        "grandfather",
        "patriarch",
    }
)

COMMON_FEMALE_FIRST_NAMES: frozenset[str] = frozenset(
    {
        "mara",
        "elena",
        "clara",
        "sarah",
        "mary",
        "anna",
        "alice",
        "jane",
        "june",
        "emma",
        "lucy",
        "kate",
        "delilah",
        "catherine",
        "cathrine",
        "aoife",
        "elizabeth",
        "victoria",
        "charlotte",
        "sophia",
        "isabella",
        "mia",
        "olivia",
        "amelia",
        "harper",
        "evelyn",
        "abigail",
        "emily",
        "ella",
        "avery",
        "sofia",
        "camila",
        "aria",
        "scarlett",
        "grace",
        "chloe",
        "penelope",
        "layla",
        "riley",
        "zoey",
        "nora",
        "lily",
        "eleanor",
        "hannah",
        "lillian",
        "addison",
        "aubrey",
        "ellie",
        "stella",
        "natalie",
        "zoe",
        "leah",
        "hazel",
        "violet",
        "aurora",
        "savannah",
        "audrey",
        "brooklyn",
        "bella",
        "claire",
        "skylar",
        "paisley",
        "everly",
        "caroline",
        "nova",
        "emilia",
        "kennedy",
        "samantha",
        "maya",
        "willow",
        "kinsley",
        "naomi",
        "aaliyah",
        "ariana",
        "allison",
        "gabriella",
        "madelyn",
        "cora",
        "ruby",
        "eva",
        "serenity",
        "autumn",
        "adeline",
        "hailey",
        "gianna",
        "valentina",
        "isla",
        "eliana",
        "ivy",
        "sadie",
        "piper",
        "lydia",
        "alexa",
        "josephine",
        "emery",
        "julia",
        "arianna",
        "vivian",
        "kaylee",
        "sophie",
        "brielle",
        "madeline",
        "diana",
        "katarina",
        "anastasia",
        "jessica",
        "jennifer",
        "amanda",
        "melissa",
        "stephanie",
        "rebecca",
        "laura",
        "sharon",
        "cynthia",
        "kathleen",
        "amy",
        "shirley",
        "angela",
        "helen",
        "brenda",
        "pamela",
        "nicole",
        "katherine",
        "christine",
        "debra",
        "rachel",
        "carolyn",
        "janet",
        "maria",
        "heather",
        "diane",
        "julie",
        "joyce",
        "joan",
        "kelly",
        "christina",
        "ruth",
        "judith",
        "megan",
        "andrea",
        "cheryl",
        "jacqueline",
        "martha",
        "gloria",
        "teresa",
        "ann",
        "sara",
        "madison",
        "frances",
        "jean",
        "kathryn",
        "doris",
        "judy",
        "denise",
        "amber",
        "marilyn",
        "beverly",
        "danielle",
        "theresa",
        "marie",
        "brittany",
        "rose",
        "kayla",
        "alexis",
        "lori",
        "tammy",
        "tiffany",
        "crystal",
        "monica",
        "jordana",
        # Fantasy, light novel, and international female names
        "epherene",
        "ifrin",
        "sophien",
        "yeriel",
        "sylvia",
        "louina",
        "adrienne",
        "ganesha",
        "primienne",
        "reylie",
        "lia",
        "ria",
        "yulie",
        "arlos",
        "ahra",
        "rosette",
        "vivienne",
        "celine",
        "helena",
        "helene",
        "vanessa",
        "serena",
        "freya",
        "athena",
        "theresia",
        "lucia",
        "alicia",
        "beatrice",
        "cecilia",
        "eleonora",
        "camilla",
        "claudia",
        "felicia",
        "lavinia",
        "cordelia",
        "ophelia",
        "iris",
        "daphne",
        "phoebe",
        "selene",
    }
)


def infer_name_gender(name: str | None) -> str:
    """
    Infer fallback gender ('female' or 'male') from titles, common given names, and morphological patterns.
    Used strictly as a fallback when contextual LLM inference is absent or invalid.
    """
    if not name:
        return "male"

    cleaned = name.strip()
    c_lower = cleaned.lower()

    # Check title prefix: e.g. "Lady Catherine", "Mrs. Hudson"
    if any(c_lower.startswith(t + " ") or c_lower == t for t in COMMON_FEMALE_TITLES):
        return "female"
    if any(c_lower.startswith(t + " ") or c_lower == t for t in COMMON_MALE_TITLES):
        return "male"

    # Normalize hyphens for compound names (e.g. "Yoo Ah-ra" -> "yoo", "ahra")
    words = [
        re.sub(r"[^\w]", "", w) for w in c_lower.replace("-", "").split() if re.sub(r"[^\w]", "", w)
    ]
    if not words:
        return "male"

    # Check given names or explicit feminine titles across words: e.g. "Delilah V. Rosemberg", "Evernight Goddess"
    if any(w in COMMON_FEMALE_FIRST_NAMES or w in COMMON_FEMALE_TITLES for w in words):
        return "female"

    # Feminine suffix heuristics in fantasy/novel naming (excluding masculine roots)
    first_word = words[0]
    if any(first_word.endswith(suffix) for suffix in ("ienne", "ette", "elle", "ina", "ia")):
        return "female"

    return "male"
