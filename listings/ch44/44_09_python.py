class Choices:
    """Reads decisions off an example. When the example runs out, every
    further decision is the first option, so a shrunk example ends quietly."""

    def __init__(self, example: list[int]):
        self.example, self.at = example, 0

    def __bool__(self) -> bool:
        return self.at < len(self.example)

    def pick(self, options: list):
        value = self.example[self.at] if self.at < len(self.example) else 0
        self.at += 1
        return options[value % len(options)]
