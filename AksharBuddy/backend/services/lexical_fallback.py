"""Small source-based alternatives for educational prose, never OCR repair."""
import re

# Fixed phrases only. Leave modality, person, tense and numeric expressions
# in place. Every alternative must still pass the normal semantic validator.
_PHRASES = {
    "en": (
        ("obtain prior authorization", "get prior permission"),
        ("obtain permission", "get permission"),
        ("obtain a copy", "get a copy"),
        ("obtain information", "get information"),
        ("in order to", "to"),
        ("at the present time", "now"),
        ("in the event that", "if"),
        ("a large number of", "many"),
        ("the commencement of", "the start of"),
        ("the conclusion of", "the end of"),
        ("examination period", "exam period"),
        ("does not entail", "does not mean"),
        ("an abdication of", "giving up"),
        ("render it intelligible", "make it understandable"),
        ("conflates", "confuses"),
        ("due to the fact that", "because"),
        ("in the absence of", "without"),
        ("prior to the start of", "before the start of"),
        ("laboratory", "lab"),
    ),
    "hi": (
        ("अनुमति प्राप्त करना", "अनुमति लेना"),
        ("अनुमति प्राप्त करने", "अनुमति लेने"),
        ("सहायता प्राप्त करना", "मदद लेना"),
        ("की सहायता से", "की मदद से"),
        ("के माध्यम से", "के जरिए"),
        ("प्रारंभ करने", "शुरू करने"),
        ("समाप्त होने", "खत्म होने"),
    ),
    "mr": (
        ("प्रवेश करण्यापूर्वी", "आत जाण्यापूर्वी"),
        ("प्रारंभापूर्वी", "सुरुवातीपूर्वी"),
        ("प्रारंभ करणे", "सुरू करणे"),
        ("साहाय्याने", "मदतीने"),
        ("सहाय्य करणे", "मदत करणे"),
        ("समाप्त झाल्यावर", "संपल्यावर"),
        ("प्राप्त करणे", "मिळवणे"),
    ),
}


# Keep the connector, both subjects and all content words. Require an
# explicit pronoun after the connector to avoid splitting noun lists.
_CONTRAST = {
    "en": re.compile(r",\s+(but|yet)\s+(?=I |he |she |it |they |we |you )"),
    "hi": re.compile(r",\s+(लेकिन|मगर|परंतु)\s+(?=हम |मैं |वह |वे |आप |यह )"),
    "mr": re.compile(r",\s+(पण|परंतु)\s+(?=मी |आम्ही |तो |ती |ते |तुम्ही )"),
}


def split_contrast(source, language):
    pattern = _CONTRAST.get(language)
    if not pattern or len(source.split()) < 10 or re.search(r"[()\[\]]", source):
        return source
    matches = list(pattern.finditer(source))
    if len(matches) != 1:
        return source
    match = matches[0]
    left, right = source[:match.start()], source[match.end():]
    if min(len(left.split()), len(right.split())) < 4:
        return source
    stop = "। " if language == "hi" else ". "
    return left + stop + match[1].capitalize() + " " + right


def alternatives(source: str, language: str):
    """Try a combined rewrite, then at most two individual changes."""
    if re.search(r'https?://|www\.|[|₹$€£“”"‘’]', source, re.I):
        return
    # Split a strong contrast only when the second clause has a subject.
    combined = re.sub(r"; rather, (?=it |they |we |he |she )", ". Instead, ", source) if language == "en" else source
    combined = split_contrast(combined, language)
    singles = [combined] if combined != source else []
    for phrase, replacement in _PHRASES.get(language, ()):
        # Whitespace/punctuation boundaries avoid splitting Devanagari marks.
        pattern = re.compile(r"(?<!\S)" + re.escape(phrase) + r"(?=$|[\s,.;:!?।])")
        changed = pattern.sub(replacement, source)
        if changed != source:
            singles.append(changed)
            combined = pattern.sub(replacement, combined)
    if combined != source:
        yield from dict.fromkeys([combined, *singles[:2]])
