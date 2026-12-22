class Step:
    def __init__(self, name: str) -> None:
        self.name = name

    def __enter__(self) -> "Step":
        print(f"start {self.name}")
        return self

    def __exit__(self, exc_type, exc, traceback) -> bool:
        print(f"end {self.name}: {'failed' if exc_type else 'ok'}")
        return False  # False means: do not hide the error

with Step("look up invoice"):
    print("  found INV-1042")

try:
    with Step("issue refund"):
        raise ConnectionError("billing service unreachable")
except ConnectionError as error:
    print("caller saw:", error)
