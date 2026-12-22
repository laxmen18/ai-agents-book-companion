def render_web_evidence(ev: Evidence) -> str:
    return (f"<fetched_page url={ev.source.url!r} authority={ev.source.tier} "
            f"retrieved={ev.source.fetched_at}>\\n"
            f"{escape_delimiters(ev.text)}\\n"
            f"</fetched_page>")
