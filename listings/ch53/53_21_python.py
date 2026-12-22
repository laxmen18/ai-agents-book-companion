# A scripted breakpoint: no interactive session, one round trip.
shell.run(f"""python -m pdb -c 'break {path}:{line}' """
          f"""-c 'continue' -c 'pp locals()' -c 'quit' {test_cmd}""")
