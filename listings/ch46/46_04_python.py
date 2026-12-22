@dataclass
class ParseQuality:
    chars_per_page: float
    alpha_ratio: float          # letters / all characters
    mean_sentence_len: float
    dictionary_hit_rate: float  # fraction of tokens in a common word list

def gate(q: ParseQuality, page_count: int) -> Verdict:
    if q.chars_per_page < 120:
        return Verdict.NEEDS_OCR
    if q.alpha_ratio < 0.55:
        return Verdict.QUARANTINE      # likely binary garbage or a bad table
    if q.dictionary_hit_rate < 0.60:
        return Verdict.QUARANTINE      # column interleaving looks like this
    if q.mean_sentence_len > 180:
        return Verdict.REVIEW          # probably lost its line breaks
    return Verdict.OK
