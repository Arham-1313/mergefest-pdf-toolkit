import unicodedata

# The Latin ligatures of Unicode's presentation forms: ﬀ ﬁ ﬂ ﬃ ﬄ ﬅ ﬆ. Word and
# LaTeX draw "fi" and "fl" as one of these, and that's what a PDF's text then has.
LIGATURES = {code: unicodedata.normalize("NFKC", chr(code)) for code in range(0xFB00, 0xFB07)}


def split_ligatures(text):
    """The text with each ligature written as its letters: "ﬁne" as "fine".

    Only the ligatures are changed. NFKC on the whole text would do it too,
    but it also turns "m²" into "m2" and "½" into "1⁄2".
    """
    return text.translate(LIGATURES)
