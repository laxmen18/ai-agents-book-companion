def resolve(question: ParsedQuestion, layer: SemanticLayer) -> Resolution:
    choices = question.open_choices()          # e.g. period basis, population
    fixed, alternatives = {}, []
    for c in choices:
        default = layer.default_for(c)
        if default is not None:
            fixed[c.name] = default            # stated in the answer
        elif c.cheap_to_enumerate and len(c.options) <= 3:
            alternatives.append(c)             # compute each, show side by side
        else:
            return Resolution.ask(c)           # one clarifying question
    return Resolution(fixed=fixed, compute_all=alternatives)
