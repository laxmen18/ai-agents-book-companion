class Abstention(Enum):
    NOT_IN_CORPUS      = "the corpus does not cover this"
    AMBIGUOUS_QUESTION = "the question has more than one reading"
    CONFLICTING        = "sources disagree and I cannot resolve it"  # section 49.7
    INSUFFICIENT       = "I found partial information only"
    OUT_OF_SCOPE       = "this is outside what I am for"
