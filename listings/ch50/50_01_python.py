EXTRACT = """From the passages below, extract every span that bears on the
question. Copy spans VERBATIM. Do not paraphrase, do not merge spans, do
not add connecting words. If nothing bears on the question, return an
empty list.

Question: {question}
Passages:
{passages}

Return JSON: [{{"doc_id": ..., "span": "...verbatim..."}}]"""
