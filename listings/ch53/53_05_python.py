if lang := language_of(path):
    if lang.parse(result.text).has_error and not before_had_error:
        self.rollback_last()
        return ApplyResult.syntax_broken(first_error_line(result.text))
