async def assemble(plan: ResearchPlan, ev: ResearchEvidence, drafter: Model,
                   verifier: CitationVerifier) -> Report:
    outline = make_outline(plan, ev)
    glossary = build_glossary(ev.entities())
    sections, context = [], ""
    for sec in outline.sections:
        draft = await drafter.write_section(
            sec, evidence=ev.subset(sec.claim_ids), glossary=glossary,
            previously=context, style=HOUSE_STYLE)
        draft = await verifier.verify_and_repair(draft, ev, drafter)
        sections.append(draft)
        context = summarise_for_continuity(sections)      # short, structural
    check_cross_section_numbers(sections, ev)
    summary = await drafter.write_summary(sections)       # from sections only
    summary = await verifier.verify_and_repair(summary, ev, drafter)
    return Report(summary, sections, gaps=plan.gaps(ev),
                  contradictions=ev.material_contradictions(),
                  sources=ev.cited_sources())
