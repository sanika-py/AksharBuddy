"""Conservative surface checks in addition to the semantic validator."""
import re
import unicodedata
from collections import Counter

# Changes to instructions, direction and qualifications are costly even when
# sentence embeddings are similar. Prefer abstention for ambiguous rewrites.
_PROTECTED = {
    "en": ("retain", "keep", "save", "submit", "send", "publish", "return",
           "include", "exclude", "before", "after", "until", "unless", "only",
           "original", "must", "may", "should", "shall", "you", "we", "they"),
    "hi": ("पहले", "बाद", "केवल", "सिर्फ", "मूल", "लाना", "देना", "लेना", "होगा", "होंगे"),
    "mr": ("आधी", "नंतर", "फक्त", "मूळ", "द्यावे", "ठेवावी", "करावा"),
}


def words(text):
    return re.findall(r"[\w\u0900-\u0963]+", unicodedata.normalize("NFC", text).casefold())


def protected(text, language):
    if language == "hi":
        # Both phrases mean to obtain permission. Do not confuse this
        # source-based lexical simplification with changing give to take.
        text = re.sub(r"(?<!\S)अनुमति प्राप्त करना(?=\s|[।.,]|$)", "अनुमति लेना", text)
    terms = set(_PROTECTED.get(language, ()))
    return Counter(w for w in words(text) if w in terms)


def longest(text):
    return max(len(s.split()) for s in re.split(r"(?<!\d)[.!?।]+(?:\s|$)", text))


def risk(source, output, language):
    if protected(source, language) != protected(output, language):
        return "instruction_changed"
    # Preserve acronyms, mixed-case IDs and likely proper nouns inside sentences.
    names = re.findall(r"\b[A-Z]{2,}\b|(?<=\s)[A-Z][a-z]+\b", source)
    output_words = words(output)
    if any(name not in output_words for name in map(str.lower, names)
           if name not in {"the", "this", "that", "he", "she", "it", "they", "we", "you"}):
        return "name_changed"
    if words(source) == words(output) and longest(output) >= longest(source):
        return "cosmetic_change"
    if longest(source) >= 16 and longest(output) >= longest(source):
        # A same-length substitution of equally long words has little evidence
        # of improvement. Count grapheme bases rather than Devanagari marks.
        def burden(text):
            return sum(max(0, sum(ch.isalpha() for ch in w) - 5) for w in words(text))
        if burden(output) >= burden(source):
            return "no_readability_gain"
    return None


_CONNECTORS = {
    "en": r"(?:;\s+|,\s+and\s+)(?=(?:he|she|we|you|they|it)\s)",
    "hi": r"\s+और\s+(?=(?:उन्हें|वे|वह|आप|हम|उन्होंने)\s)",
    "mr": r"\s+आणि\s+(?=(?:त्यांना|त्यांनी|तो|ती|ते|आम्ही|तुम्ही)\s)",
}


def split_coordination(source, language):
    """Only split explicit subjects. Avoid quoted, conditional or scoped lists."""
    if (language not in _CONNECTORS or len(source.split()) < 14
            or re.search(r'[()\[\]“”"‘’|:₹$]|\b(if|unless|either|neither|whether|said|that)\b|(?<!\S)(?:यदि|अगर|जर|तर)\s', source, re.I)):
        return None
    parts = re.split(_CONNECTORS[language], source)
    if len(parts) != 2 or min(len(p.split()) for p in parts) < 4:
        return None
    left, right = parts
    return left + ("। " if language == "hi" else ". ") + right[0].upper() + right[1:]
