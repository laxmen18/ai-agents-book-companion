@dataclass
class StopController:
    tier: DepthTier                      # quick / standard / deep
    novelty_window: int = 10
    novelty_floor: float = 0.3           # new supported claims per source

    def decide(self, ev: ResearchEvidence, spent: Spend,
               plan: ResearchPlan) -> Decision:
        if spent.usd >= self.tier.max_usd or spent.wall_s >= self.tier.max_wall_s:
            return Decision.stop("budget", partial=bool(plan.open_questions(ev)))
        open_qs = plan.open_questions(ev)
        if open_qs:
            return Decision.continue_(focus=open_qs)        # research the gaps
        recent = ev.new_claims_per_source(last=self.novelty_window)
        if recent < self.novelty_floor and ev.sources_read >= self.tier.min_sources:
            return Decision.stop("coverage_and_low_novelty")
        return Decision.continue_(focus=ev.weakest_supported(plan))
