def safe_render(markdown: str, policy: RenderPolicy) -> str:
    doc = parse_markdown(markdown)
    for img in doc.images():
        if urlsplit(img.src).hostname not in policy.image_hosts:
            img.replace_with(Text(f"[image removed: {img.alt or 'external'}]"))
    for link in doc.links():
        link.display_destination = True          # show where it goes
        link.rel = "noopener noreferrer"
    doc.strip_raw_html()
    return doc.render()
