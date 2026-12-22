def grpo_loss(policy, ref, batch, group_size, clip_eps=0.2, kl_coef=0.02):
    # batch: G trajectories per task, tokenised; action_mask marks the policy's
    # own tokens (1) versus prompt, tool-result and user tokens (0).
    logp = policy.token_logprobs(batch.tokens)            # [B, L]
    logp_old = batch.logp_old                             # from the rollout policy
    logp_ref = ref.token_logprobs(batch.tokens).detach()

    rewards = batch.rewards.view(-1, group_size)          # [tasks, G]
    adv = (rewards - rewards.mean(1, keepdim=True)) / (rewards.std(1, keepdim=True) + 1e-6)
    adv = adv.view(-1, 1)                                 # one advantage per trajectory

    ratio = torch.exp(logp - logp_old)
    unclipped = ratio * adv
    clipped = torch.clamp(ratio, 1 - clip_eps, 1 + clip_eps) * adv
    pg = -torch.min(unclipped, clipped)

    kl = torch.exp(logp_ref - logp) - (logp_ref - logp) - 1   # a non-negative KL estimator
    per_token = (pg + kl_coef * kl) * batch.action_mask       # environment tokens contribute 0
    return per_token.sum() / batch.action_mask.sum()
