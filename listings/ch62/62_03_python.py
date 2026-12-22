def sanitise(page: FetchedPage) -> str:
    text = extract_visible_text(page)             # what a human would see
    text = strip_invisible_unicode(text)          # tag chars, zero-width
    text = neutralise_role_markers(text, DEPLOYMENT_DELIMITERS)
    return collapse_whitespace(text)
