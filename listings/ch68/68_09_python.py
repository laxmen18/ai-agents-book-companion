@dataclass(frozen=True)
class UserProfile:
    persona: str                  # "brief, slightly irritated, not technical"
    goal: str                     # hidden from the agent: what a success gives them
    facts: dict[str, str]         # revealed only when asked: order id, dates, ...
    constraints: tuple[str, ...]  # "will not accept store credit"
    stop_when: str                # "the refund is confirmed or clearly refused"

class SimulatedUser:
    def __init__(self, profile: UserProfile, model: Model, seed: int,
                 max_turns: int = 12):
        self.p, self.model, self.seed, self.max_turns = profile, model, seed, max_turns

    def respond(self, transcript: list[Turn]) -> Turn | None:
        if len(transcript) >= 2 * self.max_turns:
            return None                                   # the user gives up
        reply = self.model.complete(
            system=USER_SIM_PROMPT.format(**asdict(self.p)),
            messages=flip_roles(transcript), seed=self.seed)
        if reply.text.strip() == "###STOP###":
            return None
        return Turn(role="user", text=reply.text)
