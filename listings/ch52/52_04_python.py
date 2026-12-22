FUNCTIONS = """
(function_definition
  name: (identifier) @name
  parameters: (parameters) @params
  body: (block) @body) @fn
"""

def outline(path: str, src: bytes, lang) -> list[Symbol]:
    tree = lang.parser.parse(src)
    return [Symbol(name=text(m["name"]), kind=Kind.FUNCTION,
                   span=(m["fn"].start_point[0], m["fn"].end_point[0]),
                   signature=text(m["name"]) + text(m["params"]))
            for m in lang.query(FUNCTIONS).matches(tree.root_node)]
